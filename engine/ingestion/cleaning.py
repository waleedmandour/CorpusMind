"""
Corpus cleaning service — on-demand re-cleaning of an already-ingested corpus.

The ingestion pipeline (`ingestion/parsing.py`) does a minimal conservative
clean at upload time: whitespace normalization, zero-width char stripping,
BOM removal. This module provides *deeper* cleaning options the user can
apply on demand, because different research questions need different
cleaning levels:

  - For a stylometry study, you want to keep case + punctuation.
  - For a frequency study, you want to lowercase + strip punctuation.
  - For a keyness comparison, you want to remove stopwords so they don't
    dominate the top of the frequency list.
  - For Arabic, you want to normalize alef variants and strip diacritics
    so that المدرسة and المدرِسة don't count as two different types.

This service re-runs the chosen cleaning options over every document's
`cleaned_text`, updates the document row, re-runs the NLP pipeline, and
replaces the corpus's annotation version.

Note on version semantics (v2.0.8): cleaning DELETES the old annotation
versions instead of preserving them. Unlike a recompile — which re-runs the
pipeline over UNCHANGED text and keeps version history meaningful — cleaning
rewrites `documents.cleaned_text` itself, so preserved rows would reference
text that no longer exists anywhere in the database. The v2.0.7-and-earlier
docstring promised §4.8 preservation here, but the code never implemented it
(and the `create_new_version` flag was accepted and silently ignored by
every caller, including the UI). The contract is now stated honestly.
Recompile is the surface that keeps version history (and, since v2.0.8,
prunes superseded duplicates after a fully-successful re-run).

Cleaning is *opt-in and visible*: the user picks exactly which operations
to apply, and the result is inspectable in the document list. We never
silently modify a corpus without the user's explicit request.

v2.0.8 restructure (corpus-cleaning audit): the whole operation is now
two-phase, mirroring the post-2.0.6 recompile fix:
  Phase 1 — clean + parse EVERY document on the thread pool (asyncio
  to_thread). No database work happens while parsing. Previously
  `parse_document` ran synchronously ON the event loop (freezing every other
  engine request for the whole clean — the exact freeze ingestion removed in
  v2.0.3 and recompile removed post-2.0.6), and the old versions were
  deleted BEFORE parsing, holding SQLite's writer lock across the entire
  re-annotation.
  Phase 2 — ONE bounded write transaction: old-version DELETE, v_cleaned
  INSERT, token bulk insert, stats/recipe update.

Also v2.0.8:
  - Parity with ingestion: whitespace-only tokens (spaCy emits one for every
    newline) are never stored. Cleaning previously stored them, so a cleaned
    corpus carried phantom rows its ingest-built twin never had — and those
    rows passed `_is_real_token` (pos='X', is_punct=False), polluting
    frequency/KWIC/collocations with blank entries.
  - Honest counts: token/type counts now come from the STORED rows (like the
    recompile), so new_token_count == the rows actually in the DB.
  - Honest degraded recording: the v_cleaned version row and the recipe now
    carry the same `:degraded-blank` marker ingest/recompile write, and the
    recipe is MERGED (preserving the per-corpus `tagset` choice) instead of
    replaced wholesale. Before this fix a cleaned corpus lost both the
    degraded flag (POS-less corpus looked fully tagged) and the tagset
    choice, and the next upload silently created a second version holding
    only the new document's tokens (recipe/label mismatch).
  - `strip_direction_marks` option: strips the invisible bidi controls
    (LRM/RLM/LRE/RLE/PDF/LRO/RLO/LRI/RLI/FSI/PDI) that leak out of RTF/Word
    conversions and survive both ingestion and the old cleaner.
"""
from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from nlp.general.pipeline import get_pipeline
from storage.models import AnnotationVersion, Corpus, Document, Token

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Cleaning options
# --------------------------------------------------------------------------- #


@dataclass
class CleaningOptions:
    """User-selectable cleaning operations. All default to False — the
    user must explicitly opt in to each one."""

    # --- Whitespace & structure ---
    collapse_whitespace: bool = True
    strip_leading_trailing: bool = True
    remove_empty_lines: bool = False
    remove_urls: bool = False
    remove_email_addresses: bool = False
    remove_html_entities: bool = False

    # --- Case ---
    lowercase: bool = False

    # --- Punctuation & numbers ---
    remove_punctuation: bool = False
    remove_numbers: bool = False
    remove_extra_symbols: bool = False  # emoji, bullets, etc.

    # --- Linguistic filtering ---
    remove_stopwords: bool = False
    min_token_length: int = 0  # 0 = no filter; e.g. 2 = drop 1-char tokens

    # --- Arabic-specific (only applied if corpus language is 'ar') ---
    normalize_arabic: bool = False      # alef variants, teh marbuta, alef maksura
    strip_arabic_diacritics: bool = False  # harakat
    remove_arabic_tatweel: bool = False  # kashida ـ

    # --- Invisible characters ---
    # v1.2.11: ZWNJ (U+200C) convention for stored text. Off by default:
    # ZWNJ is meaningful inside Persian/Urdu words (می‌روم) and is preserved
    # at ingestion. Turning this on removes it from the STORED text (so
    # کتاب‌ها becomes کتابها) — a documented corpus-level convention for
    # researchers who prefer joined-spelling aggregation. Matching-level
    # modes live in nlp/normalizers.py and the normalize/zwnj request
    # parameters, independent of this flag.
    strip_zwnj: bool = False
    # v2.0.8 (corpus-cleaning audit): strip the invisible Unicode bidi
    # controls — LRM U+200E, RLM U+200F, LRE/RLE/PDF/LRO/RLO U+202A-U+202E,
    # LRI/RLI/FSI/PDI U+2066-U+2069. These leak out of Word/RTF conversions
    # (field report: a newspaper RTF carried 68 RLM + 17 embedding controls
    # after conversion), survive ingestion and every other cleaning option,
    # and end up inside tokens or as standalone tokens in a mixed RTL corpus.
    # ZWNJ is deliberately NOT part of this set (see strip_zwnj above).
    strip_direction_marks: bool = False

    def to_dict(self) -> dict:
        return {
            "collapse_whitespace": self.collapse_whitespace,
            "strip_leading_trailing": self.strip_leading_trailing,
            "remove_empty_lines": self.remove_empty_lines,
            "remove_urls": self.remove_urls,
            "remove_email_addresses": self.remove_email_addresses,
            "remove_html_entities": self.remove_html_entities,
            "lowercase": self.lowercase,
            "remove_punctuation": self.remove_punctuation,
            "remove_numbers": self.remove_numbers,
            "remove_extra_symbols": self.remove_extra_symbols,
            "remove_stopwords": self.remove_stopwords,
            "min_token_length": self.min_token_length,
            "normalize_arabic": self.normalize_arabic,
            "strip_arabic_diacritics": self.strip_arabic_diacritics,
            "remove_arabic_tatweel": self.remove_arabic_tatweel,
            "strip_zwnj": self.strip_zwnj,
            "strip_direction_marks": self.strip_direction_marks,
        }

    @classmethod
    def from_dict(cls, d: dict) -> CleaningOptions:
        known = {f for f in cls().__dict__.keys() if not f.startswith("_")}
        return cls(**{k: v for k, v in d.items() if k in known})


# --------------------------------------------------------------------------- #
# Regex patterns (compiled once)
# --------------------------------------------------------------------------- #

_URL_RE = re.compile(
    r"https?://[^\s<>\"]+|www\.[^\s<>\"]+",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_HTML_ENTITY_RE = re.compile(r"&[a-zA-Z]+;|&#\d+;")
_NUMBER_RE = re.compile(r"\b\d+([.,]\d+)?\b")
_PUNCT_RE = re.compile(
    r"[!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~"
    r"\u2018\u2019\u201C\u201D\u2013\u2014\u2026"
    r"\u00AB\u00BB\u00A1\u00BF"  # « » ¡ ¿
    r"\u060C\u061B\u061F\u06D4"  # ، ؛ ؟ ۔ (Arabic comma/semicolon/question/full stop)
    r"]+"
)
# Emoji + pictographs + symbols (Unicode categories So, Sk, Sm outside ASCII)
_EXTRA_SYMBOL_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U00002700-\U000027BF"  # dingbats
    "\U0001F900-\U0001F9FF"  # supplemental symbols
    "\U00002600-\U000026FF"  # misc symbols
    "]+",
    flags=re.UNICODE,
)
# Arabic diacritics (harakat): fatha, damma, kasra, sukun, tanwin, shadda
_ARABIC_DIACRITICS_RE = re.compile(
    "[\u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0653\u0654\u0655\u0670]"
)
_ARABIC_TATWEEL = "\u0640"  # ـ kashida
# v2.0.8: invisible bidi controls (see CleaningOptions.strip_direction_marks)
_DIRECTION_MARKS_RE = re.compile(
    "[\u200E\u200F\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2068\u2069]"
)
# Punctuation stripped from token edges before stopword/length matching —
# v2.0.8: shared by _remove_stopwords and _filter_short_tokens, now including
# the Arabic sentence punctuation (، ؛ ؟ ۔) so "الكتاب،" matches like
# '"book,"' does.
_TOKEN_EDGE_PUNCT = ".,!?;:\"'()[]{}«»‹›—–-\u060C\u061B\u061F\u06D4"

# Stopword lists — moved to nlp/stopwords.py in v1.0.1 (single source of
# truth shared with the Arabic tagger, which flags is_stop at ingestion).
# v1.2.11: use get_stopwords() so Urdu/Hindi/Farsi corpora get their own
# lists instead of falling through to the English default.
from nlp.stopwords import get_stopwords as _get_stopwords  # noqa: E402

# --------------------------------------------------------------------------- #
# Cleaning functions
# --------------------------------------------------------------------------- #


def _normalize_arabic(text: str) -> str:
    """Normalize Arabic orthographic variants.

    - أ إ آ → ا
    - ة → ه (teh marbuta → teh)
    - ى → ي (alef maksura → yeh)
    """
    text = text.replace("\u0623", "\u0627")  # أ → ا
    text = text.replace("\u0625", "\u0627")  # إ → ا
    text = text.replace("\u0622", "\u0627")  # آ → ا
    text = text.replace("\u0629", "\u0647")  # ة → ه
    text = text.replace("\u0649", "\u064A")  # ى → ي
    return text


def _remove_stopwords(text: str, language: str) -> str:
    """Remove stopwords while preserving line structure.

    Uses the registry in nlp.stopwords so every language with a bundled list
    (en, ar, ur, hi, fa) gets the right set. Languages without a list
    (fr, de, es, zh, ...) return the text unchanged — the cleaning UI makes
    stopword removal opt-in, so silently no-op-ing is safer than mis-filtering
    with an English list on non-English text.

    v2.0.8 (corpus-cleaning audit): matching is case-insensitive (a sentence
   -initial "The" used to survive while a mid-sentence "the" was dropped) and
    matches on the punctuation-stripped token ("The," counted as "The," and
    survived). Both are applied per LINE so paragraph boundaries survive the
    clean — the old `text.split()` + `" ".join(...)` flattened the whole
    document into one line, silently destroying the paragraph structure that
    sentence-scoped stats and KWIC context windows rely on.
    """
    stop = _get_stopwords(language)
    if not stop:
        # No bundled list for this language — leave text untouched rather
        # than applying the wrong (English) stopword set.
        return text
    kept_lines: list[str] = []
    for line in text.split("\n"):
        tokens = line.split()
        kept = [
            t for t in tokens
            if t.strip(_TOKEN_EDGE_PUNCT).lower() not in stop
        ]
        kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines)


def _filter_short_tokens(text: str, min_len: int) -> str:
    """Drop tokens shorter than min_len characters (after stripping punctuation
    from each token's edges so 'word,' counts as 4 not 5).

    v2.0.8: applied per LINE so paragraph boundaries survive (same
    structure-preservation fix as _remove_stopwords).
    """
    if min_len <= 0:
        return text
    kept_lines: list[str] = []
    for line in text.split("\n"):
        kept = []
        for t in line.split():
            stripped = t.strip(_TOKEN_EDGE_PUNCT)
            if len(stripped) >= min_len:
                kept.append(t)
        kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines)


def clean_text(text: str, opts: CleaningOptions, language: str = "en") -> str:
    """Apply the selected cleaning operations to a text string.

    Operations are applied in a sensible order: structural → removal →
    case → linguistic. Each is gated by its option flag so the user can
    mix and match.
    """
    if not text:
        return ""

    # --- 0. Invisible bidi controls (v2.0.8) ---
    # Stripped FIRST so direction marks cannot hide between the characters
    # later operations match (e.g. an RLM inside "word؟" would keep the
    # punctuation match from firing).
    if opts.strip_direction_marks:
        text = _DIRECTION_MARKS_RE.sub("", text)

    # --- 1. Structural cleaning ---
    if opts.remove_html_entities:
        text = _HTML_ENTITY_RE.sub(" ", text)
    if opts.remove_urls:
        text = _URL_RE.sub(" ", text)
    if opts.remove_email_addresses:
        text = _EMAIL_RE.sub(" ", text)

    # Unicode NFC normalization (combines decomposed characters)
    text = unicodedata.normalize("NFC", text)

    if opts.collapse_whitespace:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        # Collapse runs of spaces/tabs (but keep newlines)
        text = re.sub(r"[ \t]+", " ", text)
        # Collapse 3+ newlines to 2
        while "\n\n\n" in text:
            text = text.replace("\n\n\n", "\n\n")

    if opts.remove_empty_lines:
        lines = [ln for ln in text.split("\n") if ln.strip()]
        text = "\n".join(lines)

    # --- 2. Arabic-specific (only if language is 'ar') ---
    if language == "ar":
        if opts.normalize_arabic:
            text = _normalize_arabic(text)
        if opts.strip_arabic_diacritics:
            text = _ARABIC_DIACRITICS_RE.sub("", text)
        if opts.remove_arabic_tatweel:
            text = text.replace(_ARABIC_TATWEEL, "")

    # --- 3. Removal: punctuation, numbers, symbols ---
    if opts.strip_zwnj:
        # v1.2.11: documented ZWNJ convention (see CleaningOptions docstring)
        text = text.replace("\u200c", "")
    if opts.remove_numbers:
        # v1.2.11: \d alone is ASCII-only; the documented digit policy says
        # Arabic-Indic (٠-٩), Extended Arabic-Indic (۰-۹) and Devanagari
        # (०-९) numerals count as numbers too.
        text = re.sub(
            r"[\d\u0660-\u0669\u06F0-\u06F9\u0966-\u096F]+([.,][\d\u0660-\u0669\u06F0-\u06F9\u0966-\u096F]+)?",
            " ",
            text,
        )
    if opts.remove_extra_symbols:
        text = _EXTRA_SYMBOL_RE.sub(" ", text)
    if opts.remove_punctuation:
        text = _PUNCT_RE.sub(" ", text)

    # --- 4. Case ---
    if opts.lowercase:
        text = text.lower()

    # --- 5. Linguistic filtering ---
    if opts.remove_stopwords:
        text = _remove_stopwords(text, language)
    if opts.min_token_length > 0:
        text = _filter_short_tokens(text, opts.min_token_length)

    # --- 6. Final whitespace pass (removal ops may have left double spaces) ---
    if opts.collapse_whitespace:
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n[ \t]+", "\n", text)
        text = re.sub(r"[ \t]+\n", "\n", text)
    if opts.strip_leading_trailing:
        text = text.strip()

    return text


# --------------------------------------------------------------------------- #
# Service: clean an entire corpus
# --------------------------------------------------------------------------- #


@dataclass
class CleaningResult:
    """Summary of a cleaning operation, returned to the API."""

    corpus_id: str
    documents_cleaned: int
    old_token_count: int
    new_token_count: int
    old_type_count: int
    new_type_count: int
    new_version_id: str | None
    options_applied: dict = field(default_factory=dict)


# Compact per-token row — the 12 Token() kwargs, exactly like the recompile's
# two-phase builder in api/corpora.py. Built in phase 1 (no DB open), inserted
# in phase 2 (bounded write transaction).
_TokenRow = tuple[str, int, int, str, str, str, str, str, int, str, bool, bool]


async def clean_corpus(
    session: AsyncSession,
    corpus: Corpus,
    opts: CleaningOptions,
) -> CleaningResult:
    """Re-clean every document in a corpus with the given options.

    Two-phase (v2.0.8, mirrors the post-2.0.6 recompile fix):
      Phase 1 — clean + parse every document on the thread pool. NO database
      work happens here: no open write transaction to hold across a long
      parse, and no event-loop blocking for concurrent requests.
      Phase 2 — ONE bounded write transaction: delete the old annotation
      versions (cleaning rewrites the text itself, so pre-clean rows would
      reference text that no longer exists — see the module docstring),
      create the single `v_cleaned` version, bulk-insert the stored rows,
      update stats and the pipeline recipe.
    """
    old_stats = corpus.stats or {}
    old_token_count = old_stats.get("token_count", 0)
    old_type_count = old_stats.get("type_count", 0)

    # Fetch all documents
    docs_result = await session.execute(
        select(Document).where(Document.corpus_id == corpus.id).order_by(Document.created_at)
    )
    documents = list(docs_result.scalars().all())

    if not documents:
        return CleaningResult(
            corpus_id=corpus.id,
            documents_cleaned=0,
            old_token_count=0,
            new_token_count=0,
            old_type_count=0,
            new_type_count=0,
            new_version_id=None,
            options_applied=opts.to_dict(),
        )

    language = corpus.language or "en"
    pipeline = get_pipeline(backend="spacy", language=language)
    info = pipeline.info()
    # v1.2.12 honesty (corpus-cleaning audit): a clean under a missing model
    # must be detectable, exactly like ingest/recompile. The v_cleaned row
    # used to claim the bare model name and the recipe lost the degraded key
    # entirely — a cleaned POS-less corpus looked fully tagged, and the next
    # upload's recipe/label mismatch created a phantom second version.
    if info.degraded:
        log.warning(
            "clean_degraded_pipeline",
            corpus_id=corpus.id,
            language=language,
            model=info.model_name,
            hint="Cleaned tokens will be stored with pos='X' and surface-form "
                 "lemmas. POS/lemma analyses will be empty until the model is "
                 "available and the corpus is recompiled.",
        )
    model_label = f"{info.backend}:{info.model_name}" + (":degraded-blank" if info.degraded else "")

    # ---------------- Phase 1: clean + parse everything (no DB writes) ---- #
    # Both steps are CPU-bound: clean_text is regex work over the full text,
    # parse_document is the pipeline run. Both run on the thread pool; the
    # old code called parse_document() synchronously on the event loop
    # (MainThread), freezing every other engine request for the whole clean.
    parsed_rows: list[list[_TokenRow]] = []
    cleaned_texts: list[str] = []
    all_texts: set[str] = set()
    total_tokens = 0
    total_sentences = 0
    for doc in documents:
        cleaned = await asyncio.to_thread(clean_text, doc.cleaned_text or "", opts, language)
        parsed = await asyncio.to_thread(pipeline.parse_document, cleaned)
        rows: list[_TokenRow] = []
        for sent_idx, sent in enumerate(parsed.sentences):
            for tok_idx, tok in enumerate(sent.tokens):
                # v1.2.11 parity with ingestion/recompile: whitespace-only
                # tokens are never stored. spaCy emits one token per newline;
                # cleaning used to STORE these rows (ingest and recompile
                # never do), so a cleaned corpus gained phantom rows with
                # pos='X' that _is_real_token() counts — blank entries at the
                # top of frequency lists and empty KWIC hits, and counts that
                # diverged from recompiling the same corpus.
                if not tok.text or not tok.text.strip():
                    continue
                rows.append(
                    (
                        doc.id, sent_idx, tok_idx, tok.text, tok.lemma,
                        tok.pos, tok.pos_fine, tok.morph, tok.dep_head,
                        tok.dep_rel, tok.is_punct, tok.is_stop,
                    )
                )
        parsed_rows.append(rows)
        cleaned_texts.append(cleaned)
        all_texts.update(r[3] for r in rows)
        total_tokens += len(rows)
        total_sentences += len(parsed.sentences)

    # ---------------- Phase 2: ONE bounded write transaction -------------- #
    # Delete existing tokens for this corpus (they belong to annotation
    # versions) and the annotation versions themselves — we rebuild them.
    av_result = await session.execute(
        select(AnnotationVersion).where(AnnotationVersion.corpus_id == corpus.id)
    )
    old_versions = list(av_result.scalars().all())
    for av in old_versions:
        # Delete tokens belonging to this version (cascade should handle it,
        # but be explicit for SQLite)
        await session.execute(
            delete(Token).where(Token.version_id == av.id)
        )
        await session.delete(av)
    await session.flush()

    # Reset corpus stats from the STORED rows (not the pipeline's raw token
    # count — spaCy's newline tokens are never stored, and counting them made
    # corpus.stats report more tokens than any query could ever return).
    corpus.stats = {
        "token_count": total_tokens,
        "type_count": len(all_texts),
        "sentence_count": total_sentences,
        "document_count": len(documents),
    }

    # post-2.0.6 recipe pattern (corpus-cleaning audit): MERGE the pipeline
    # keys into the current recipe instead of replacing it wholesale — the
    # tagset selector stores the user's choice under the same JSON
    # ("tagset" key), and a wholesale replacement silently reverted it to
    # 'upos' after every clean. Also record degraded honestly (v1.2.12).
    corpus.pipeline_recipe = {
        **(corpus.pipeline_recipe or {}),
        "backend": info.backend,
        "model_name": info.model_name,
        "model_version": info.model_version,
        "spacy_version": info.spacy_version,
        "language": info.language,
        "degraded": info.degraded,
    }

    # One annotation version per cleaning pass.
    av = AnnotationVersion(
        corpus_id=corpus.id,
        version_label="v_cleaned",
        model_name=model_label,
        model_version=info.model_version,
        tokenizer=info.backend,
        tagger=info.backend,
        parser=info.backend,
        token_count=total_tokens,
        type_count=len(all_texts),
        sentence_count=total_sentences,
    )
    session.add(av)
    await session.flush()
    new_version_id = av.id

    # Bulk-insert the stored rows and update each document's text.
    for doc, cleaned, rows in zip(documents, cleaned_texts, parsed_rows, strict=True):
        session.add_all(
            Token(
                version_id=av.id,
                document_id=doc_id,
                sentence_idx=sent_idx,
                token_idx=tok_idx,
                text=text,
                lemma=lemma,
                pos=pos,
                pos_fine=pos_fine,
                morph=morph,
                dep_head=dep_head,
                dep_rel=dep_rel,
                is_punct=is_punct,
                is_stop=is_stop,
            )
            for (doc_id, sent_idx, tok_idx, text, lemma, pos, pos_fine,
                 morph, dep_head, dep_rel, is_punct, is_stop) in rows
        )
        doc.cleaned_text = cleaned

    new_stats = corpus.stats or {}
    result = CleaningResult(
        corpus_id=corpus.id,
        documents_cleaned=len(documents),
        old_token_count=old_token_count,
        new_token_count=new_stats.get("token_count", 0),
        old_type_count=old_type_count,
        new_type_count=new_stats.get("type_count", 0),
        new_version_id=new_version_id,
        options_applied=opts.to_dict(),
    )
    log.info(
        "corpus_cleaned",
        corpus_id=corpus.id,
        documents=len(documents),
        old_tokens=old_token_count,
        new_tokens=result.new_token_count,
        degraded=info.degraded,
    )
    return result
