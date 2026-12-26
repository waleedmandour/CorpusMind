"""
General-language NLP pipeline (§8.1).

Wraps spaCy (the default) so the rest of the engine doesn't care which
backend produced the annotations. v1.2.11 adds an optional Stanza backend
for languages without an official spaCy model (Urdu, Hindi, Farsi); all
backends conform to the same `Pipeline` interface and emit the same
CoNLL-U-compatible token rows that storage/models.Token expects.
"""
from __future__ import annotations

import functools
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.logging import get_logger

# v2.0.3 rebuild: spaCy raises E088 ("Text of length N exceeds maximum of
# 1000000") for any single nlp() call above max_length — converted RTF text
# and other large files died at tag time with a cryptic error. Documents are
# instead processed in paragraph-bounded chunks comfortably below the limit;
# sentence indices stay continuous and the document remains ONE analysis
# unit (unlike splitting the file into separate uploads).
#
# Hardening (post-2.0.3-tag): the chunk size also bounds the spaCy share of
# PEAK MEMORY, which is why it is set well below the 1,000,000-char E088
# limit. Measured on a 1-CPU / 4 GB Linux sandbox (spaCy 3.8, en_core_web_sm,
# ner disabled): one 300k-char chunk peaks at ~1.0 GB RSS; with the previous
# 900k setting a 1.3M-char document OOM-killed the engine at ~3.9 GB.
# Re-measure on your hardware before treating these numbers as constants —
# they are a sanity check, not spec. Scope note: the bound covers the
# spaCy-processing share only — the materialized sentence/token structures
# parse_document() returns (and the DB write buffers) still grow linearly
# with document size, so very large files can exhaust a small machine.
MAX_CHUNK_CHARS = 300_000

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ParsedToken:
    """One token with its annotations — produced by a pipeline, consumed by storage."""
    text: str
    lemma: str
    pos: str          # UPOS
    pos_fine: str     # XPOS
    morph: str        # UD features, "Feature=Value|Feature2=Value2"
    dep_head: int     # 1-indexed; 0 = root
    dep_rel: str      # UD relation
    is_punct: bool
    is_stop: bool


@dataclass(frozen=True, slots=True)
class ParsedSentence:
    tokens: list[ParsedToken]


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    sentences: list[ParsedSentence]

    @property
    def token_count(self) -> int:
        return sum(len(s.tokens) for s in self.sentences)

    @property
    def type_count(self) -> int:
        return len({t.text for s in self.sentences for t in s.tokens})


@dataclass(frozen=True, slots=True)
class PipelineInfo:
    """Reproducibility info — pinned to a corpus version (§4.8)."""
    backend: str       # "spacy" | "stanza" | "camel" | ...
    model_name: str    # e.g. "en_core_web_sm"
    model_version: str
    spacy_version: str
    language: str
    # v1.2.12: True when the real model could not be loaded and the pipeline
    # degraded to spacy.blank() (tokenization only — no POS/lemma/parse).
    # Callers MUST record this on the AnnotationVersion / pipeline_recipe so
    # a degraded corpus is detectable and re-taggable later. Without this
    # flag the version row claimed the requested model name even though the
    # blank pipeline ran — silent POS-less ingestion (field report: POS-KWIC
    # returns nothing for every uploaded corpus).
    degraded: bool = False


class Pipeline(Protocol):
    def info(self) -> PipelineInfo: ...
    def parse(self, text: str) -> Iterator[ParsedSentence]: ...
    def parse_document(self, text: str) -> ParsedDocument: ...


# --------------------------------------------------------------------------- #
# spaCy implementation
# --------------------------------------------------------------------------- #


def _versioned_model_dir(model_dir: Path, model_name: str) -> Path | None:
    """Resolve the loadable data directory inside a spaCy model package.

    A pip-installed spaCy model package is laid out as::

        en_core_web_sm/
            __init__.py, meta.json           ← package root
            en_core_web_sm-3.8.0/            ← versioned data dir
                config.cfg, meta.json, tagger/, tok2vec/, ...

    ``config.cfg`` lives in the VERSIONED subdir, not at the root — only the
    package's own ``__init__.py`` knows how to descend into it (that is what
    ``spacy.load("en_core_web_sm")`` does in a normal environment). Passing
    the package ROOT to ``spacy.load()`` fails with E053 "Could not read
    config file" — the exact bug that made every shipped bundle fall back to
    the blank pipeline and tag every token 'X' (v2.0.11 POS field report).

    Returns the versioned subdir when it holds a config.cfg, the package
    root itself when that is directly loadable (a bare data dir with
    config.cfg at the top), and None when neither looks loadable.
    """
    if not model_dir.is_dir():
        return None
    if (model_dir / "config.cfg").exists():
        return model_dir
    for child in sorted(model_dir.glob(f"{model_name}-*")):
        if child.is_dir() and (child / "config.cfg").exists():
            return child
    return None


class SpaCyPipeline:
    """Wraps a spaCy Language object.

    Loads the model lazily on first use so the engine starts fast even when
    a project hasn't been opened yet. spaCy models are heavy (~50 MB).
    """

    def __init__(self, model_name: str = "en_core_web_sm", language: str = "en") -> None:
        self._model_name = model_name
        self._language = language
        self._nlp = None
        self._info: PipelineInfo | None = None

    def _load(self) -> None:
        if self._nlp is not None:
            return
        import spacy
        log.info("spacy_loading", model=self._model_name)

        # PyInstaller FIX: spacy.load("en_core_web_sm") uses spaCy's
        # data-path resolution which can fail in frozen environments.
        # Try multiple strategies in order:
        #   1. spacy.load(model_name) — standard, works in dev
        #   2. import the model package + spacy.load(package_path)
        #   3. Search sys.path for the model package dir
        #   4. spacy.blank(lang) with tokenizer only — degraded fallback

        nlp = None

        # Strategy 1: standard spaCy load
        try:
            nlp = spacy.load(self._model_name)
        except OSError:
            log.info("spacy_strategy1_failed", model=self._model_name)

        # Strategy 2: import the package and call ITS OWN loader.
        # Freeze analysis (v2.0.12, POS-'all X' field report): spacy.load(name)
        # (strategy 1) dies with E050 in PyInstaller-frozen apps because
        # spacy.util.is_package() requires the model wheel's pip metadata
        # (importlib.metadata.distribution) and PyInstaller does not collect
        # .dist-info for hidden-imported model packages. Passing the package
        # DIRECTORY to spacy.load() dies with E053 — config.cfg is not at the
        # package root (see _versioned_model_dir). The module itself imports
        # fine in the frozen app (collect_submodules puts it in the PYZ), so
        # call its own load(): metadata-free, and the exact call
        # spacy.util.load_model_from_package makes in a normal environment.
        if nlp is None:
            try:
                import importlib
                mod = importlib.import_module(self._model_name)
                log.info("spacy_strategy2_import", model=self._model_name)
                loader = getattr(mod, "load", None)
                if callable(loader):
                    nlp = loader()
            except Exception as e:
                log.info("spacy_strategy2_failed", error=str(e))

        # Strategy 3: filesystem search (PyInstaller _internal dir + sys.path)
        # loading the resolved VERSIONED data dir, never the package root.
        if nlp is None:
            try:
                import sys
                search_paths = [*sys.path, os.path.join(os.path.dirname(sys.executable), "_internal")]
                for search_dir in search_paths:
                    versioned = _versioned_model_dir(
                        Path(search_dir) / self._model_name, self._model_name
                    )
                    if versioned is not None:
                        log.info("spacy_strategy3_found", model_dir=str(versioned))
                        nlp = spacy.load(str(versioned))
                        break
            except Exception as e:
                log.info("spacy_strategy3_failed", error=str(e))

        # Strategy 4: degraded fallback — blank model with tokenizer only
        degraded = False
        if nlp is None:
            log.warning(
                "spacy_model_not_found_fallback_blank",
                model=self._model_name,
                hint="Using spacy.blank() - tokenization only, no POS/lemma/parse. "
                     "The full model was not bundled correctly in PyInstaller.",
            )
            nlp = spacy.blank(self._language)
            # Add a sentencizer (with the language's own terminators, e.g.
            # danda for Hindi / ۔ for Urdu) so we at least get sentences.
            _add_lang_sentencizer(nlp, self._language)
            degraded = True

        self._nlp = nlp

        # Sentencizer is built into most models, but add it defensively for
        # blank/minimal models. Also check for "parser" since the parser
        # provides sentence boundaries too.
        has_sent_pipe = any(
            p in self._nlp.pipe_names
            for p in ("senter", "sentencizer", "parser")
        )
        if not has_sent_pipe:
            _add_lang_sentencizer(self._nlp, self._language)
        spacy_version = spacy.__version__
        model_meta = self._nlp.meta
        self._info = PipelineInfo(
            backend="spacy",
            model_name=self._model_name,
            model_version=model_meta.get("version", ""),
            spacy_version=spacy_version,
            language=self._language,
            degraded=degraded,
        )
        log.info("spacy_loaded", model=self._model_name, version=self._info.model_version, spacy=spacy_version)

    def info(self) -> PipelineInfo:
        self._load()
        assert self._info is not None
        return self._info

    def _chunks(self, text: str) -> list[str]:
        """Split text into paragraph-bounded chunks below spaCy's E088 limit.

        Paragraph boundaries are the safest cut points: sentence boundaries
        never straddle a paragraph, so no sentence is corrupted at a chunk
        edge. A pathological single paragraph larger than the chunk size is
        split after a sentence end (". ") when one exists, otherwise hard.
        """
        if len(text) <= MAX_CHUNK_CHARS:
            return [text]
        paragraphs = text.split("\n\n") if "\n\n" in text else text.split("\n")
        chunks: list[str] = []
        buf = ""
        for para in paragraphs:
            candidate = f"{buf}\n\n{para}" if buf else para
            if len(candidate) <= MAX_CHUNK_CHARS:
                buf = candidate
                continue
            if buf:
                chunks.append(buf)
                buf = ""
            while len(para) > MAX_CHUNK_CHARS:
                cut = para.rfind(". ", 0, MAX_CHUNK_CHARS)
                cut = cut + 2 if cut > 0 else MAX_CHUNK_CHARS
                chunks.append(para[:cut])
                para = para[cut:]
            buf = para
        if buf:
            chunks.append(buf)
        return chunks

    def parse(self, text: str) -> Iterator[ParsedSentence]:
        self._load()
        assert self._nlp is not None
        # Disable pipes we don't need to keep throughput high.
        # NER, entity_linker, entity_ruler, spancat, textcat are not used by
        # CorpusMind's token storage model — disabling them gives ~25-40% speedup.
        # We keep: tokenizer, tagger, morphologizer, lemmatizer, parser, attribute_ruler
        # (attribute_ruler is needed by the rule-based lemmatizer for POS assignment).
        disable = [
            name for name in self._nlp.pipe_names
            if name in {"ner", "entity_linker", "entity_ruler", "spancat", "textcat"}
        ]
        chunks = self._chunks(text)
        if len(chunks) > 1:
            log.info(
                "spacy_document_chunked",
                chars=len(text),
                chunks=len(chunks),
                max_chunk_chars=MAX_CHUNK_CHARS,
            )
        try:
            # Hardening (post-2.0.3-tag): spaCy's default pipe() batching
            # processes several chunks in parallel, so peak RSS scales with
            # the SUM of the queued chunks and large documents OOM-killed the
            # engine sidecar. batch_size=1 bounds the spaCy-processing share
            # of peak RSS at the single-chunk level for any document size —
            # measured identical sentence output (6,556 sentences) with peak
            # RSS 3,810 MB -> 1,254 MB on a four-chunk document in the
            # 1-CPU/4 GB sandbox. NOT the whole ingest peak: the returned
            # sentence/token structures and DB write buffers still scale
            # linearly with document size (scripts/memory_scaling_check.py's
            # 1.6x bound exists precisely for that linear share).
            for doc in self._nlp.pipe(chunks, disable=disable, batch_size=1):
                for sent in doc.sents:
                    tokens: list[ParsedToken] = []
                    for _i, tok in enumerate(sent, start=1):
                        head_idx = tok.head.i - sent.start + 1 if tok.head is not tok else 0
                        # Preserve surface form when lemmatizer produces nothing
                        # (e.g., punctuation, unknown words). Don't silently lowercase.
                        lemma = tok.lemma_ if tok.lemma_ else tok.text
                        tokens.append(ParsedToken(
                            text=tok.text,
                            lemma=lemma,
                            pos=tok.pos_ or "X",
                            pos_fine=tok.tag_ or "",
                            morph=str(tok.morph) if tok.morph else "",
                            dep_head=head_idx,
                            dep_rel=tok.dep_ or "dep",
                            is_punct=tok.is_punct,
                            is_stop=tok.is_stop,
                        ))
                    yield ParsedSentence(tokens=tokens)
        except ValueError as e:
            # Backstop: only reachable if max_length was lowered below the
            # chunk size. Re-raise with an actionable message, not "E088".
            if "E088" in str(e) or "exceeds maximum" in str(e):
                raise ValueError(
                    f"A document chunk still exceeds spaCy's max_length "
                    f"({self._nlp.max_length:,} chars). Split the file into "
                    f"smaller documents and upload again."
                ) from e
            raise

    def parse_document(self, text: str) -> ParsedDocument:
        return ParsedDocument(sentences=list(self.parse(text)))


# --------------------------------------------------------------------------- #
# Stanza implementation (optional — for Urdu/Hindi/Farsi and other languages
# without an official spaCy model)
# --------------------------------------------------------------------------- #


# Map of languages where Stanza is the preferred backend because spaCy has no
# official model. Users can still force spacy via get_pipeline(backend="spacy",
# language="ur") — it will degrade to spacy.blank("ur") (tokenizer-only).
STANZA_PREFERRED_LANGUAGES: frozenset[str] = frozenset({"ur", "hi", "fa"})

# v1.2.11: language-specific sentence terminators for the spaCy blank
# fallback pipelines. spaCy's default sentencizer knows .!? but NOT the
# Hindi danda । / double danda ॥ or the Urdu full stop ۔ — without this,
# a whole Urdu/Hindi document collapses into one "sentence" and every
# sentence-level statistic (MATTR windows, sentiment timeline, dispersion
# by sentence) silently degrades. Latin and Arabic interrogatives are
# included so mixed-script input still splits. (Stanza, when installed,
# provides the boundaries instead — its tokenizers know these marks.)
BLANK_SENTENCIZER_PUNCT: dict[str, list[str]] = {
    "hi": ["।", "॥", ".", "!", "?", "？"],
    "ur": ["۔", ".", "!", "?", "؟", "？"],
    "fa": [".", "!", "?", "؟", "？", "؛"],
}


def _add_lang_sentencizer(nlp, language: str) -> None:
    """Add a sentencizer to a blank pipeline with per-language terminators."""
    punct = BLANK_SENTENCIZER_PUNCT.get(language)
    if punct:
        nlp.add_pipe("sentencizer", config={"punct_chars": punct})
    else:
        nlp.add_pipe("sentencizer")

# Default Stanza package size per language. "default" ≈ 30–50 MB, gives full
# tokenize/mwt/pos/lemma/deps/ner. Users who want the larger "combined" or
# "dist" models can set CORPUSMIND_STANZA_PACKAGE=<name> in the environment.
_STANZA_DEFAULT_PACKAGE = os.environ.get("CORPUSMIND_STANZA_PACKAGE", "default")


class StanzaPipeline:
    """Wraps a Stanza ``Pipeline`` object.

    Stanza (Stanford NLP) provides official models for 60+ languages including
    Urdu, Hindi, and Farsi — none of which have an official spaCy model. This
    backend gives those languages full POS, lemma, dependency parse, and NER
    that ``spacy.blank()`` cannot provide.

    Stanza is an **optional** dependency: ``import stanza`` is deferred to the
    first ``_load()`` call so the engine starts fast even when stanza isn't
    installed. If the user creates an ur/hi/fa corpus without stanza installed,
    ``get_pipeline()`` falls back to ``SpaCyPipeline`` (which itself degrades to
    ``spacy.blank()``) and logs a hint to install stanza.

    Model download: the first time a StanzaPipeline is created for a language,
    Stanza auto-downloads the model package (~30–50 MB) to
    ``~/stanza_resources/``. Subsequent loads are instant. Users can pre-
    download with ``python -c "import stanza; stanza.download('ur')"``.
    """

    def __init__(self, language: str, package: str | None = None) -> None:
        self._language = language
        self._package = package or _STANZA_DEFAULT_PACKAGE
        self._nlp = None
        self._info: PipelineInfo | None = None

    def _load(self) -> None:
        if self._nlp is not None:
            return
        try:
            import stanza
        except ImportError as exc:
            raise ValueError(
                f"Stanza backend requested for language '{self._language}' but "
                f"the stanza package is not installed. Install with: "
                f"pip install stanza  (note: stanza requires torch ~800 MB). "
                f"Alternatively, the engine will fall back to spacy.blank("
                f"'{self._language}') which gives tokenization only — no "
                f"POS/lemma/dependency parse."
            ) from exc

        log.info("stanza_loading", language=self._language, package=self._package)
        # Stanza auto-downloads the model on first use. We pass processors
        # explicitly to avoid loading NER when we don't need it (NER models
        # are large and the token storage model doesn't use entity info).
        # v1.2.11: MWT is NOT available for every language (e.g. Urdu and
        # Persian treebanks ship without one) — a hardcoded processor list
        # crashed with UnsupportedProcessorError before a single document
        # was parsed. Try the full list, then degrade gracefully.
        processor_sets = (
            "tokenize,mwt,pos,lemma,depparse",
            "tokenize,pos,lemma,depparse",
        )
        last_exc: Exception | None = None
        for processors in processor_sets:
            try:
                self._nlp = stanza.Pipeline(
                    lang=self._language,
                    package=self._package,
                    processors=processors,
                    verbose=False,
                )
                break
            except Exception as exc:  # stanza raises several exception types
                last_exc = exc
                self._nlp = None
        if self._nlp is None:
            raise ValueError(
                f"Stanza pipeline could not be created for language "
                f"'{self._language}': {last_exc}"
            ) from last_exc
        stanza_version = stanza.__version__
        # Stanza doesn't expose model version in a stable attribute; use the
        # package name + language as the model identifier.
        model_name = f"{self._language}_{self._package}"
        self._info = PipelineInfo(
            backend="stanza",
            model_name=model_name,
            model_version=stanza_version,
            spacy_version="",
            language=self._language,
        )
        log.info(
            "stanza_loaded",
            language=self._language,
            package=self._package,
            version=stanza_version,
        )

    def info(self) -> PipelineInfo:
        self._load()
        assert self._info is not None
        return self._info

    def parse(self, text: str) -> Iterator[ParsedSentence]:
        self._load()
        assert self._nlp is not None
        doc = self._nlp(text)
        for sent in doc.sentences:
            tokens: list[ParsedToken] = []
            # Stanza tokens are 1-indexed; dep_head points to the head's id
            # (0 = root). We need to convert to the 1-indexed token position
            # within the sentence to match the ParsedToken contract.
            for tok in sent.tokens:
                # Stanza groups multi-word tokens; for each sub-word we get
                # a separate Word object. We emit one ParsedToken per Word
                # to keep the storage model simple.
                for word in tok.words:
                    head_id = word.head or 0  # 0 = root
                    # Stanza's upos/xpos/feats map directly to UD fields.
                    pos = word.upos or "X"
                    pos_fine = word.xpos or ""
                    morph = word.feats or ""
                    dep_rel = word.deprel or "dep"
                    lemma = word.lemma or word.text
                    is_punct = pos == "PUNCT"
                    # Stanza doesn't expose is_stop directly; we leave it
                    # False and let the stopword check happen at the
                    # storage/cleaning layer (which uses nlp.stopwords).
                    is_stop = False
                    tokens.append(ParsedToken(
                        text=word.text,
                        lemma=lemma,
                        pos=pos,
                        pos_fine=pos_fine,
                        morph=morph,
                        dep_head=head_id,
                        dep_rel=dep_rel,
                        is_punct=is_punct,
                        is_stop=is_stop,
                    ))
            yield ParsedSentence(tokens=tokens)

    def parse_document(self, text: str) -> ParsedDocument:
        return ParsedDocument(sentences=list(self.parse(text)))


# --------------------------------------------------------------------------- #
# Registry: maps (backend, language) → a constructed pipeline
# --------------------------------------------------------------------------- #


@functools.lru_cache(maxsize=8)
def get_pipeline(backend: str = "spacy", language: str = "en", model_name: str | None = None) -> Pipeline:
    """Return a cached pipeline instance.

    Backend selection logic (v1.2.11):

    1. **Arabic** (``language == 'ar'``) → delegates to the CAMeL Tools
       pipeline (nlp/arabic/pipeline.py) which provides proper Arabic
       morphology, POS, lemma, and root extraction.

    2. **Urdu / Hindi / Farsi** (``language in {'ur','hi','fa'}``) → tries
       the **Stanza** backend first, which has official models with full
       POS/lemma/dependency parse for all three. If stanza isn't installed
       (it requires torch ~800 MB), falls back to ``SpaCyPipeline`` which
       itself degrades to ``spacy.blank(lang)`` — tokenizer + sentencizer
       only. The stopword lists (en/ar/ur/hi/fa) keep stopword-dependent
       analyses working even in blank mode.

    3. **English / Chinese / French / German / Spanish / others** → uses
       spaCy with the correct model naming convention: English and Chinese
       use ``_core_web_sm``; everything else uses ``_core_news_sm``. If the
       model isn't installed, ``SpaCyPipeline._load()`` falls back to
       ``spacy.blank(lang)``.

    To **force** the spaCy backend regardless of stanza availability,
    construct ``SpaCyPipeline`` directly (the dispatcher prefers stanza for
    ur/hi/fa whenever it is importable — that preference is the product
    behavior; the blank fallback it avoids is exercised by
    tests/test_language_fixtures.py::TestSentenceSplitting).

    Raises ValueError with an actionable message if the language has
    no available spaCy model.
    """
    # Arabic: delegate to the CAMeL Tools pipeline
    if language == "ar" and backend == "spacy":
        try:
            from nlp.arabic.pipeline import ArabicPipeline
            return ArabicPipeline()
        except ImportError as exc:
            raise ValueError(
                "Arabic NLP requires CAMeL Tools. Install with: "
                "pip install camel-tools && camel_data -i morphology-db-msa-r13"
            ) from exc

    # Urdu/Hindi/Farsi: prefer Stanza (has official models), fall back to spaCy
    # blank (tokenizer-only) if stanza isn't installed.
    if language in STANZA_PREFERRED_LANGUAGES and backend in ("spacy", "stanza"):
        try:
            import stanza  # noqa: F401
        except ImportError:
            # Stanza not installed — log and fall through to spaCy blank.
            log.warning(
                "stanza_unavailable_falling_back_to_spacy_blank",
                language=language,
                hint="pip install stanza  (requires torch ~800 MB) "
                     "for full POS/lemma/dependency parse",
            )
        else:
            return StanzaPipeline(language=language)

    if backend == "stanza":
        # User explicitly asked for stanza for a language not in the preferred
        # set (e.g. stanza for English). Don't fall back — raise so the caller
        # knows stanza was requested but unavailable.
        return StanzaPipeline(language=language)

    if backend == "spacy":
        if model_name is None:
            # English and Chinese use _core_web_sm; everything else uses _core_news_sm.
            # Urdu (ur), Hindi (hi), and Farsi (fa) have no official spaCy model —
            # the {lang}_core_news_sm name won't resolve and SpaCyPipeline._load()
            # will fall back to spacy.blank(lang) (tokenizer + sentencizer only).
            if language == "en":
                model_name = "en_core_web_sm"
            elif language == "zh":
                model_name = "zh_core_web_sm"
            else:
                model_name = f"{language}_core_news_sm"
        return SpaCyPipeline(model_name=model_name, language=language)
    raise ValueError(f"Unknown NLP backend: {backend}")
