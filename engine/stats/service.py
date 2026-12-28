"""
Corpus query services: search, concordance, frequency, collocation, keyness.

All functions take an async SQLAlchemy session and return plain Python data
structures (dicts / lists / dataclasses) — no ORM objects leak through the
API boundary. Every result that has a stable ID (a concordance line, a
statistic) includes that ID so the AI Assistant can cite it (§11.1).
"""
from __future__ import annotations

import asyncio
import math
import re
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from stats.measures import (
    KeynessRow,
    benjamini_hochberg,
    chi2_min_expected,
    chi_square_2x2,
    compute_keyness_row,
    delta_p,
    dice_coefficient,
    fisher_exact_2x2,
    gries_dp,
    gries_dp_norm,
    juillands_d,
    log_dice,
    log_likelihood_2x2,
    mutual_information,
    p_value_ll,
    split_keywords_by_direction,
    t_score,
)
from storage.metadata import UNCATEGORISED
from storage.models import AnnotationVersion, Corpus, Document, Project, Token

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Catastrophic-backtracking screen (v1.2.13-2, shared with stats/cql.py)
# --------------------------------------------------------------------------- #

# A quantifier applied to a group that itself ends in a quantifier — the
# classic (a+)+ / (a|a)* bomb family. Heuristic; the screen catches the
# common cases at query-validation time instead of hanging the engine.
_REDOSS_NESTED_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*]\)\s*(?:[+*]|\{\d)")
_MAX_REGEX_LEN = 1000


def check_regex_safe(pattern: str) -> None:
    """Reject obviously catastrophic regexes (ValueError with an actionable message).

    Shared by the CQL-lite parser (stats/cql.py) and the simple concordance's
    regex level — both evaluate user regexes with Python ``re``, which cannot
    be preempted mid-call, so the guard runs at validation time.
    """
    if len(pattern) > _MAX_REGEX_LEN:
        raise ValueError(
            f"regex longer than {_MAX_REGEX_LEN} characters — use a bounded "
            "wildcard pattern or narrow the alternation"
        )
    if _REDOSS_NESTED_RE.search(pattern):
        raise ValueError(
            f"regex applies a quantifier to a group that already ends in a "
            f"quantifier (/{pattern}/) — this can backtrack catastrophically and "
            "is rejected. Rewrite without the nested quantifier, e.g. /(ab)+/ "
            "instead of /(a+)+/."
        )


class _Norm:
    """Resolved normalization policy for one analysis call (v1.2.11).

    Two activation paths, deliberately distinguishable:

    * legacy — ``normalize_arabic=True`` (v1.2.0 flag): applies the Arabic
      ``arnorm`` behavior EXACTLY as before, whatever the corpus language,
      so every existing Arabic call site and golden output is unchanged.
    * v1.2.11 — ``normalize=True``: dispatches on the corpus language to
      the language-appropriate normalizer (arnorm for ar, fanorm/urnorm for
      fa/ur, hinorm for hi, lowercase for en). Persian/Urdu honor the
      documented ZWNJ mode (keep|space|strip); Arabic and Hindi ignore it.
    """

    __slots__ = ("enabled", "lang", "legacy", "zwnj")

    def __init__(self, enabled: bool, lang: str, zwnj: str = "keep", legacy: bool = False) -> None:
        self.enabled = enabled
        self.lang = lang
        self.zwnj = zwnj
        self.legacy = legacy

    # -- Python-side normalization (query parts, stopword sets, streaming) -- #
    def norm_py(self, text: str) -> str:
        from nlp.normalizers import en_norm, fa_norm, hi_norm, ur_norm

        if self.lang == "ar":
            return ar_norm(text)
        if self.lang == "ur":
            return ur_norm(text, self.zwnj)
        if self.lang == "fa":
            return fa_norm(text, self.zwnj)
        if self.lang == "hi":
            return hi_norm(text)
        return en_norm(text)

    # -- SQL-side normalization expression --------------------------------- #
    def sql_expr(self, col, wrap_lower: bool = False):
        """SQL expression that normalizes ``col`` under this policy.

        ``wrap_lower`` reproduces the redundant-but-established
        ``arnorm(lower(col))`` shape of the frequency/keyness sites for
        Arabic; new languages skip it (no case in Arabic script / Devanagari;
        Latin tokens in fa/ur keep their case, which the UI reports).
        """
        if self.lang == "ar":
            return func.arnorm(func.lower(col)) if wrap_lower else func.arnorm(col)
        if self.lang == "ur":
            return func.urnorm(col, self.zwnj) if self.zwnj != "keep" else func.urnorm(col)
        if self.lang == "fa":
            return func.fanorm(col, self.zwnj) if self.zwnj != "keep" else func.fanorm(col)
        if self.lang == "hi":
            return func.hinorm(col)
        return func.lower(col)


async def _resolve_norm(
    session: AsyncSession,
    corpus_id: str,
    *,
    normalize: bool | None,
    normalize_arabic: bool,
    zwnj: str = "keep",
) -> _Norm:
    """Resolve the normalization policy for a corpus-aware analysis call."""
    if normalize is None:
        # Legacy path: only the v1.2.0 flag was provided — preserve its exact
        # pre-v1.2.11 behavior (Arabic folding regardless of language).
        return _Norm(bool(normalize_arabic), "ar", legacy=True)
    lang = "en"
    corpus_row = await session.get(Corpus, corpus_id)
    if corpus_row is not None and corpus_row.language:
        lang = corpus_row.language.lower()
    return _Norm(bool(normalize), lang, zwnj=zwnj, legacy=False)


def _norm_description(norm: _Norm) -> str:
    """Human-readable normalization note for query metadata / Methods text."""
    if not norm.enabled:
        return ""
    if norm.lang == "ar":
        return "Arabic normalization (أإآ→ا, ة→ه, ى→ي, harakat stripped)"
    if norm.lang == "ur":
        mode = {"keep": "ZWNJ preserved", "space": "ZWNJ as space", "strip": "ZWNJ stripped"}[norm.zwnj]
        return f"Urdu normalization (ي→ی, ك→ک, ه→ہ; {mode})"
    if norm.lang == "fa":
        mode = {"keep": "ZWNJ preserved", "space": "ZWNJ as space", "strip": "ZWNJ stripped"}[norm.zwnj]
        return f"Persian normalization (ي→ی, ك→ک; {mode})"
    if norm.lang == "hi":
        return "Hindi normalization (nukta folded, chandrabindu→anusvara)"
    return "Lowercase folding"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


async def _latest_version_id(session: AsyncSession, corpus_id: str) -> str | None:
    """Return the most recent AnnotationVersion id for a corpus."""
    stmt = (
        select(AnnotationVersion.id)
        .where(AnnotationVersion.corpus_id == corpus_id)
        .order_by(AnnotationVersion.created_at.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


# Issue 17: hard cap on rows fetched for random sampling (memory guard).
_SAMPLING_FETCH_CAP = 20_000


async def _corpus_size(
    session: AsyncSession, version_id: str, document_ids: list[str] | None = None
) -> int:
    """Total token count for a version (excluding punctuation and whitespace).

    Issue 2: when ``document_ids`` is provided (subcorpus restriction), only
    tokens belonging to those documents are counted.
    """
    stmt = select(func.count(Token.id)).where(
        Token.version_id == version_id,
        Token.is_punct == False,  # noqa: E712
        Token.pos != "SPACE",
    )
    if document_ids is not None:
        stmt = stmt.where(Token.document_id.in_(document_ids))
    return await session.scalar(stmt) or 0


def _is_real_token() -> ColumnElement[bool]:
    """SQL condition for 'this token is a real word, not punct/whitespace."""
    return (Token.is_punct == False) & (Token.pos != "SPACE")  # noqa: E712


# --------------------------------------------------------------------------- #
# Search & Concordance (§8.3, §8.4)
# --------------------------------------------------------------------------- #

# v1.0.1: fetch cap for phrase-verification / sorting / sampling — all three
# features need the FULL match set (not a page), so they are bounded here.
_CONCORDANCE_FETCH_CAP = 20_000

_CONCORDANCE_LEVELS = ("word", "lemma", "pos", "root", "pattern")


def _fold(text: str) -> str:
    """Case-fold + strip diacritics (NFD combining marks). Used for matching
    AND aggregation so 'The'/'the' and كِتَاب/كتاب collapse to one row."""
    import unicodedata

    lowered = text.lower()
    return "".join(
        c for c in unicodedata.normalize("NFD", lowered) if not unicodedata.combining(c)
    )


def ar_norm(text: str) -> str:
    """Arabic normalization (v1.2.0, item 6) — the Python mirror of the SQL
    ``arnorm()`` function registered in storage.session: strip harakat +
    tatweel, unify أ إ آ → ا, ة → ه, ى → ي (+ lowercase). Used by the
    ``normalize_arabic`` toggle on concordance/frequency/collocation/keyness
    so that spelling variants aggregate together (an orthographic choice —
    documented in METHODOLOGY.md §Arabic normalization)."""
    import re as _re
    import unicodedata as _ud

    s = text.lower()
    s = "".join(c for c in _ud.normalize("NFD", s) if not _ud.combining(c))
    s = _re.sub("[\u064B-\u065F\u0670\u0640]", "", s)
    s = _re.sub("[\u0623\u0625\u0622]", "\u0627", s)
    s = s.replace("\u0629", "\u0647").replace("\u0649", "\u064A")
    return s


def _ar_fold(text: str) -> str:
    """_fold followed by Arabic normalization — collocation folding under the
    normalize_arabic toggle."""
    return ar_norm(_fold(text))


def _has_ar_diacritics(text: str) -> bool:
    """True when the query itself is vocalized (carries harakat). Lemma-level
    matching policy (v2.0.10 Part 1 item 2): an UNVOCALIZED query ignores
    diacritics on BOTH sides (SQL ar_strip / Python _fold); a VOCALIZED query
    matches the stored lemma exactly — the user asked for that precise
    reading."""
    return any(0x64B <= ord(c) <= 0x65F or ord(c) == 0x670 for c in text)


def _morph_component_cond(component: str, query: str, case_sensitive: bool):
    """SQL condition matching one morph component (root|pattern).

    `morph` is stored as 'root=X|stem=Y|pattern=Z'. Without wildcards the
    match is bounded by the '|' separator or end-of-string; with wildcards
    it degrades to a prefix match (documented trade-off).
    """
    wildcard = "*" in query or "?" in query
    q = query.replace("*", "%").replace("?", "_") if wildcard else query
    if wildcard:
        return Token.morph.like(f"{component}={q}%")
    # exact: 'root=Q' at end of string OR 'root=Q|' before the next component
    return (Token.morph.like(f"{component}={q}") | Token.morph.like(f"{component}={q}|%"))


@dataclass(frozen=True, slots=True)
class ConcordanceLine:
    """One KWIC line. `line_id` is stable — cited by the AI Assistant (§11.1)."""
    line_id: str           # f"{doc_id}:{sent_idx}:{tok_idx}"
    document_id: str
    document_filename: str
    sentence_idx: int
    token_idx: int
    left: str              # tokens to the left of the node
    node: str              # the matched token(s) — space-joined span for phrases
    right: str             # tokens to the right
    pos: str               # UPOS of the (first) node token
    lemma: str             # lemma of the (first) node token


@dataclass
class ConcordanceResult:
    lines: list[ConcordanceLine]
    total: int
    query: dict


def _part_condition(col, part: str, *, regex: bool, case_sensitive: bool):
    """Match condition for one query token (word/lemma/pos levels)."""
    if regex:
        pattern = part if case_sensitive else f"(?i){part}"
        return col.op("REGEXP")(pattern)
    if "*" in part or "?" in part:
        like_pattern = part.replace("*", "%").replace("?", "_")
        return col.ilike(like_pattern) if not case_sensitive else col.like(like_pattern)
    if case_sensitive:
        return col == part
    return func.lower(col) == func.lower(part)


def _sort_token(sent_tokens: list[tuple[str, str, str]], idx: int) -> str:
    """Sort key token at a sentence index (empty when out of range)."""
    if 0 <= idx < len(sent_tokens):
        return sent_tokens[idx][0]
    return ""


async def search_concordance(
    session: AsyncSession,
    corpus_id: str,
    query: str,
    *,
    level: str = "word",
    case_sensitive: bool = False,
    window: int = 5,
    limit: int = 100,
    offset: int = 0,
    document_ids: list[str] | None = None,
    random_sample: int | None = None,
    sample_seed: int | None = None,
    regex: bool = False,
    sort: list[dict] | None = None,
    normalize_arabic: bool = False,
    normalize: bool | None = None,
    zwnj: str = "keep",
) -> ConcordanceResult:
    """KWIC search.

    v1.0.1 capabilities:
      * levels: word | lemma | pos | root | pattern (root/pattern read the
        Arabic morph layer: 'root=ك.ت.ب|stem=…|pattern=…' — CAMeL's real
        stored format, dotted roots).
      * regex queries (Python re syntax; case flag handled via (?i)).
      * phrase queries: any whitespace in `query` starts multi-word sequence
        matching (word/lemma levels only; each part may carry wildcards).
      * KWIC sorting: `sort` is a list of up to 3 {side: left|right,
        offset: 1-3} specs applied AntConc-style (1L, 1R, 2L …). Sorting
        happens over the full (capped) match set, then pagination.

    v1.2.0 (item 6): ``normalize_arabic`` unifies Arabic orthography for
    word/lemma matching (أ إ آ → ا, ة → ه, ى → ي, harakat stripped) via the
    SQL ``arnorm()`` function. Regex queries ignore normalization (they run
    on raw text) — flagged in the query metadata.
    """
    if level not in _CONCORDANCE_LEVELS:
        level = "word"
    if regex:
        # v1.2.13-2: same catastrophic-regex screen the CQL parser applies —
        # a pathological pattern must fail loudly at validation, not hang.
        try:
            check_regex_safe(query)
        except ValueError as e:
            raise ValueError(f"Invalid regex query: {e}") from e
    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return ConcordanceResult(lines=[], total=0, query={"q": query, "level": level})

    col = {"word": Token.text, "lemma": Token.lemma, "pos": Token.pos}.get(level, Token.text)
    query_stripped = query.strip()
    parts = query_stripped.split() if level in ("word", "lemma") else [query_stripped]
    phrase = len(parts) > 1

    # v1.2.0: Arabic normalization — match against the normalized column and
    # normalize the query parts the same way (word/lemma exact/wildcard only).
    # v1.2.11: ``normalize=True`` dispatches to the corpus language's own
    # normalizer; the legacy ``normalize_arabic`` flag keeps its exact old
    # behavior (see _Norm).
    norm = await _resolve_norm(session, corpus_id, normalize=normalize,
                               normalize_arabic=normalize_arabic, zwnj=zwnj)
    norm_sql = norm.enabled and level in ("word", "lemma") and not regex
    if norm_sql:
        parts = [norm.norm_py(p) for p in parts]
    match_col = norm.sql_expr(col) if norm_sql else col
    # v2.0.10 (Part 1 item 2): at LEMMA level without explicit normalization,
    # an unvocalized query ignores diacritics on BOTH sides (ar_strip is the
    # SQL mirror of _fold; the camel lemma حُكُومَة must match حكومة); a
    # vocalized query matches the stored lemma exactly — the match column
    # stays raw. Word/pos levels are untouched; regex keeps the raw column.
    lemma_diac_insensitive = (
        level == "lemma" and not norm_sql and not regex
        and query_stripped and not _has_ar_diacritics(query_stripped)
    )
    if lemma_diac_insensitive:
        match_col = func.ar_strip(func.lower(col))
        parts = [_fold(p) for p in parts]

    # ---- node condition -------------------------------------------------- #
    if level in ("root", "pattern"):
        cond = _morph_component_cond(level, query_stripped, case_sensitive) & _is_real_token()
    elif phrase:
        cond = _part_condition(match_col, parts[0], regex=regex, case_sensitive=case_sensitive) & _is_real_token()
    else:
        cond = _part_condition(match_col, query_stripped if not norm_sql else ar_norm(query_stripped), regex=regex, case_sensitive=case_sensitive) & _is_real_token()

    # ---- count (single-token modes only; phrase totals come from Python) -- #
    if phrase:
        total = None
    else:
        count_stmt = select(func.count(Token.id)).where(Token.version_id == version_id, cond)
        if document_ids is not None:
            count_stmt = count_stmt.where(Token.document_id.in_(document_ids))
        total = await session.scalar(count_stmt) or 0

    # ---- fetch matching tokens (full set when sorting/sampling/phrase) ---- #
    need_all = phrase or bool(sort) or bool(random_sample)
    stmt = (
        select(Token, Document.filename)
        .join(Document, Token.document_id == Document.id)
        .where(Token.version_id == version_id, cond)
        .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
    )
    if document_ids is not None:
        stmt = stmt.where(Token.document_id.in_(document_ids))
    stmt = stmt.limit(_CONCORDANCE_FETCH_CAP if need_all else limit).offset(0 if need_all else offset)
    rows = (await session.execute(stmt)).all()

    # ---- phrase verification over sentence token lists -------------------- #
    phrase_spans: list[tuple[object, str, int, int]] = []  # (Token, filename, start_idx, end_idx)
    if phrase:
        # group candidate (first-part) tokens by sentence
        by_sentence: dict[tuple[str, int], list[object]] = {}
        filenames: dict[str, str] = {}
        for tok, filename in rows:
            by_sentence.setdefault((tok.document_id, tok.sentence_idx), []).append(tok)
            filenames[tok.document_id] = filename
        # fetch the level-column values for every candidate sentence
        needed = list(by_sentence.keys())
        from sqlalchemy import or_ as _or

        level_values: dict[tuple[str, int], list[str]] = {}
        CHUNK = 400
        for i in range(0, len(needed), CHUNK):
            chunk = needed[i : i + CHUNK]
            batch_stmt = (
                select(Token.document_id, Token.sentence_idx, Token.token_idx, col)
                .where(Token.version_id == version_id)
                .where(
                    _or(*[
                        (Token.document_id == d) & (Token.sentence_idx == s)
                        for d, s in chunk
                    ])
                )
                .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
            )
            for doc_id, sent_idx, _tok_idx, value in (await session.execute(batch_stmt)).all():
                level_values.setdefault((doc_id, sent_idx), []).append(value or "")
        for key, toks in by_sentence.items():
            values = level_values.get(key, [])
            for tok in toks:
                start = tok.token_idx
                if start + len(parts) > len(values):
                    continue
                seg = values[start : start + len(parts)]
                ok = True
                for part, actual in zip(parts, seg, strict=False):
                    actual_cmp = ar_norm(actual) if norm_sql else actual
                    if regex:
                        import re as _re

                        flags = 0 if case_sensitive else _re.IGNORECASE
                        if not _re.search(part, actual, flags):
                            ok = False
                            break
                    elif "*" in part or "?" in part:
                        import fnmatch as _fn

                        pat = part  # fnmatch uses * and ? natively
                        hay = actual_cmp if case_sensitive else actual_cmp.lower()
                        needle = pat if case_sensitive else pat.lower()
                        if not _fn.fnmatch(hay, needle):
                            ok = False
                            break
                    elif case_sensitive and not norm_sql:
                        if actual != part:
                            ok = False
                            break
                    else:
                        if actual_cmp.lower() != part.lower():
                            ok = False
                            break
                if ok:
                    phrase_spans.append((tok, filenames.get(tok.document_id, ""), start, start + len(parts) - 1))
        verified = phrase_spans
        total = len(verified)
        if len(rows) >= _CONCORDANCE_FETCH_CAP:
            total = None  # cap hit — the count is a lower bound
    else:
        verified = [(tok, filename, tok.token_idx, tok.token_idx) for tok, filename in rows]

    if random_sample and total:
        import random as _random

        rng = _random.Random(sample_seed)
        k = min(random_sample, len(verified))
        verified = sorted(
            rng.sample(list(verified), k),
            key=lambda t: (t[0].document_id, t[0].sentence_idx, t[1]),
        )

    # ---- batched sentence-context fetch (text, lemma, pos for sort keys) -- #
    needed_sentences: set[tuple[str, int]] = {
        (tok.document_id, tok.sentence_idx) for tok, _, _, _ in verified
    }
    sentence_cache: dict[tuple[str, int], list[tuple[str, str, str]]] = {}
    if needed_sentences:
        from sqlalchemy import or_

        batch_stmt = (
            select(Token.document_id, Token.sentence_idx, Token.token_idx, Token.text, Token.lemma, Token.pos)
            .where(Token.version_id == version_id)
            .where(
                or_(*[
                    (Token.document_id == doc_id) & (Token.sentence_idx == sent_idx)
                    for doc_id, sent_idx in needed_sentences
                ])
            )
            .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
        )
        batch_rows = (await session.execute(batch_stmt)).all()
        for doc_id, sent_idx, _tok_idx, text, lemma, pos in batch_rows:
            sentence_cache.setdefault((doc_id, sent_idx), []).append((text, lemma, pos))

    lines: list[ConcordanceLine] = []
    for tok, filename, start_idx, end_idx in verified:
        sent_tokens = sentence_cache.get((tok.document_id, tok.sentence_idx), [])
        texts = [t[0] for t in sent_tokens]
        left = " ".join(texts[max(0, start_idx - window) : start_idx])
        node = " ".join(texts[start_idx : end_idx + 1])
        right = " ".join(texts[end_idx + 1 : end_idx + 1 + window])
        lines.append(ConcordanceLine(
            line_id=f"{tok.document_id}:{tok.sentence_idx}:{start_idx}",
            document_id=tok.document_id,
            document_filename=filename,
            sentence_idx=tok.sentence_idx,
            token_idx=start_idx,
            left=left,
            node=node,
            right=right,
            pos=sent_tokens[start_idx][2] if start_idx < len(sent_tokens) else "",
            lemma=sent_tokens[start_idx][1] if start_idx < len(sent_tokens) else "",
        ))

    # ---- KWIC sort (AntConc-style L1/R1/L2/R2, up to 3 levels) ------------ #
    if sort:
        def sort_key(line: ConcordanceLine):
            sent_tokens = sentence_cache.get((line.document_id, line.sentence_idx), [])
            keys = []
            for spec in sort[:3]:
                side = spec.get("side", "right")
                off = max(1, min(3, int(spec.get("offset", 1))))
                if side == "left":
                    keys.append(_sort_token(sent_tokens, line.token_idx - off).lower())
                else:
                    keys.append(_sort_token(sent_tokens, line.token_idx + off).lower())
            return keys
        lines.sort(key=sort_key)
        lines = lines[offset : offset + limit]
    elif phrase and total is None:
        # cap hit: page out of the verified prefix (already ordered by corpus)
        lines = lines[offset : offset + limit]

    query_meta: dict[str, Any] = {
        "q": query, "level": level, "window": window,
        "case_sensitive": case_sensitive, "regex": regex,
    }
    if norm.enabled:
        if norm.legacy:
            query_meta["normalize_arabic"] = True
        else:
            query_meta["normalize"] = True
            query_meta["normalization"] = _norm_description(norm)
            if norm.lang in ("ur", "fa"):
                query_meta["zwnj"] = norm.zwnj
        if regex:
            query_meta["normalization_skipped"] = (
                "Regex matching runs on raw text - the Arabic normalization "
                "toggle was ignored for this query."
            )
    if phrase:
        query_meta["phrase"] = parts
    if sort:
        query_meta["sort"] = sort
    if random_sample:
        query_meta["random_sample"] = random_sample
        query_meta["sample_seed"] = sample_seed
    if total is None:
        query_meta["total_capped"] = True
        total = len(verified)
    return ConcordanceResult(lines=lines, total=total, query=query_meta)


# --------------------------------------------------------------------------- #
# Frequency (§8.5)
# --------------------------------------------------------------------------- #


@dataclass
class FrequencyResult:
    unit: str            # "word" | "lemma" | "pos" | "root" | "pattern"
    total_tokens: int
    total_types: int
    rows: list[dict]     # [{item, freq, per_million, percent, range, range_percent}]
    sttr: float          # standardized TTR over 1000-token chunks
    lexical_diversity: dict  # {ttr, sttr, mattr, mtld, guiraud}


async def compute_frequency(
    session: AsyncSession,
    corpus_id: str,
    *,
    unit: str = "word",
    min_freq: int = 1,
    limit: int = 1000,
    include_punct: bool = False,
    document_ids: list[str] | None = None,
    stopword_set: set[str] | None = None,
    normalize_arabic: bool = False,
    normalize: bool | None = None,
    zwnj: str = "keep",
) -> FrequencyResult:
    """Word/lemma/POS/root/pattern frequency list.

    v1.0.1: root & pattern units aggregate the Arabic morph layer;
    every row carries `range` (documents containing the item) and
    `range_percent`; an optional `stopword_set` removes function words
    from the aggregation (and the totals); and the result carries the
    full lexical-diversity battery (TTR, STTR, MATTR, MTLD, Guiraud).
    """
    if unit not in ("word", "lemma", "pos", "root", "pattern"):
        unit = "word"
    # v1.2.11: language-aware normalization dispatch (legacy flag preserved).
    norm = await _resolve_norm(session, corpus_id, normalize=normalize,
                               normalize_arabic=normalize_arabic, zwnj=zwnj)
    # Issue 2: ``document_ids`` optionally restricts all counts to a subcorpus.
    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return FrequencyResult(unit=unit, total_tokens=0, total_types=0, rows=[],
                               sttr=0.0, lexical_diversity={})

    col = {"word": Token.text, "lemma": Token.lemma, "pos": Token.pos}.get(unit)
    morph_unit = unit in ("root", "pattern")

    # v2.0.8 (A3): CAMeL tags punctuation "punc" (not "punct"), so corpora
    # tagged before the pipeline fix store EVERY token with is_punct=False
    # and the SQL is_punct filter above never fired for them. For Arabic
    # corpora, filter the raw CAMeL tag (pos_fine) at query time as well.
    # English (spaCy XPOS) and other languages can never carry the CAMeL
    # tags, so gating on the corpus language keeps their results unchanged.
    corpus_row = await session.get(Corpus, corpus_id)
    arabic_corpus = bool(corpus_row is not None and (corpus_row.language or "").lower() == "ar")

    def _camel_punct_cond() -> ColumnElement[bool]:
        # Token.pos_fine is a NULLABLE model attribute; as a query-time
        # column expression it is always the SQL column — narrow for mypy.
        fine_col = cast(ColumnElement[str], Token.pos_fine)
        return func.lower(fine_col).not_in(("punc", "punct"))

    stop_cond = None
    if stopword_set and unit in ("word", "lemma"):
        lowered = func.lower(col)
        stop_cond = lowered.not_in([s.lower() for s in stopword_set])

    # v2.0.10 (Part 4): legacy corpora (ingested before the punctuation fix)
    # can hold «», … etc. as is_punct=False tokens. A token whose text trims
    # to nothing against a punctuation set has no word content — exclude it
    # from word/lemma lists without a custom SQL function (raw test engines
    # never see the connect-event registrations). Tokens that merely START or
    # END with these characters (quotes around a phrase) are unaffected.
    _PUNCT_TRIM_CHARS = "\u00ab\u00bb\u2026\u201c\u201d\"'.,;:!?()[]{}/\\-\u2014\u2013"
    no_word_cond = func.trim(col, _PUNCT_TRIM_CHARS) != ""

    def _base_where(stmt: Select[Any]) -> Select[Any]:
        if not include_punct:
            stmt = stmt.where(_is_real_token())
            if arabic_corpus:
                stmt = stmt.where(_camel_punct_cond())
            if unit in ("word", "lemma"):
                stmt = stmt.where(no_word_cond)
        if document_ids is not None:
            stmt = stmt.where(Token.document_id.in_(document_ids))
        if stop_cond is not None:
            stmt = stmt.where(stop_cond)
        return stmt

    if not morph_unit:
        # Aggregate counts + document range in one grouped query
        # v1.2.0: with normalize_arabic, GROUP BY the SQL-normalized key so
        # spelling variants (أ/ا, ة/ه, ى/ي) collapse into one row. v1.2.11:
        # ``normalize=True`` groups under the corpus language's own scalar.
        agg_col = (
            norm.sql_expr(col, wrap_lower=True)
            if (norm.enabled and unit in ("word", "lemma"))
            else col
        )

        def _grouped(extra: ColumnElement[bool] | None = None) -> Select[Any]:
            g = _base_where(
                select(
                    agg_col,
                    func.count(Token.id).label("freq"),
                    func.count(func.distinct(Token.document_id)).label("rng"),
                )
                .where(Token.version_id == version_id)
                .group_by(agg_col)
            )
            if extra is not None:
                g = g.where(extra)
            return g

        # v2.0.8 (A2): total_types must count ALL types in scope — the LIMIT
        # caps the returned rows, not the corpus's type count. Count the
        # groups of the same aggregation BEFORE the limit; when normalization
        # + stopwords are active, mirror the Python post-filter below in SQL
        # (arnorm/fanorm/... fold the stored form exactly like norm_py does).
        norm_stop_sql: list[str] | None = None
        if norm.enabled and stopword_set and unit in ("word", "lemma"):
            norm_stop_sql = [norm.norm_py(s) for s in stopword_set]
        count_src = _grouped(agg_col.not_in(norm_stop_sql) if norm_stop_sql else None)
        total_types = await session.scalar(
            select(func.count()).select_from(count_src.subquery())
        ) or 0

        rows_raw = (
            await session.execute(_grouped(None).order_by(func.count(Token.id).desc()).limit(limit))
        ).all()
        if norm.enabled and stopword_set and unit in ("word", "lemma"):
            # Post-filter with a normalized stopword set (the SQL stop_cond
            # only matches raw surface forms).
            norm_stop = {norm.norm_py(s) for s in stopword_set}
            rows_raw = [r for r in rows_raw if norm.norm_py(str(r[0])) not in norm_stop]
        total_tokens = await _corpus_size(session, version_id, document_ids)
        if arabic_corpus and not include_punct:
            # v2.0.8 (A3): the corpus-size count must skip the stored Arabic
            # punct tokens too, so per-million/percent share the same scope
            # as the rows. English keeps _corpus_size unchanged.
            cnt_stmt = _base_where(
                select(func.count(Token.id)).where(Token.version_id == version_id)
            )
            total_tokens = await session.scalar(cnt_stmt) or 0
        if stop_cond is not None:
            cnt_stmt = _base_where(
                select(func.count(Token.id)).where(Token.version_id == version_id)
            )
            total_tokens = await session.scalar(cnt_stmt) or 0
        agg_rows = [(item, freq, rng) for item, freq, rng in rows_raw]
    else:
        # root/pattern: parse the morph layer in Python (streamed)
        from sqlalchemy.orm import load_only

        tok_stmt = _base_where(
            select(Token)
            .options(load_only(Token.text, Token.morph, Token.pos_fine, Token.document_id))
            .where(Token.version_id == version_id)
        )
        if arabic_corpus:
            # v2.0.8 (A3): roots/patterns are word morphology — PUNC, DIGIT
            # and NTWS (number-words) tokens never contribute components,
            # regardless of include_punct.
            fine = func.lower(Token.pos_fine)
            tok_stmt = tok_stmt.where(
                _camel_punct_cond() & ~fine.like("digit%") & ~fine.like("ntws%")
            )
        agg: dict[str, int] = {}
        docs: dict[str, set] = {}
        total_tokens = 0
        result = await session.stream(tok_stmt)
        async for tok in result.scalars():
            component = ""
            for piece in (tok.morph or "").split("|"):
                if piece.startswith(f"{unit}="):
                    component = piece[len(unit) + 1:]
                    break
            if not component:
                continue
            total_tokens += 1
            agg[component] = agg.get(component, 0) + 1
            docs.setdefault(component, set()).add(tok.document_id)
        # Boot-stable order: freq desc then feature ascending (a stable
        # sort would keep the scan order for ties, and the scan follows
        # document_id — a fresh hex per boot).
        ordered = sorted(agg.items(), key=lambda kv: (-kv[1], kv[0]))
        # v2.0.8 (A2): the LIMIT applies to root/pattern too — it caps the
        # returned rows, while total_types counts every type in scope.
        total_types = len(ordered)
        agg_rows = [
            (item, freq, len(docs.get(item, ()))) for item, freq in ordered[:limit]
        ]

    # Lexical diversity battery (word level only — needs the token stream)
    sttr_value = 0.0
    diversity: dict[str, Any] = {}
    if unit == "word":
        from sqlalchemy.orm import load_only

        tok_stmt = (
            select(Token)
            .options(load_only(Token.text))
            .where(Token.version_id == version_id, _is_real_token())
            .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
            .execution_options(stream_results=True)
        )
        if arabic_corpus:
            # v2.0.8 (A3): the diversity battery always excludes punctuation
            # (English relies on _is_real_token); stored Arabic punct tokens
            # need the same pos_fine filter.
            tok_stmt = tok_stmt.where(_camel_punct_cond())
        if document_ids is not None:
            tok_stmt = tok_stmt.where(Token.document_id.in_(document_ids))
        chunk_ttrs: list[float] = []
        chunk: list[str] = []
        all_tokens: list[str] = []
        chunk_size = 1000
        norm_stop = {norm.norm_py(s) for s in stopword_set} if (stopword_set and norm.enabled) else None
        result = await session.stream(tok_stmt)
        async for row in result.scalars():
            t = norm.norm_py(row.text) if norm.enabled else row.text.lower()
            if stopword_set and (t in stopword_set or (norm_stop and t in norm_stop)):
                continue
            chunk.append(t)
            all_tokens.append(t)
            if len(chunk) >= chunk_size:
                chunk_ttrs.append(len(set(chunk)) / len(chunk))
                chunk = []
        # Drop the trailing short chunk (standard practice)
        if chunk_ttrs:
            sttr_value = sum(chunk_ttrs) / len(chunk_ttrs)
        elif chunk:
            sttr_value = len(set(chunk)) / len(chunk)

        from stats.measures import guiraud, mattr, mtld, type_token_ratio

        diversity = {
            "ttr": round(type_token_ratio(all_tokens), 4) if all_tokens else 0.0,
            "sttr": round(sttr_value, 4),
            "mattr": round(mattr(all_tokens), 4) if all_tokens else 0.0,
            "mtld": round(mtld(all_tokens), 2) if all_tokens else 0.0,
            "guiraud": round(guiraud(all_tokens), 4) if all_tokens else 0.0,
        }
        if stopword_set:
            total_tokens = len(all_tokens)

    rows = []
    for item, freq, rng in agg_rows:
        if freq < min_freq:
            continue
        per_million = (freq / total_tokens * 1_000_000) if total_tokens else 0.0
        percent = (freq / total_tokens * 100) if total_tokens else 0.0
        rows.append({
            "item": item,
            "freq": freq,
            "per_million": round(per_million, 2),
            "percent": round(percent, 4),
            "range": rng,
            "range_percent": None,  # filled below against docs in scope
        })

    # Fill range_percent against the number of documents in scope
    n_docs = await _doc_count(session, corpus_id, document_ids)
    for r in rows:
        r["range_percent"] = round(r["range"] / n_docs * 100, 2) if n_docs else 0.0

    return FrequencyResult(
        unit=unit,
        total_tokens=total_tokens,
        total_types=total_types,
        rows=rows,
        sttr=round(sttr_value, 4),
        lexical_diversity=diversity,
    )


async def _doc_count(
    session: AsyncSession, corpus_id: str, document_ids: list[str] | None = None
) -> int:
    """Number of documents in the corpus (or subcorpus scope)."""
    stmt = select(func.count(Document.id)).where(Document.corpus_id == corpus_id)
    if document_ids is not None:
        stmt = stmt.where(Document.id.in_(document_ids))
    return await session.scalar(stmt) or 0


# --------------------------------------------------------------------------- #
# Collocation (§8.6)
# --------------------------------------------------------------------------- #


@dataclass
class CollocationResult:
    node: str
    window: int
    span_left: int
    span_right: int
    min_freq: int
    measures: list[str]
    rows: list[dict]
    warnings: list[str]


# v1.2.14 (P1.1): process-level memoised vocabulary aggregation.
# A single network request fires 15+1 compute_collocations() calls with
# the SAME (version_id, level, fold_signature, document_ids) — the vocab
# scan was repeated 15 times for a result that does not change. The cache
# is keyed on those four values; the Counter it returns is the same
# object every call. Bounded by a 256-entry LRU to prevent unbounded
# growth across corpora.
import collections as _collections  # noqa: E402
import threading as _threading  # noqa: E402

_VOCAB_CACHE: OrderedDict[tuple, tuple[Counter, int]] = _collections.OrderedDict()
_VOCAB_CACHE_LOCK = _threading.Lock()
_VOCAB_CACHE_MAX = 256


# v1.2.14-8 (r8, P0-1): global corpus-data epoch. Both memo caches below are
# keyed by (version_id, ...) — but a document delete (or an add into an
# existing corpus) keeps the SAME annotation version, so the key is
# unchanged and the stale Counter was served forever (clear_vocab_cache()
# had no production caller — field report: numbers did not move after a
# document delete). Every mutating endpoint bumps this counter and BOTH
# cache keys carry it, so the very next scan misses exactly once.
_data_epoch_lock = _threading.Lock()
_data_epoch: int = 0


def current_data_epoch() -> int:
    """The current corpus-data generation (part of every cache key)."""
    with _data_epoch_lock:
        return _data_epoch


def bump_data_epoch() -> None:
    """Invalidate every corpus-data memo cache lazily.

    Called by mutating endpoints (document delete/add, corpus/project
    delete, recompile/clean, subcorpus + metadata edits). Lazy is
    deliberate: a bulk mutation costs one integer increment, and the next
    scan repopulates what it actually needs.
    """
    global _data_epoch
    with _data_epoch_lock:
        _data_epoch += 1


def reset_data_epoch() -> None:
    """Test isolation hook."""
    global _data_epoch
    with _data_epoch_lock:
        _data_epoch = 0


def _vocab_cache_key(version_id: str, level: str, norm, document_ids) -> tuple:
    """Build a hashable cache key. `norm` is the resolved normalizer.

    v1.2.14-8 (r8): the leading element is the global data epoch — document
    deletes / adds keep the same version_id, so without it the stale Counter
    was served forever (P0-1 field report).
    """
    norm_sig = (getattr(norm, "lang", ""), bool(getattr(norm, "enabled", False)))
    if document_ids is None:
        doc_sig: tuple = ()
    else:
        doc_sig = tuple(sorted(document_ids))
    return (current_data_epoch(), version_id, level, norm_sig, doc_sig)


async def _get_folded_vocab(session: AsyncSession, version_id: str,
                            level: str, norm, document_ids) -> tuple[Counter, int]:
    """Return (folded Counter, N) for the corpus, memoised per call signature.

    The whole-corpus GROUP BY aggregation is the dominant cost of every
    collocation scan; for a single network request, it produces the same
    Counter 15 times. This helper caches it so the cost is paid once.
    """
    key = _vocab_cache_key(version_id, level, norm, document_ids)
    with _VOCAB_CACHE_LOCK:
        cached = _VOCAB_CACHE.get(key)
        if cached is not None:
            _VOCAB_CACHE.move_to_end(key)
            return cached
    # Cache miss — compute.
    col = {"word": Token.text, "lemma": Token.lemma}[level]
    _is_real_token_v1 = _is_real_token()
    vocab_stmt = (
        select(col, func.count(Token.id))
        .where(Token.version_id == version_id, _is_real_token_v1)
        .group_by(col)
    )
    if document_ids is not None:
        vocab_stmt = vocab_stmt.where(Token.document_id.in_(document_ids))
    # Fold under the same rule as the node so 'The'/'the' / كِتَاب/كتاب
    # collapse into one row.
    if norm.enabled and norm.lang != "ar":
        def fold(t: str) -> str:
            return norm.norm_py(_fold(t))
    else:
        fold = _ar_fold if norm.enabled else _fold
    vocab_rows = (await session.execute(vocab_stmt)).all()

    def _fold_vocab_rows() -> Counter:
        counts: Counter = Counter()
        for text, cnt in vocab_rows:
            if text and not text.isspace():
                counts[fold(text)] += cnt
        return counts

    # v1.2.14-6: the fold-aggregation sweep is pure Python over potentially
    # hundreds of thousands of types — run it in a worker thread so the
    # event loop keeps serving concurrent requests while it runs.
    folded_counts = await asyncio.to_thread(_fold_vocab_rows)
    N = sum(folded_counts.values())
    out = (folded_counts, N)
    with _VOCAB_CACHE_LOCK:
        _VOCAB_CACHE[key] = out
        _VOCAB_CACHE.move_to_end(key)
        while len(_VOCAB_CACHE) > _VOCAB_CACHE_MAX:
            _VOCAB_CACHE.popitem(last=False)
    return out


def clear_vocab_cache() -> None:
    """Drop the vocab cache. Tests call this to assert cache behaviour."""
    with _VOCAB_CACHE_LOCK:
        _VOCAB_CACHE.clear()


# v1.2.14-6: process-level memoisation of collocation RESULTS (candidates,
# pre-limit). The network endpoint's center scan re-issues the exact scan
# the flat collocation table just ran (same version, node, window,
# min_freq), and a re-click on the same node re-pays it again. The cache is
# keyed on EVERYTHING that can change the outcome and is version-scoped, so
# a recompile naturally misses. Bounded LRU, same discipline as the vocab
# cache above; rows are copied per call so callers never alias the payload.
_COLLOC_CACHE: OrderedDict[tuple[Any, ...], tuple[list[dict[str, Any]], list[str]]] = (
    _collections.OrderedDict()
)
_COLLOC_CACHE_LOCK = _threading.Lock()
_COLLOC_CACHE_MAX = 64


def clear_colloc_cache() -> None:
    """Drop the collocation result cache. Tests call this to assert behaviour."""
    with _COLLOC_CACHE_LOCK:
        _COLLOC_CACHE.clear()


def _colloc_cache_key(
    version_id: str,
    level: str,
    sl: int,
    sr: int,
    min_freq: int,
    measures: list[str],
    node_lower: str,
    node_folded: str,
    norm: _Norm,
    document_ids: list[str] | None,
    pos_include: list[str] | None,
    pos_exclude: list[str] | None,
    stopword_set: set[str] | None,
    node_vocalized: bool = False,
) -> tuple[Any, ...]:
    """Hashable key covering every input that can change a collocation result.

    The resolved _Norm is fingerprinted as (enabled, lang, legacy, zwnj) —
    that tuple fully determines both the SQL-side expression and the
    Python-side fold used for matching and aggregation.
    """
    norm_sig = (
        bool(getattr(norm, "enabled", False)),
        getattr(norm, "lang", ""),
        bool(getattr(norm, "legacy", False)),
        getattr(norm, "zwnj", "keep"),
    )
    doc_sig: tuple[Any, ...] = () if document_ids is None else tuple(sorted(document_ids))
    inc_sig = tuple(sorted(p.upper() for p in (pos_include or ())))
    exc_sig = tuple(sorted(p.upper() for p in (pos_exclude or ())))
    stop_sig: tuple[Any, ...] | None = None if not stopword_set else tuple(sorted(stopword_set))
    # v1.2.14-8 (r8): leading data epoch — see _vocab_cache_key (P0-1).
    return (
        current_data_epoch(),
        version_id, level, sl, sr, min_freq, tuple(measures),
        node_lower, node_folded, norm_sig, doc_sig, inc_sig, exc_sig, stop_sig,
        node_vocalized,
    )


def _colloc_scan_core(
    rows_raw: Sequence[Any],
    *,
    node_folded: str,
    fold: Callable[[str], str],
    sl: int,
    sr: int,
    fx: int,
    folded_counts: Counter[str],
    N: int,
    min_freq: int,
    measures: list[str],
    stopword_set: set[str] | None,
    stop_norm: set[str] | None,
    inc: list[str],
    exc: list[str],
    lemma_level: bool = False,
    node_exact: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The pure-Python half of compute_collocations (v1.2.14-6).

    Extracted verbatim — identical sentence assembly, window sweep, folding
    rule and measure set — so it can run in a worker thread via
    asyncio.to_thread. A frequent node on a large corpus spends multiple
    SECONDS in this sweep; on the event loop that stalled every concurrent
    request (and the shell's 3 s health probe) for the whole duration — the
    r4 field report's failed GET /corpora/{id} and the spurious self-heal
    restart both trace back to this blocking. rows_raw and folded_counts are
    read-only here; every mutated structure is local to this call.
    """
    sentences: dict[tuple[str, int], list[tuple[int, str, str, str]]] = defaultdict(list)
    # v2.0.10 (Part 1 item 1): rows carry the lemma column
    # (doc, sent, tok, text, lemma, is_punct, pos). Direct callers of this
    # helper (the v2.0.9 consistency test pins the cap semantics through the
    # pre-lemma 6-tuple shape) are still accepted: lemma defaults to "" and
    # the surface path is used.
    for row in rows_raw:
        if len(row) == 7:
            doc_id, sent_idx, tok_idx, text, lemma, is_punct, pos = row
        else:
            doc_id, sent_idx, tok_idx, text, is_punct, pos = row
            lemma = ""
        if is_punct or pos == "SPACE" or (text and text.isspace()):
            continue
        # v2.0.10 (Part 4): legacy corpora (ingested before the punctuation
        # fix) can hold «», … etc. as is_punct=False tokens — a token whose
        # text has no letter/digit character is never a collocate.
        if text and not any(ch.isalnum() for ch in text):
            continue
        sentences[(doc_id, sent_idx)].append((tok_idx, text, lemma or "", pos or ""))

    def _pos_allowed(pos: str) -> bool:
        if inc and not any(pos.startswith(p) for p in inc):
            return False
        if exc and any(pos.startswith(p) for p in exc):
            return False
        return True

    O_counter: Counter[str] = Counter()
    surfaces: dict[str, Counter[str]] = defaultdict(Counter)
    skipped_stop = 0
    for toks in sentences.values():
        clean = toks
        for i, (_idx, text, _lemma, _pos) in enumerate(clean):
            # v2.0.10 (Part 1 item 1): the node is re-matched on the LEVEL
            # column — at lemma level fold(lemma), not the surface text. A
            # vocalized query (node_exact set) matches the stored lemma
            # exactly, mirroring the SQL node condition.
            if lemma_level:
                if node_exact is not None:
                    is_node = _lemma.lower() == node_exact.lower()
                else:
                    is_node = fold(_lemma or text) == node_folded
            else:
                is_node = fold(text) == node_folded
            if not is_node:
                continue
            lo = max(0, i - sl)
            hi = min(len(clean), i + sr + 1)
            for j in range(lo, hi):
                if j == i:
                    continue
                collocate_text, collocate_lemma, collocate_pos = (
                    clean[j][1], clean[j][2], clean[j][3],
                )
                if stopword_set and (
                    collocate_text.lower() in stopword_set
                    or (stop_norm and fold(collocate_text) in stop_norm)
                ):
                    skipped_stop += 1
                    continue
                if not _pos_allowed(collocate_pos):
                    continue
                # v2.0.10 (Part 1 item 1): collocates key on the LEVEL column
                # (fold(lemma) at lemma level) so O and the display aggregate
                # under the same namespace as the lemma-vocabulary marginals
                # (fx/fy from _get_folded_vocab at the same level). Surface
                # forms stay display-only (surfaces[key]).
                key = (
                    fold(collocate_lemma)
                    if lemma_level and collocate_lemma
                    else fold(collocate_text)
                )
                O_counter[key] += 1
                surfaces[key][collocate_text] += 1

    # --- measures per candidate ------------------------------------------- #
    # v2.0.9 (consistency fix): the window sweep counts window SLOTS (a node
    # token contributes one slot per collocate token in its window), which can
    # exceed the node's own corpus frequency fx. The contingency-table shape
    # requires the capped count a = min(o, fx, fy) — one co-occurrence per
    # node token — and that capped count is what the row displays as O and
    # feeds to log-likelihood, χ² and Fisher. Previously the min_freq gate,
    # MI, t-score, Dice, logDice and ΔP used the raw slot count instead, so a
    # pair could display O=1 while its MI was computed from 3. Every measure
    # now reads the SAME observed count (the displayed O), so the numbers in
    # one row cannot contradict each other.
    candidates: list[dict[str, Any]] = []
    warnings: list[str] = []
    chi2_warned = False
    for key, o in O_counter.items():
        fy = folded_counts.get(key, 0)
        if fy == 0:
            continue
        a = min(o, fx, fy)
        if a < min_freq:
            continue
        b = fx - a
        c = fy - a
        d = N - fx - fy + a
        if b < 0 or c < 0 or d < 0:
            continue

        # Most frequent surface form; ties break lexicographically —
        # most_common(1) tie order follows the row scan order, which
        # follows document_id (fresh hex per boot).
        display = min(surfaces[key].items(), key=lambda kv: (-kv[1], kv[0]))[0]
        row: dict[str, Any] = {"collocate": display, "O": a, "fx": fx, "fy": fy, "N": N}
        if "mi" in measures:
            row["mi"] = round(mutual_information(O=a, R=fx, C=fy, N=N), 4)
        if "t_score" in measures:
            row["t_score"] = round(t_score(O=a, R=fx, C=fy, N=N), 4)
        if "log_likelihood" in measures:
            row["log_likelihood"] = round(log_likelihood_2x2(a, b, c, d), 4)
        if "dice" in measures:
            row["dice"] = round(dice_coefficient(joint=a, fx=fx, fy=fy), 4)
        if "log_dice" in measures:
            row["log_dice"] = round(log_dice(joint=a, fx=fx, fy=fy), 4)
        if "chi_square" in measures:
            row["chi_square"] = round(chi_square_2x2(a, b, c, d), 4)
            row["chi2_min_expected"] = round(chi2_min_expected(a, b, c, d), 4)
            if not chi2_warned and row["chi2_min_expected"] < 5:
                warnings.append(
                    "Some χ² expected cell counts are below 5 (Cochran rule) - "
                    "treat χ² as indicative for sparse pairs; prefer log-likelihood or Fisher."
                )
                chi2_warned = True
        if "fisher" in measures:
            row["fisher"] = round(fisher_exact_2x2(a, b, c, d), 6)
        if "delta_p" in measures:
            dp_yx, dp_xy = delta_p(joint=a, fx=fx, fy=fy, N=N)
            row["delta_p_y_given_x"] = round(dp_yx, 4)
            row["delta_p_x_given_y"] = round(dp_xy, 4)
        candidates.append(row)

    def _sort_key(r: dict[str, Any]) -> float:
        return r.get("log_likelihood", 0.0) or r.get("mi", 0.0) or float(r.get("O", 0))
    # Boot-stable order (gold-diff G-032, 2026-10-30): a stable sort keeps
    # the PRE-sort order for measure ties, and that order follows the token
    # scan — document_id is a fresh hex per boot. Measure desc, then
    # collocate ascending.
    candidates.sort(key=lambda r: (-_sort_key(r), str(r.get("collocate", ""))))

    if skipped_stop and stopword_set:
        warnings.append(f"{skipped_stop} collocate tokens were excluded as stopwords.")

    return candidates, warnings


async def compute_collocations(
    session: AsyncSession,
    corpus_id: str,
    node: str,
    *,
    level: Literal["word", "lemma"] = "word",
    window: int = 5,
    span_left: int | None = None,
    span_right: int | None = None,
    min_freq: int = 3,
    measures: list[str] | None = None,
    limit: int = 100,
    document_ids: list[str] | None = None,
    pos_include: list[str] | None = None,
    pos_exclude: list[str] | None = None,
    stopword_set: set[str] | None = None,
    normalize_arabic: bool = False,
    normalize: bool | None = None,
    zwnj: str = "keep",
) -> CollocationResult:
    """Compute collocation measures for `node` against all co-occurring tokens.

    v1.0.1 methodological alignment (Church & Hanks 1990 / Sketch Engine
    convention): the marginals are WHOLE-CORPUS frequencies —

      O  = co-occurrences of node + y within the span, same sentence
      fx = corpus frequency of node (accent/case-folded)
      fy = corpus frequency of y (accent/case-folded)
      N  = corpus size (real tokens)

    Previously fy and N were computed only within node-containing
    sentences, which made rankings incomparable with other tools. Span
    may be asymmetric (span_left / span_right default to `window`).
    Collocates aggregate under the same folding rule as the node, so
    'The'/'the' and كِتَاب/كتاب are single rows. ``pos_include`` /
    ``pos_exclude`` filter collocates by UPOS prefix; ``stopword_set``
    removes function words from the candidate pool. `warnings` carries
    methodological notices (e.g. χ² Cochran validity) for the UI.
    """
    if measures is None:
        measures = [
            "mi", "t_score", "log_likelihood", "dice", "log_dice",
            "chi_square", "delta_p", "fisher",
        ]
    sl = window if span_left is None else max(0, min(20, span_left))
    sr = window if span_right is None else max(0, min(20, span_right))
    warnings: list[str] = []

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return CollocationResult(node=node, window=window, span_left=sl, span_right=sr,
                                 min_freq=min_freq, measures=measures, rows=[], warnings=warnings)

    col = {"word": Token.text, "lemma": Token.lemma}[level]

    # v1.2.0 (item 6): normalize_arabic swaps the folding function for the
    # Arabic-aware one — node, collocates and marginals fold identically.
    # v1.2.11: normalize=True folds under the corpus language's own rules.
    norm = await _resolve_norm(session, corpus_id, normalize=normalize,
                               normalize_arabic=normalize_arabic, zwnj=zwnj)
    if norm.enabled and norm.lang != "ar":
        def fold(t: str) -> str:
            return norm.norm_py(_fold(t))
    else:
        fold = _ar_fold if norm.enabled else _fold
    stop_norm = {norm.norm_py(s) for s in stopword_set} if (stopword_set and norm.enabled) else None

    node_lower = node.lower()
    node_folded = fold(node)

    # v1.2.14-6: memoised result lookup. The network endpoint's center scan
    # re-issues the exact query the flat collocation table just ran, and
    # same-params re-clicks re-pay it again — serve those from the LRU.
    # Rows are copied per call so callers can never alias the cached payload.
    # v2.0.11 hotfix: the call used to pass 14 positional args against a
    # 14-parameter signature — the diacritics bool landed on pos_include,
    # pos_include→pos_exclude, pos_exclude→stopword_set and
    # stopword_set→node_vocalized. A vocalised Arabic lemma query crashed
    # ("'bool' object is not iterable"), pos/stopword filters were silently
    # corrupted, and vocalised/unvocalised nodes SHARED one cache entry.
    # node_vocalized is now a keyword argument, after stopword_set.
    cache_key = _colloc_cache_key(
        version_id, level, sl, sr, min_freq, measures,
        node_lower, node_folded, norm, document_ids,
        pos_include, pos_exclude, stopword_set,
        node_vocalized=_has_ar_diacritics(node) if level == "lemma" else False,
    )
    with _COLLOC_CACHE_LOCK:
        cached = _COLLOC_CACHE.get(cache_key)
        if cached is not None:
            _COLLOC_CACHE.move_to_end(cache_key)
            cached_rows, cached_warnings = cached
            return CollocationResult(
                node=node, window=window, span_left=sl, span_right=sr,
                min_freq=min_freq, measures=measures,
                rows=[dict(r) for r in cached_rows[:limit]],
                warnings=list(cached_warnings),
            )

    # --- 1. node sentences (window scan scope) ---------------------------- #
    # v2.0.10 (Part 1 item 2): lemma-level matching policy — an UNVOCALIZED
    # query ignores diacritics on BOTH sides (ar_strip is the SQL mirror of
    # the Python _fold, so حُكُومَة matches حكومة); a VOCALIZED query matches
    # the stored lemma exactly.
    if norm.enabled:
        node_cond = (norm.sql_expr(col, wrap_lower=True) == norm.norm_py(node_lower)) & _is_real_token()
    elif level == "lemma" and not _has_ar_diacritics(node):
        node_cond = (func.ar_strip(func.lower(col)) == node_folded) & _is_real_token()
    elif level == "lemma":
        node_cond = (func.lower(col) == node_lower) & _is_real_token()
    else:
        node_cond = (
            ((func.lower(col) == node_lower) | (func.lower(col) == node_folded))
            & _is_real_token()
        )
    node_sent_stmt = (
        select(Token.document_id, Token.sentence_idx)
        .where(Token.version_id == version_id, node_cond)
        .distinct()
    )
    if document_ids is not None:
        node_sent_stmt = node_sent_stmt.where(Token.document_id.in_(document_ids))
    node_sentences = {
        (r[0], r[1]) for r in (await session.execute(node_sent_stmt)).all()
    }
    if not node_sentences:
        return CollocationResult(node=node, window=window, span_left=sl, span_right=sr,
                                 min_freq=min_freq, measures=measures, rows=[], warnings=warnings)

    # --- 2. whole-corpus vocabulary (folded) for marginals ---------------- #
    # v1.2.14 (P1.1): memoised — a single network request fires 15+1
    # compute_collocations() calls with the same (version_id, level, norm,
    # document_ids). The vocab scan was repeated 15 times; the cache makes
    # it once. See _get_folded_vocab() above.
    folded_counts, N = await _get_folded_vocab(session, version_id, level, norm, document_ids)
    if level == "lemma" and _has_ar_diacritics(node):
        # vocalized node: fx must be the EXACT vocalized lemma's corpus
        # frequency — the folded vocabulary aggregates every vocalization
        # variant under one key, which would inflate the contingency table
        # (and disagree with the concordance total for the same query).
        fx_stmt = (
            select(func.count())
            .where(Token.version_id == version_id, func.lower(col) == node_lower,
                   _is_real_token())
        )
        if document_ids is not None:
            fx_stmt = fx_stmt.where(Token.document_id.in_(document_ids))
        fx = int((await session.execute(fx_stmt)).scalar() or 0)
    else:
        fx = folded_counts.get(node_folded, 0)
    if fx == 0:
        return CollocationResult(node=node, window=window, span_left=sl, span_right=sr,
                                 min_freq=min_freq, measures=measures, rows=[], warnings=warnings)

    # --- 3. fetch node-sentence tokens for the window scan ---------------- #
    # v1.2.10: this used to build one OR branch per node sentence
    # (or_(*[(doc==d) & (sent==s), ...])). A frequent node on a ~100K-token
    # corpus produces thousands of branches and SQLite hard-fails at depth
    # 1000 ("Expression tree is too large") — a 500 the Student Mode soak
    # test (scripts/soak_student_load.py) hit deterministically. It is now
    # a SELF-JOIN: the node side reuses the exact node condition (aliases
    # carry their own real-token predicate), the sentence-mate side rides
    # the document_id index — bounded query plan, no expression tree, and
    # IDENTICAL semantics (all tokens of every node sentence, deduped).
    #
    # v1.2.14-2: force the join order with LEFT JOIN. SQLite's planner
    # sometimes scans s_tok first on large corpora, producing a 50-100x
    # slowdown on the dominant per-call cost of compute_collocations.
    # INNER JOIN allows the planner to reorder; LEFT JOIN forbids it —
    # the left table (n_tok, filtered to the few node-word matches) must
    # be scanned first, then s_tok rides the (version_id, document_id,
    # sentence_idx) index. The agent's check_network_cost.py diagnostic
    # script confirmed the row sets are identical between INNER JOIN and
    # CROSS JOIN here; LEFT JOIN produces the same rows too because every
    # node sentence has matching s_tok rows (the join keys are a foreign-
    # key-like triplet). Semantically equivalent to v1.2.14-2; only the
    # join operator changes (INNER -> LEFT OUTER).
    from sqlalchemy.orm import aliased

    n_tok = aliased(Token, name="n_tok")
    s_tok = aliased(Token, name="s_tok")
    col_n = {"word": n_tok.text, "lemma": n_tok.lemma}[level]
    n_real = (n_tok.is_punct == False) & (n_tok.pos != "SPACE")  # noqa: E712
    if norm.enabled:
        n_cond = (norm.sql_expr(col_n, wrap_lower=True) == norm.norm_py(node_lower)) & n_real
    elif level == "lemma" and not _has_ar_diacritics(node):
        n_cond = (func.ar_strip(func.lower(col_n)) == node_folded) & n_real
    elif level == "lemma":
        n_cond = (func.lower(col_n) == node_lower) & n_real
    else:
        n_cond = (
            (func.lower(col_n) == node_lower) | (func.lower(col_n) == node_folded)
        ) & n_real
    stmt = (
        select(
            s_tok.document_id,
            s_tok.sentence_idx,
            s_tok.token_idx,
            s_tok.text.label("text"),
            s_tok.lemma.label("lemma"),
            s_tok.is_punct,
            s_tok.pos,
        )
        .select_from(n_tok)
        .join(
            s_tok,
            (s_tok.version_id == n_tok.version_id)
            & (s_tok.document_id == n_tok.document_id)
            & (s_tok.sentence_idx == n_tok.sentence_idx),
            isouter=True,  # v1.2.14-2: LEFT JOIN forbids SQLite from reordering
        )
        .where(n_tok.version_id == version_id, n_cond)
        .distinct()
        .order_by(s_tok.document_id, s_tok.sentence_idx, s_tok.token_idx)
    )
    if document_ids is not None:
        stmt = stmt.where(s_tok.document_id.in_(document_ids))
    rows_raw = (await session.execute(stmt)).all()

    # v1.2.14-6: the window sweep + measures are pure Python over the fetched
    # rows (possibly hundreds of thousands of tokens). Run them in a worker
    # thread so the event loop keeps serving concurrent requests — health
    # probes, corpus-detail fetches, other users' queries — while it runs.
    inc = [p.upper() for p in (pos_include or [])]
    exc = [p.upper() for p in (pos_exclude or [])]
    candidates, warnings = await asyncio.to_thread(
        _colloc_scan_core,
        rows_raw,
        node_folded=node_folded,
        fold=fold,
        sl=sl,
        sr=sr,
        fx=fx,
        folded_counts=folded_counts,
        N=N,
        min_freq=min_freq,
        measures=measures,
        stopword_set=stopword_set,
        stop_norm=stop_norm,
        inc=inc,
        exc=exc,
        lemma_level=(level == "lemma"),
        node_exact=(node if (level == "lemma" and _has_ar_diacritics(node)) else None),
    )

    # v1.2.14-6: memoise the FULL candidate set (pre-limit) + warnings.
    with _COLLOC_CACHE_LOCK:
        _COLLOC_CACHE[cache_key] = (candidates, warnings)
        _COLLOC_CACHE.move_to_end(cache_key)
        while len(_COLLOC_CACHE) > _COLLOC_CACHE_MAX:
            _COLLOC_CACHE.popitem(last=False)

    return CollocationResult(
        node=node,
        window=window,
        span_left=sl,
        span_right=sr,
        min_freq=min_freq,
        measures=measures,
        # v1.2.14-6: copies, not the cached dicts themselves — callers must
        # never be able to mutate the memoised payload (the cache-hit path
        # above already copies).
        rows=[dict(r) for r in candidates[:limit]],
        warnings=warnings,
    )


# --------------------------------------------------------------------------- #
# Collocation network mesh — ONE pass for every pivot×known pair (v1.2.14-6)
# --------------------------------------------------------------------------- #


async def compute_collocation_mesh(
    session: AsyncSession,
    corpus_id: str,
    pivots: list[str],
    known: list[str],
    *,
    level: Literal["word", "lemma"] = "word",
    window: int = 5,
    span_left: int | None = None,
    span_right: int | None = None,
    min_freq: int = 3,
    document_ids: list[str] | None = None,
    normalize_arabic: bool = False,
    normalize: bool | None = None,
    zwnj: str = "keep",
) -> dict[str, list[dict[str, Any]]]:
    """Co-occurrence counts for MANY pivots at once, in a single scan.

    The collocation network's depth-2 mesh previously issued one full
    compute_collocations() scan per pivot (14 window scans per build at the
    shipped top_n). Every scan re-fetched the pivot's node sentences and
    re-counted every window token in Python — that is what pushed large
    Arabic corpora past the network endpoint's deadline (r4 field report:
    HTTP 504 on the collocation network).

    This helper answers every pivot → known pair in ONE pass:

      1. one self-join fetches the tokens of every sentence containing ANY
         pivot (the node-side predicate is a single IN / OR list, so the
         planner still does one n_tok-first scan with the LEFT JOIN order
         v1.2.14-2 established);
      2. one window sweep counts ordered pairs (pivot → known) with the
         EXACT semantics of compute_collocations: same real-token filter,
         same fold rule, same ±window span, same sentence scope, same
         ordered (x=pivot, y=collocate) direction;
      3. the association measures run per surviving pair — all eight of
         them, so the frontend can re-weight edges without a refetch.

    Only collocates whose folded form is in `known` are counted, so the
    mesh can never add a node the graph has not admitted. `pivots` and
    `known` are DISPLAY forms (the strings the graph / flat-table rows
    actually carry); matching happens on the folded forms so case and
    diacritic variants line up exactly like the flat table.

    Returns {pivot_display: [row, ...]} with rows shaped like
    compute_collocations rows (collocate / O / fx / fy / N + measures),
    sorted deterministically. No stopword or POS filters — the network
    endpoints never pass any.
    """
    sl = window if span_left is None else max(0, min(20, span_left))
    sr = window if span_right is None else max(0, min(20, span_right))

    # Dedupe while preserving order — a repeated pivot must not double-count.
    seen: set[str] = set()
    uniq_pivots: list[str] = []
    for p in pivots:
        if p and p not in seen:
            seen.add(p)
            uniq_pivots.append(p)
    if not uniq_pivots or not known:
        return {}

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return {}

    norm = await _resolve_norm(session, corpus_id, normalize=normalize,
                               normalize_arabic=normalize_arabic, zwnj=zwnj)
    # Annotate first: assigning the nested def and the module-level folder
    # to one Callable-typed name keeps mypy from comparing param names.
    fold: Callable[[str], str]
    if norm.enabled and norm.lang != "ar":
        def _fold_normed(t: str) -> str:
            return norm.norm_py(_fold(t))
        fold = _fold_normed
    else:
        fold = _ar_fold if norm.enabled else _fold

    # Folded pivot keys → first display form; folded known keys → display.
    # First-wins keeps the mapping deterministic for a given input order.
    pivot_by_fold: dict[str, str] = {}
    for p in uniq_pivots:
        pivot_by_fold.setdefault(fold(p), p)
    known_by_fold: dict[str, str] = {}
    for k in known:
        if k:
            known_by_fold.setdefault(fold(k), k)
    if not pivot_by_fold or not known_by_fold:
        return {}

    # Whole-corpus marginals (memoised — the center scan already paid this).
    folded_counts, N = await _get_folded_vocab(session, version_id, level, norm, document_ids)

    from sqlalchemy.orm import aliased

    n_tok = aliased(Token, name="n_tok")
    s_tok = aliased(Token, name="s_tok")
    col_n = {"word": n_tok.text, "lemma": n_tok.lemma}[level]
    n_real = (n_tok.is_punct == False) & (n_tok.pos != "SPACE")  # noqa: E712
    if norm.enabled:
        pivot_norms = [norm.norm_py(p.lower()) for p in uniq_pivots]
        n_cond = (norm.sql_expr(col_n, wrap_lower=True).in_(pivot_norms)) & n_real
    else:
        n_cond = or_(
            *[
                (func.lower(col_n) == p.lower()) | (func.lower(col_n) == fold(p))
                for p in uniq_pivots
            ]
        ) & n_real
    stmt = (
        select(
            s_tok.document_id,
            s_tok.sentence_idx,
            s_tok.token_idx,
            s_tok.text.label("text"),
            s_tok.is_punct,
            s_tok.pos,
        )
        .select_from(n_tok)
        .join(
            s_tok,
            (s_tok.version_id == n_tok.version_id)
            & (s_tok.document_id == n_tok.document_id)
            & (s_tok.sentence_idx == n_tok.sentence_idx),
            isouter=True,  # LEFT JOIN forbids SQLite from reordering (v1.2.14-2)
        )
        .where(n_tok.version_id == version_id, n_cond)
        .distinct()
        .order_by(s_tok.document_id, s_tok.sentence_idx, s_tok.token_idx)
    )
    if document_ids is not None:
        stmt = stmt.where(s_tok.document_id.in_(document_ids))
    rows_raw = (await session.execute(stmt)).all()

    pivot_folds = set(pivot_by_fold)
    known_folds = set(known_by_fold)

    def _mesh_count() -> Counter[tuple[str, str]]:
        """Ordered-pair window sweep — runs in a worker thread (read-only inputs)."""
        sentences: dict[tuple[str, int], list[tuple[int, str, str]]] = defaultdict(list)
        for doc_id, sent_idx, tok_idx, text, is_punct, pos in rows_raw:
            if is_punct or pos == "SPACE" or (text and text.isspace()):
                continue
            sentences[(doc_id, sent_idx)].append((tok_idx, text, pos or ""))
        pairs: Counter[tuple[str, str]] = Counter()
        for toks in sentences.values():
            folds = [fold(t) for _i, t, _p in toks]
            for i, pf in enumerate(folds):
                if pf not in pivot_folds:
                    continue
                lo = max(0, i - sl)
                hi = min(len(folds), i + sr + 1)
                for j in range(lo, hi):
                    if j == i:
                        continue
                    kf = folds[j]
                    if kf in known_folds:
                        pairs[(pf, kf)] += 1
        return pairs

    pair_counts = await asyncio.to_thread(_mesh_count)

    out: dict[str, list[dict[str, Any]]] = {}
    for (pf, kf), o in sorted(pair_counts.items()):
        fx = folded_counts.get(pf, 0)
        fy = folded_counts.get(kf, 0)
        if fx == 0 or fy == 0:
            continue
        # v2.0.9: same consistency rule as _colloc_scan_core — the capped
        # co-occurrence count drives the min_freq gate AND every measure
        # (the raw window-slot count o can exceed fx and previously made
        # MI/t-score/Dice/logDice/ΔP disagree with the displayed O and the
        # 2x2-table measures).
        a = min(o, fx, fy)
        if a < min_freq:
            continue
        b = fx - a
        c = fy - a
        d = N - fx - fy + a
        if b < 0 or c < 0 or d < 0:
            continue
        dp_yx, dp_xy = delta_p(joint=a, fx=fx, fy=fy, N=N)
        row: dict[str, Any] = {
            "collocate": known_by_fold[kf],
            "O": a, "fx": fx, "fy": fy, "N": N,
            "mi": round(mutual_information(O=a, R=fx, C=fy, N=N), 4),
            "t_score": round(t_score(O=a, R=fx, C=fy, N=N), 4),
            "log_likelihood": round(log_likelihood_2x2(a, b, c, d), 4),
            "dice": round(dice_coefficient(joint=a, fx=fx, fy=fy), 4),
            "log_dice": round(log_dice(joint=a, fx=fx, fy=fy), 4),
            "chi_square": round(chi_square_2x2(a, b, c, d), 4),
            "chi2_min_expected": round(chi2_min_expected(a, b, c, d), 4),
            "delta_p_y_given_x": round(dp_yx, 4),
            "delta_p_x_given_y": round(dp_xy, 4),
            "fisher": round(fisher_exact_2x2(a, b, c, d), 6),
        }
        out.setdefault(pivot_by_fold[pf], []).append(row)
    return out


# --------------------------------------------------------------------------- #
# Keyness (§8.7) — significance + effect size, always together (§4 Principle 3)
# --------------------------------------------------------------------------- #


@dataclass
class KeynessResult:
    target_corpus_id: str
    reference_corpus_id: str
    measures: list[str]
    positive_keywords: list[dict]   # over-represented in target
    negative_keywords: list[dict]   # under-represented in target
    N1: int
    N2: int
    warnings: list = None  # methodological notices for the UI

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []


async def compute_keyness(
    session: AsyncSession,
    target_corpus_id: str,
    reference_corpus_id: str,
    *,
    min_freq: int = 5,
    measures: list[str] | None = None,
    limit: int = 100,
    target_document_ids: list[str] | None = None,
    # v2.0.13-rc1 (E3/F-impl-2): the reference side can now also be scoped to
    # a document set (a subcorpus or a metadata-matched group) — e.g.
    # "news vs academic WITHIN the same corpus". None keeps the whole
    # reference corpus (previous behavior, unchanged).
    reference_document_ids: list[str] | None = None,
    stopword_set: set[str] | None = None,
    normalize_arabic: bool = False,
    normalize: bool | None = None,
    zwnj: str = "keep",
) -> KeynessResult:
    # Issue 2: ``target_document_ids`` optionally restricts the TARGET corpus
    # side of the comparison to a subcorpus (the reference side is unaffected).
    """Compare target vs reference corpus. Returns both significance and
    effect-size measures (§4 Principle 3) — never present one without the other.

    Raises ``ValueError`` if either corpus has no ingested annotation version.
    Previously the function silently returned an empty KeynessResult
    (N1=0, N2=0, no keywords), which made "fake-loaded" reference corpora
    (a corpus row with no documents/tokens) look like "keyness found no
    keywords" — a misleading non-failure. The API layer now surfaces this
    as a 422 so the UI can tell the user *why* keyness is empty instead
    of pretending it succeeded.
    """
    if measures is None:
        measures = ["log_likelihood", "chi_square", "log_ratio", "pct_diff", "simple_maths", "odds_ratio"]

    # v1.2.11: normalization policy resolved on the TARGET corpus language
    # (applied to both sides so the comparison stays internally consistent).
    norm = await _resolve_norm(session, target_corpus_id, normalize=normalize,
                               normalize_arabic=normalize_arabic, zwnj=zwnj)

    target_vid = await _latest_version_id(session, target_corpus_id)
    ref_vid = await _latest_version_id(session, reference_corpus_id)
    if not target_vid:
        raise ValueError(
            f"Target corpus '{target_corpus_id}' has no ingested annotation version. "
            f"Upload documents to it first (Your Corpus → Upload)."
        )
    if not ref_vid:
        raise ValueError(
            f"Reference corpus '{reference_corpus_id}' has no ingested annotation version. "
            f"The reference corpus must contain real tokens for keyness to be meaningful. "
            f"If you used 'Bundled → Load' to create this reference, that flow only "
            f"created an empty corpus row - use the new /api/v1/reference-corpora/ "
            f"endpoints to install a real bundled reference, or upload a reference "
            f"corpus file via the Upload tab."
        )

    # Word freqs in each corpus.
    # v2.0.9 (keyness-validity fix): the full vocabulary counts are fetched
    # for BOTH corpora — no SQL-level min_freq pre-filter. The earlier
    # "Fix #10" HAVING pre-filter corrupted the analysis itself: N1/N2 were
    # summed AFTER the filter, so they excluded every rare word and
    # stopword (a 3,000-token corpus reported N1≈2,094), and a word seen 3
    # times in the reference was reported as f2=0 when it passed min_freq
    # in the target (Log Ratio inflated, e.g. 10.24 instead of 7.64).
    # min_freq is a display/candidate threshold, not a corpus definition:
    # N1/N2 below are the true (stoplist-adjusted) corpus sizes, and the
    # per-word counts stay exact. The candidate reduction the old filter
    # bought still happens in Python below (rows are only built for words
    # meeting min_freq in at least one corpus).
    #
    # Group by lower(text), not raw text. Without this, a word split across
    # case variants (sentence-initial "The" vs. mid-sentence "the") is
    # counted as two separate types, which makes the function inconsistent
    # with compute_keyness_with_reference_list() in
    # reference_corpus/keyness_bridge.py, which lowercases target tokens to
    # match the lowercase bundled frequency lists (BE06, Leipzig, etc).
    async def _freqs(vid: str, document_ids: list[str] | None = None) -> Counter:
        # v1.2.0 (item 6): normalize_arabic aggregates under the SQL arnorm
        # key so أ/ا, ة/ه, ى/ي variants count as one type in BOTH corpora.
        # v1.2.11: normalize=True uses the target language's own scalar.
        text_norm = (
            norm.sql_expr(Token.text, wrap_lower=True)
            if norm.enabled
            else func.lower(Token.text)
        )
        stmt = (
            select(text_norm, func.count(Token.id))
            .where(Token.version_id == vid, _is_real_token())
            .group_by(text_norm)
        )
        if document_ids is not None:
            stmt = stmt.where(Token.document_id.in_(document_ids))
        counter = Counter({text: count for text, count in (await session.execute(stmt)).all()})
        if stopword_set:
            # Stoplist removal is an intentional methodological choice (both
            # corpora lose the same words, and the response warns about it),
            # so the stoplisted tokens are also excluded from N1/N2.
            for sw in stopword_set:
                counter.pop(norm.norm_py(sw) if norm.enabled else sw.lower(), None)
        return counter

    target_freqs = await _freqs(target_vid, target_document_ids)
    ref_freqs = await _freqs(ref_vid, reference_document_ids)
    # True corpus sizes over the (stoplist-adjusted) vocabulary — independent
    # of min_freq, so size-dependent measures (log-likelihood, χ², Log Ratio,
    # %DIFF, odds ratio) are not biased against rare words and stopwords.
    N1 = sum(target_freqs.values())
    N2 = sum(ref_freqs.values())

    # Candidate words: everything in either corpus; rows are only built for
    # words meeting min_freq in at least one corpus (the old SQL HAVING
    # pre-filter achieved the same reduction but corrupted N1/N2 and zeroed
    # genuinely-present reference counts).
    all_words = set(target_freqs) | set(ref_freqs)
    rows: list[KeynessRow] = []
    for word in all_words:
        f1 = target_freqs.get(word, 0)
        f2 = ref_freqs.get(word, 0)
        if f1 < min_freq and f2 < min_freq:
            continue
        kr = compute_keyness_row(word, f1, f2, N1, N2, smooth=1.0)
        rows.append(kr)

    # v2.0.0 (F4): exact per-word p-values + Benjamini–Hochberg FDR
    # correction over ALL tested words (the full candidate set, computed
    # before sorting/limiting). Per-word LL thresholds like 3.84 ignore
    # that thousands of words are tested simultaneously and overstate
    # significance; q_bh < 0.05 is the defensible criterion.
    ll_vals = [r.measures.get("log_likelihood", 0.0) for r in rows]
    p_vals = [p_value_ll(ll) if math.isfinite(ll) else 1.0 for ll in ll_vals]
    q_vals = benjamini_hochberg(p_vals)
    for r, p, q in zip(rows, p_vals, q_vals, strict=True):
        r.measures["p_ll"] = round(p, 6)
        r.measures["q_bh"] = round(q, 6)

    # Sort by log_likelihood descending, then split via the shared helper —
    # G² is unsigned, so the direction comes from the SIGNED effect size
    # (log_ratio), never from the sign of log_likelihood. Ties break by
    # term ascending — a plain reverse sort is stable on the PRE-sort
    # order, which for equal G² comes from hash-randomized dict iteration
    # (observed: the same corpus produced 'i goal to my is' vs
    # 'i goal is to my' across PYTHONHASHSEED values), so frozen gold
    # values like "third positive keyword" were not reproducible.
    rows.sort(key=lambda r: (-r.measures.get("log_likelihood", 0.0), r.term))
    positive, negative = split_keywords_by_direction(
        [
            (r, r.measures.get("log_likelihood", 0.0), r.measures.get("log_ratio", 0.0))
            for r in rows
        ],
        limit=limit,
    )

    return KeynessResult(
        target_corpus_id=target_corpus_id,
        reference_corpus_id=reference_corpus_id,
        measures=measures,
        positive_keywords=positive,
        negative_keywords=negative,
        N1=N1,
        N2=N2,
        warnings=(
            ([f"{len(stopword_set)} stopwords excluded from both corpora."] if stopword_set else [])
            + ([f"{_norm_description(norm)} applied to both corpora."] if norm.enabled else [])
            + [
                f"{len(rows)} words tested; log-likelihood thresholds are PER-WORD. "
                f"Significance after multiple-testing correction = q_bh < 0.05 "
                f"(Benjamini–Hochberg FDR); always read alongside an effect size "
                f"(log_ratio / pct_diff)."
            ]
        ),
    )


# Kept as a backwards-compatible alias for any external importer; the
# proper instance type is stats.measures.KeynessRow (the previous
# `type(compute_keyness_row(...))` construction produced type[X], which
# type-checks as the class object rather than an instance).
KeynessRow_dict = KeynessRow


# --------------------------------------------------------------------------- #
# Dispersion (§8.9)
# --------------------------------------------------------------------------- #


@dataclass
class DispersionResult:
    term: str
    juillands_d: float
    gries_dp: float
    gries_dp_norm: float
    range: int            # documents containing the term
    range_percent: float
    per_part_freqs: list[int]
    part_sizes: list[int]  # tokens per document (for size-weighted DP)


async def compute_dispersion(
    session: AsyncSession,
    corpus_id: str,
    term: str,
    *,
    level: Literal["word", "lemma"] = "word",
    # v2.0.13-rc1 (F-impl-2): dispersion across a SUBCORPUS's documents —
    # parts are the restricted document set; formulas unchanged.
    document_ids: list[str] | None = None,
) -> DispersionResult:
    """Dispersion across documents (corpus parts).

    v1.0.1: Gries' DP now uses size-weighted expected proportions (document
    token counts), DP-norm is reported for cross-corpus comparability, and
    range/range_percent are included. v2.0.9: Juilland's D is computed on
    per-part relative frequencies (fᵢ / part size), the textbook definition —
    raw counts gave spuriously low D whenever document lengths differed
    (identical relative frequency over a 1,000-token and a 100-token part
    scored D≈0.18 instead of 1.0). DP remains the preferred measure for
    strongly heterogeneous corpora.
    """
    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return DispersionResult(term=term, juillands_d=0.0, gries_dp=0.0,
                                gries_dp_norm=0.0, range=0, range_percent=0.0,
                                per_part_freqs=[], part_sizes=[])

    col = {"word": Token.text, "lemma": Token.lemma}[level]

    # v2.0.10 (Part 1 item 2): lemma-level matching policy as in
    # compute_collocations/search_concordance — unvocalized query strips
    # diacritics on both sides; vocalized query matches exactly.
    if level == "lemma" and not _has_ar_diacritics(term):
        term_cond = func.ar_strip(func.lower(col)) == _fold(term.lower())
    elif level == "lemma":
        term_cond = func.lower(col) == term.lower()
    else:
        term_cond = func.lower(col) == term.lower()

    # Frequency per document (term)
    stmt = (
        select(Token.document_id, func.count(Token.id))
        .where(Token.version_id == version_id, term_cond)
        .group_by(Token.document_id)
    )
    if document_ids is not None:
        stmt = stmt.where(Token.document_id.in_(document_ids))
    per_doc_counter: Counter = Counter()
    for doc_id, cnt in (await session.execute(stmt)).all():
        per_doc_counter[doc_id] = cnt

    # All documents as parts, with per-document token counts as part sizes
    docs_stmt = select(Document.id).where(Document.corpus_id == corpus_id)
    if document_ids is not None:
        docs_stmt = docs_stmt.where(Document.id.in_(document_ids))
    all_doc_ids = [r[0] for r in (await session.execute(docs_stmt)).all()]
    size_stmt = (
        select(Token.document_id, func.count(Token.id))
        .where(Token.version_id == version_id, _is_real_token())
        .group_by(Token.document_id)
    )
    if document_ids is not None:
        size_stmt = size_stmt.where(Token.document_id.in_(document_ids))
    doc_sizes = {doc_id: cnt for doc_id, cnt in (await session.execute(size_stmt)).all()}
    per_part = [per_doc_counter.get(did, 0) for did in all_doc_ids]
    sizes = [doc_sizes.get(did, 0) for did in all_doc_ids]

    in_range = sum(1 for f in per_part if f > 0)
    n_docs = len(all_doc_ids)
    return DispersionResult(
        term=term,
        juillands_d=round(juillands_d(per_part, sizes=sizes), 4),
        gries_dp=round(gries_dp(per_part, sizes=sizes), 4),
        gries_dp_norm=round(gries_dp_norm(per_part, sizes=sizes), 4),
        range=in_range,
        range_percent=round(in_range / n_docs * 100, 2) if n_docs else 0.0,
        per_part_freqs=per_part,
        part_sizes=sizes,
    )


# --------------------------------------------------------------------------- #
# v1.0.1 — Document statistics, metadata-group pivot, readability
# --------------------------------------------------------------------------- #


async def compute_document_stats(
    session: AsyncSession,
    corpus_id: str,
) -> list[dict]:
    """Per-document statistics table: tokens, types, sentences, TTR, LIX, RIX.

    Flesch formulas are computed per document only when the detected language
    is English (syllable counting is not valid for Arabic script); LIX/RIX
    are language-neutral and always reported.
    """
    from stats.readability import readability_from_counts

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return []

    docs_stmt = select(Document).where(Document.corpus_id == corpus_id).order_by(Document.filename)
    documents = (await session.execute(docs_stmt)).scalars().all()

    tok_stmt = (
        select(Token.document_id, Token.sentence_idx, Token.text, Token.is_punct, Token.pos)
        .where(Token.version_id == version_id)
        .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
    )

    per_doc: dict[str, dict[str, Any]] = {}
    for doc_id, sent_idx, text, is_punct, pos in (await session.execute(tok_stmt)).all():
        d = per_doc.setdefault(doc_id, {
            "tokens": 0, "types": set(), "sentences": set(),
            "long_words": 0, "sent_token_texts": [],
        })
        if is_punct or pos == "SPACE" or (text and text.isspace()):
            continue
        d["tokens"] += 1
        d["types"].add(text.lower())
        d["sentences"].add(sent_idx)
        t = text.strip(".,;:!?'\"()[]{}")
        if len(t) > 6:
            d["long_words"] += 1

    out = []
    for doc in documents:
        d = per_doc.get(doc.id)
        if d is None:
            continue
        words = d["tokens"]
        sents = len(d["sentences"])
        language = doc.detected_language or ""
        panel = readability_from_counts(
            words=words, sentences=sents, syllables=0,
            long_words=d["long_words"], language=language,
        )
        out.append({
            "document_id": doc.id,
            "filename": doc.filename,
            "language": language,
            "tokens": words,
            "types": len(d["types"]),
            "sentences": sents,
            "ttr": round(len(d["types"]) / words, 4) if words else 0.0,
            "avg_sentence_length": panel["avg_sentence_length"],
            "lix": panel["lix"],
            "rix": panel["rix"],
        })
    return out


async def compute_corpus_readability(
    session: AsyncSession,
    corpus_id: str,
) -> dict:
    """Corpus-level readability panel.

    Words, sentences and long words come from the token tables; syllables
    are summed only over English documents (detected_language == 'en'), so
    the Flesch family is a corpus-weighted blend of its English parts.
    LIX/RIX are language-neutral and use every document.
    """
    from stats.readability import count_syllables_en, readability_from_counts

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return {}

    docs_stmt = select(Document.id, Document.detected_language).where(Document.corpus_id == corpus_id)
    doc_langs: dict[str, str] = {
        doc_id: (lang or "") for doc_id, lang in (await session.execute(docs_stmt)).all()
    }

    tok_stmt = (
        select(Token.document_id, Token.sentence_idx, Token.text, Token.is_punct, Token.pos)
        .where(Token.version_id == version_id)
        .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
    )
    words = 0
    sentences: set[tuple[str, int]] = set()
    long_words = 0
    syllables = 0
    for doc_id, sent_idx, text, is_punct, pos in (await session.execute(tok_stmt)).all():
        if is_punct or pos == "SPACE" or (text and text.isspace()):
            continue
        words += 1
        sentences.add((doc_id, sent_idx))
        stripped = text.strip(".,;:!?'\"()[]{}")
        if len(stripped) > 6:
            long_words += 1
        if doc_langs.get(doc_id) == "en":
            syllables += count_syllables_en(text)

    panel = readability_from_counts(
        words=words, sentences=len(sentences), syllables=syllables,
        long_words=long_words, language="en",
    )
    # If the corpus has no English documents at all, suppress the Flesch scores
    if not any(lang == "en" for lang in doc_langs.values()):
        panel["flesch_reading_ease"] = None
        panel["flesch_kincaid_grade"] = None
        panel["note"] = (
            "Flesch scores require English text (syllable counting); "
            "LIX/RIX are reported for every language."
        )
    panel["documents"] = len(doc_langs)
    return panel


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (E2): balanced-comparison guard (S1 accuracy).
#
# Statistics are UNCHANGED: this helper only attaches size metadata to
# responses so an answer built on a 3-document "group" carries its own
# instability warning instead of passing as a finding. The thresholds are
# HEURISTICS, not cited constants — they read from settings
# (CORPUSMIND_COMPARISON_MIN_DOCS / _MIN_TOKENS, defaults 5 / 2,000) so a
# study can justify its own cut-offs.
# --------------------------------------------------------------------------- #


def _comparison_thresholds() -> tuple[int, int]:
    """(min_docs, min_tokens) from settings — lazy import (settings → storage
    is a leaf; stats imports it lazily to keep the import graph simple)."""
    try:
        from app.settings import get_settings

        s = get_settings()
        return int(s.comparison_min_docs), int(s.comparison_min_tokens)
    except Exception:
        return 5, 2_000


def comparison_thresholds() -> dict:
    """The active thresholds, echoed in responses so every consumer sees the
    cut-offs that produced a warning."""
    docs, tokens = _comparison_thresholds()
    return {"min_docs": docs, "min_tokens": tokens}


def build_comparison_meta(
    *,
    target_docs: int,
    target_tokens: int,
    reference_docs: int,
    reference_tokens: int,
) -> dict:
    """Size metadata + instability warning for any target-vs-reference
    comparison. ``warning`` is present when either side falls below the
    configured thresholds — the caller reports it verbatim, never drops it."""
    min_docs, min_tokens = _comparison_thresholds()
    meta: dict = {
        "target": {"docs": int(target_docs), "tokens": int(target_tokens)},
        "reference": {"docs": int(reference_docs), "tokens": int(reference_tokens)},
        "thresholds": {"min_docs": min_docs, "min_tokens": min_tokens},
    }
    small_sides = []
    if target_docs < min_docs or target_tokens < min_tokens:
        small_sides.append("target")
    if reference_docs < min_docs or reference_tokens < min_tokens:
        small_sides.append("reference")
    if small_sides:
        meta["warning"] = (
            "results unstable at this sample size — treat as exploratory "
            f"({' and '.join(small_sides)} below the {min_docs}-document / "
            f"{min_tokens:,}-token threshold)"
        )
    return meta


# --------------------------------------------------------------------------- #
# v2.0.13-rc1: PER-TEXT group comparison (Brezina & Meyerhoff 2014).
#
# Pooled-token frequencies hide between-text variation: a corpus-internal
# comparison built on aggregate counts treats every token as independent and
# overstates significance (Brezina & Meyerhoff 2014, "Significance or
# importance?"). The comparison below uses PER-TEXT rates (per million) as
# the observations: Mann–Whitney U for two groups, Kruskal–Wallis H for
# three or more, each with an effect size. scipy is an existing engine
# dependency (pyproject `scipy>=1.13`, spec hiddenimports) — no new package.
# --------------------------------------------------------------------------- #


def per_text_effect_size_mw(u: float, n1: int, n2: int) -> dict:
    """Rank-biserial r for Mann–Whitney: r = 2*U1/(n1*n2) − 1 (negative when
    the second group tends to larger values). Bounded [−1, 1]."""
    if n1 <= 0 or n2 <= 0:
        return {"name": "rank_biserial", "value": 0.0}
    r = 2.0 * float(u) / (n1 * n2) - 1.0
    return {"name": "rank_biserial", "value": round(max(-1.0, min(1.0, r)), 4)}


def per_text_effect_size_kw(h: float, n: int, k: int) -> dict:
    """Epsilon-squared for Kruskal–Wallis: ε² = H / (n − 1) (Tomczak &
    Tomczak 2014). Bounded [0, 1]."""
    if n <= 1:
        return {"name": "epsilon_squared", "value": 0.0}
    value = max(0.0, min(1.0, float(h) / (n - 1)))
    return {"name": "epsilon_squared", "value": round(value, 4)}


async def compute_per_text_comparison(
    session: AsyncSession,
    corpus_id: str,
    meta_field: str,
    term: str,
    *,
    unit: str = "word",
    document_ids: list[str] | None = None,
    doc_groups: dict[str, str] | None = None,
) -> dict:
    """Per-text rate comparison of ONE term across the metadata groups.

    Observations are per-DOCUMENT rates (term freq ÷ document tokens × 1e6),
    NOT pooled counts. Two groups → Mann–Whitney U (exact when n ≤ 8 per
    group, normal approximation otherwise) + rank-biserial r; three or more
    → Kruskal–Wallis H + ε². Documents missing the field or holding no
    tokens are excluded (reported honestly)."""
    from statistics import median as _median

    from scipy import stats as _sp_stats

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return {"term": term, "unit": unit, "groups": [], "note": "no annotation version"}

    if doc_groups is None:
        docs_stmt = select(Document.id, Document.meta).where(Document.corpus_id == corpus_id)
        if document_ids is not None:
            docs_stmt = docs_stmt.where(Document.id.in_(document_ids))
        doc_groups = {}
        for doc_id, meta in (await session.execute(docs_stmt)).all():
            value = (meta or {}).get(meta_field)
            doc_groups[doc_id] = str(value) if value not in (None, "") else UNCATEGORISED

    col = {"word": Token.text, "lemma": Token.lemma, "pos": Token.pos}.get(unit, Token.text)
    term_cond = func.lower(col) == term.lower()
    tok_stmt = (
        select(Token.document_id, func.count(Token.id))
        .where(Token.version_id == version_id, term_cond)
        .group_by(Token.document_id)
    )
    if document_ids is not None:
        tok_stmt = tok_stmt.where(Token.document_id.in_(document_ids))
    term_counts = {doc_id: cnt for doc_id, cnt in (await session.execute(tok_stmt)).all()}

    size_stmt = (
        select(Token.document_id, func.count(Token.id))
        .where(Token.version_id == version_id, _is_real_token())
        .group_by(Token.document_id)
    )
    if document_ids is not None:
        size_stmt = size_stmt.where(Token.document_id.in_(document_ids))
    doc_sizes = {doc_id: cnt for doc_id, cnt in (await session.execute(size_stmt)).all()}

    rates: dict[str, list[float]] = {}
    for doc_id, group in doc_groups.items():
        n = doc_sizes.get(doc_id, 0)
        if n <= 0:
            continue
        rate = term_counts.get(doc_id, 0) / n * 1_000_000
        rates.setdefault(group, []).append(rate)

    group_names = sorted(rates.keys())
    groups_out = [
        {
            "group": g,
            "docs": len(rates[g]),
            "mean_rate_per_million": round(sum(rates[g]) / len(rates[g]), 2) if rates[g] else 0.0,
            "median_rate_per_million": round(float(_median(rates[g])), 2) if rates[g] else 0.0,
        }
        for g in group_names
    ]

    usable = [(g, rs) for g, rs in rates.items() if len(rs) >= 1]
    if len(usable) < 2:
        return {
            "term": term,
            "unit": unit,
            "groups": groups_out,
            "test": None,
            "note": "Not enough documents with tokens for a per-text test.",
        }

    try:
        if len(usable) == 2:
            g1, rs1 = usable[0]
            g2, rs2 = usable[1]
            res = _sp_stats.mannwhitneyu(rs1, rs2, alternative="two-sided", method="auto")
            u_stat, p_value = float(res.statistic), float(res.pvalue)
            # scipy's U corresponds to the FIRST sample — rank-biserial from U1.
            effect = per_text_effect_size_mw(u_stat, len(rs1), len(rs2))
            test_out = {
                "name": "mannwhitney",
                "groups": [g1, g2],
                "statistic": {"name": "U", "value": round(u_stat, 2)},
                "p": round(p_value, 6),
                "effect_size": effect,
                "note": (
                    "Per-text rates (per million), Mann–Whitney U two-sided — "
                    "between-text variation is respected (Brezina & Meyerhoff "
                    "2014). Effect size: rank-biserial r."
                ),
            }
        else:
            samples = [rs for _, rs in usable]
            h_stat, p_value = _sp_stats.kruskal(*samples)
            n_total = sum(len(rs) for rs in samples)
            effect = per_text_effect_size_kw(float(h_stat), n_total, len(samples))
            test_out = {
                "name": "kruskal_wallis",
                "groups": [g for g, _ in usable],
                "statistic": {"name": "H", "value": round(float(h_stat), 4)},
                "p": round(float(p_value), 6),
                "effect_size": effect,
                "note": (
                    "Per-text rates (per million), Kruskal–Wallis H — "
                    "between-text variation is respected (Brezina & Meyerhoff "
                    "2014). Effect size: ε² = H/(n−1)."
                ),
            }
    except ValueError as e:
        # Degenerate samples (all identical rates, n too small for the exact
        # permutation set) — honest note instead of a fake test result.
        return {
            "term": term,
            "unit": unit,
            "groups": groups_out,
            "test": None,
            "note": f"Per-text test not computable for this sample: {e}",
        }

    min_docs, _ = _comparison_thresholds()
    small = [g for g, rs in usable if len(rs) < min_docs]
    if small:
        test_out["warning"] = (
            f"groups below the {min_docs}-document threshold: {', '.join(small)} — "
            "treat as exploratory"
        )
    return {"term": term, "unit": unit, "groups": groups_out, "test": test_out}


async def compute_group_frequency(
    session: AsyncSession,
    corpus_id: str,
    meta_field: str,
    *,
    unit: str = "word",
    min_freq: int = 1,
    limit: int = 200,
    document_ids: list[str] | None = None,
    stopword_set: set[str] | None = None,
    date_part: str | None = None,
) -> dict:
    """Frequency pivot by a metadata variable (genre, year, register, …).

    v1.0.1 — the 'process metadata' workflow: documents are grouped by
    ``Document.meta[meta_field]`` (missing values become '(uncategorised)'),
    and per-group raw + per-million frequencies are returned side by side
    so categories can be compared directly.

    v2.0.13-rc1 (E1):
      * ``date_part="year"|"year_month"`` buckets a DATE field's ISO values;
      * ``groups_meta`` echoes the field's schema type + coverage percentage
        so every consumer can read group sizes against data completeness;
      * group ORDER follows the profile: enum values in schema order,
        integer years ascending, date buckets ascending, free fields by
        token frequency. "(uncategorised)" keeps its exact spelling and is
        ordered FIRST so it never masquerades as a category.
    """
    if unit not in ("word", "lemma", "pos"):
        unit = "word"
    if date_part not in (None, "year", "year_month"):
        date_part = None

    # v2.0.13-rc1: the project profile decides the field's type/order.
    field_type: str | None = None
    schema_order: list[str] | None = None
    try:
        corpus = await session.get(Corpus, corpus_id)
        project = (
            await session.get(Project, corpus.project_id)
            if corpus is not None and corpus.project_id
            else None
        )
        if project is not None:
            from storage.metadata import ensure_default_schema

            schema = ensure_default_schema(project)
            for f in schema.get("fields", []):
                if f.get("key") == meta_field:
                    field_type = f.get("type")
                    schema_order = [str(v) for v in f.get("values", [])]
                    break
    except Exception:
        field_type = None

    version_id = await _latest_version_id(session, corpus_id)
    if not version_id:
        return {
            "meta_field": meta_field,
            "unit": unit,
            "groups": [],
            "rows": [],
            "groups_meta": {"field": meta_field, "type": field_type, "coverage": None},
        }

    docs_stmt = select(Document.id, Document.meta).where(Document.corpus_id == corpus_id)
    if document_ids is not None:
        docs_stmt = docs_stmt.where(Document.id.in_(document_ids))
    doc_group: dict[str, str] = {}
    doc_metas: dict[str, dict[str, Any]] = {}
    for doc_id, meta in (await session.execute(docs_stmt)).all():
        meta = meta or {}
        doc_metas[doc_id] = meta
        value = meta.get(meta_field)
        if value in (None, ""):
            doc_group[doc_id] = UNCATEGORISED
        elif field_type == "date" and date_part:
            s = str(value)
            if date_part == "year":
                doc_group[doc_id] = s[:4] if len(s) >= 4 and s[:4].isdigit() else UNCATEGORISED
            else:
                doc_group[doc_id] = s[:7] if len(s) >= 7 and s[:4].isdigit() else UNCATEGORISED
        else:
            doc_group[doc_id] = str(value)

    # E1: coverage for the pivot field (over the WHOLE corpus, not just the
    # restricted scope — completeness is a corpus-design property).
    coverage_pct: float | None = None
    try:
        all_meta_rows: Sequence[Any] = (
            (await session.execute(select(Document.meta).where(Document.corpus_id == corpus_id)))
            .scalars()
            .all()
        )
        all_metas = [m or {} for m in all_meta_rows]
        filled = sum(1 for m in all_metas if m.get(meta_field) not in (None, ""))
        coverage_pct = round(filled / len(all_metas) * 100, 1) if all_metas else 0.0
    except Exception:
        coverage_pct = None

    col = {"word": Token.text, "lemma": Token.lemma, "pos": Token.pos}[unit]
    tok_stmt = (
        select(Token.document_id, col)
        .where(Token.version_id == version_id, _is_real_token())
    )
    if document_ids is not None:
        tok_stmt = tok_stmt.where(Token.document_id.in_(document_ids))

    stop_lower = {s.lower() for s in stopword_set} if stopword_set else set()
    freqs: dict[str, Counter] = defaultdict(Counter)
    group_tokens: Counter = Counter()
    for doc_id, text in (await session.execute(tok_stmt)).all():
        group = doc_group.get(doc_id, UNCATEGORISED)
        key = text if unit == "pos" else text.lower()
        if stop_lower and unit != "pos" and key in stop_lower:
            continue
        freqs[group][key] += 1
        group_tokens[group] += 1

    def _group_sort_key(g: str) -> tuple:
        if g == UNCATEGORISED:
            return (0, 0, "")  # always first, never mistaken for a category
        if schema_order is not None:
            try:
                return (1, schema_order.index(g), "")
            except ValueError:
                return (2, 0, g)  # values outside the vocabulary, alphabetical
        if field_type == "integer" or (field_type == "date" and date_part):
            try:
                return (1, float(g), "")
            except ValueError:
                return (2, 0, g)
        if field_type == "date":
            try:
                return (1, float(g[:4]), g)
            except ValueError:
                return (2, 0, g)
        return (1, -group_tokens[g], g)  # free fields: frequency desc

    groups = sorted(freqs.keys(), key=_group_sort_key)
    totals: Counter = Counter()
    for g in groups:
        totals.update(freqs[g])
    # Boot-stable order: count desc then item ascending (most_common() tie
    # order follows per-group dict insertion, which follows document_id —
    # a fresh hex per boot). Filter first, then truncate.
    top_items = [
        item
        for item, _ in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
        if totals[item] >= min_freq
    ][:limit]

    rows = []
    for item in top_items:
        row = {"item": item, "total": totals[item], "groups": {}}
        for g in groups:
            f = freqs[g].get(item, 0)
            n = group_tokens[g]
            row["groups"][g] = {
                "freq": f,
                "per_million": round(f / n * 1_000_000, 2) if n else 0.0,
            }
        rows.append(row)

    return {
        "meta_field": meta_field,
        "unit": unit,
        "groups": [
            {"name": g, "documents": sum(1 for v in doc_group.values() if v == g),
             "tokens": group_tokens[g]}
            for g in groups
        ],
        "rows": rows,
        "groups_meta": {
            "field": meta_field,
            "type": field_type or "string",
            "coverage": coverage_pct,
            "date_part": date_part,
        },
    }
