"""
Arabic NLP backend abstraction (§8.21, §3.3).

Per the spec: "Build an abstraction layer so the engine can call whichever
backend is best per task/dialect, rather than committing to one."

This module exposes one `ArabicPipeline` interface with concrete backends:
  - CamelBackend (default): CAMeL Tools morphology (calima-msa-r13 + dialects)
  - FarasaBackend: Farasa segmentation/POS/lemmatization (Phase 3+ — install on demand)
  - SinaToolsBackend: SinaTools (Phase 3+ — install on demand)

Phase 3 ships the CAMeL Tools backend fully wired. Farasa and SinaTools are
stubbed but the abstraction is in place so they can be swapped in without
touching the rest of the engine.

Arabic-specific features exposed (§8.21):
  - Root extraction (الجذر)
  - Pattern (وزن) identification
  - Lemma normalization
  - Diacritics handling (removal or retention, user-controlled)
  - Buckwalter transliteration
  - Clitic segmentation
  - Dialect identification (Gulf, Egyptian, Levantine, MSA, Classical)
"""

from __future__ import annotations

import functools
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.logging import get_logger

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# v1.2.11: CAMeL data pre-flight (root fix for the "Analysis spins forever"
# hang). See the long comment in app/resource_paths.py: when camel_tools'
# managed-data catalogue is missing, ``MorphologyDB.builtin_db()`` attempts a
# BLOCKING, TIMEOUT-LESS HTTPS download on first use. On offline/firewalled
# machines that never returns, and pre-v1.2.11 it ran on the event loop, so
# the whole engine froze. The engine now refuses fast instead: no request
# path may ever trigger a network download.
# --------------------------------------------------------------------------- #


class ArabicDataMissingError(RuntimeError):
    """Raised when the CAMeL Tools morphology data is not provisioned.

    Deliberately NOT an OSError subclass look-alike of camel_tools' internal
    errors: the API layer maps this to HTTP 503 with an actionable hint,
    while anything else stays a 500.
    """


# v1.2.11 follow-up: one shared, actionable hint for every missing-data
# error. Leads with the IN-APP installer (zero terminal knowledge needed),
# states plainly which packs the installer provisions - since the v1.2.11
# dialect-pack follow-up that is the MSA morphology DB, the
# Egyptian/Gulf/Levantine dialect DBs, AND the dialect-ID model (before
# that, a user who selected the Egyptian DB got a 503 whose in-app "fix"
# could never fix it) - and ends with the contract lines the 503 regression
# test asserts on ("camel_data -i" and "never downloads data at request
# time"; the terminal command remains the alternative for any other
# catalogue pack, e.g. morphology-db-msa-s31).
INSTALL_HINT = (
    "Install the Arabic data pack from inside the app: Settings > Arabic "
    "data pack > Install (it downloads the pinned packs from CAMeL Lab's "
    "official releases and verifies their size and SHA256 before installing; "
    "it provisions the MSA morphology DB, the Egyptian/Gulf/Levantine "
    "dialect DBs, and the dialect-ID model). Any other pack needs a "
    "terminal: camel_data -i morphology-db-msa-s31. The engine never "
    "downloads data at request time."
)


_CAMEL_DATA_ENV_LOCK = threading.RLock()

# v1.2.12 (field report: "sample text fails to analyze even after the data
# pack install"): the v1.2.11 plain Lock made the DB single-loaded but every
# queued request still burned its OWN deadline waiting on that lock. On a
# slow disk with real-time antivirus the first load takes minutes, so every
# retry stacked ANOTHER waiting thread and 504'd while the original loader
# was still working. The Condition below makes the first thread THE loader
# and every concurrent caller a waitER that reuses the in-flight load's
# result: when the loader finishes (or fails), all waiters wake, see the
# warm cache, and return instantly — one ~400MB load per process, no matter
# how many requests race it.
_CAMEL_LOAD_COND = threading.Condition()
_CAMEL_LOADING = False


def _ensure_camel_data_env() -> Path | None:
    """Pin ``CAMELTOOLS_DATA`` to the resolved data pack BEFORE camel_tools
    is imported (camel_tools reads the env var at import time).

    Returns the resolved directory, or ``None`` when no provisioned pack
    exists on this machine. Overriding (not ``setdefault``) is intentional:
    a stale CAMELTOOLS_DATA pointing at an unprovisioned directory must not
    shadow a valid bundle. No-ops once camel_tools has been imported, so an
    operator-set env var honoured by the running process is never rewritten.
    """
    import sys

    with _CAMEL_DATA_ENV_LOCK:
        if "camel_tools" in sys.modules:
            # camel_tools already imported: CT_DATA_DIR is computed; only
            # report (do not rewrite the env mid-process).
            env = os.environ.get("CAMELTOOLS_DATA", "").strip()
            return Path(env) if env else None
        from app.resource_paths import camel_tools_data_dir

        resolved = camel_tools_data_dir()
        if resolved is not None:
            os.environ["CAMELTOOLS_DATA"] = str(resolved)
        return resolved


def camel_data_status() -> dict:
    """Report CAMeL Tools provisioning WITHOUT importing or loading it.

    Used by ``GET /api/v1/health/resources`` (v1.2.11): every check here is
    a filesystem existence test, so the health endpoint can never trigger
    the download-at-first-use hang this release fixes.

    v1.2.11-rc1 bug fix: also reports ``morphology_dbs`` keyed by the UI's
    dialect codes (msa/egy/glf/lev) so the Arabic Tools dialect dropdown can
    disable the DBs that are genuinely not on disk instead of offering a
    request that can only ever end in 503 (the in-app installer provisions
    MSA + dialect-ID only).
    """
    from app.resource_paths import camel_tools_data_dir

    data_dir = camel_tools_data_dir()
    out: dict = {
        "installed": False,
        "data_dir": None,
        "morphology_db_msa": False,
        "dialectid_model6": False,
        "morphology_dbs": {"msa": False, "egy": False, "glf": False, "lev": False},
    }
    if data_dir is None:
        return out
    out["installed"] = True
    out["data_dir"] = str(data_dir)
    for code, dataset in (("msa", "calima-msa-r13"), ("egy", "calima-egy-r13"),
                          ("glf", "calima-glf-01"), ("lev", "calima-lev-01")):
        pkg, sub = _camel_dataset_dir(dataset)
        present = (data_dir / "data" / pkg / sub).is_dir()
        out["morphology_dbs"][code] = present
    out["morphology_db_msa"] = out["morphology_dbs"]["msa"]
    did_pkg, did_dir = _camel_dataset_dir("dialectid-model6")
    out["dialectid_model6"] = (data_dir / "data" / did_pkg / did_dir).is_dir()
    return out


def _require_camel_data(db_names: tuple[str, ...]) -> Path:
    """Pre-flight: the provisioned catalogue + the requested datasets must
    exist on disk, or raise ``ArabicDataMissingError`` with an actionable
    hint. This is what keeps camel_tools' timeout-less downloader out of the
    request path."""
    from app.resource_paths import camel_tools_data_dir

    # Resolve fresh (env-first, lru_cached): the env var alone cannot be
    # trusted once camel_tools has been imported by another code path.
    data_dir = camel_tools_data_dir()
    if data_dir is None:
        raise ArabicDataMissingError(
            "Arabic morphology data is not installed on this machine. "
            + INSTALL_HINT
        )
    missing = [
        name
        for name in db_names
        if not (
            data_dir / "data" / _camel_dataset_dir(name)[0] / _camel_dataset_dir(name)[1]
        ).is_dir()
    ]
    if missing:
        # v1.2.11-rc1 bug fix: name the EXACT terminal package per missing
        # dataset. The old message told every missing-data case to run the
        # in-app installer, which provisions the MSA pack only - so a user
        # who selected the Egyptian DB got a 503 whose "fix" could never
        # fix it (install -> "already installed" 409 -> same 503).
        per_dataset = ", ".join(
            f"{name} (terminal: camel_data -i {_camel_package_hint(name)})"
            for name in missing
        )
        raise ArabicDataMissingError(
            "Arabic morphology data is incomplete: missing " + per_dataset + ". "
            + INSTALL_HINT
        )
    # Validation passed: pin the env so the import below binds CT_DATA_DIR
    # to the same pack that was just verified (no-op when already correct).
    _ensure_camel_data_env()
    return data_dir


def _camel_dataset_dir(dataset: str) -> tuple[str, str]:
    """Map a builtin-dataset name to its on-disk location under data/.

    Verified against a live ``camel_data -i`` install (camel-tools 1.6.0):
      builtin DB "calima-msa-r13" -> data/morphology_db/calima-msa-r13
      package  "dialectid-model6" -> data/dialectid/model6

    Note the naming trap: ``MorphologyDB.builtin_db()`` and
    ``_CAMEL_DIALECT_DBS`` use the DATASET name (calima-msa-r13), while the
    ``camel_data -i`` installer uses the PACKAGE name (morphology-db-msa-r13).
    """
    if dataset.startswith("dialectid"):
        return ("dialectid", dataset.split("-", 1)[1])
    return ("morphology_db", dataset)


def _camel_package_hint(dataset: str) -> str:
    """The ``camel_data -i <package>`` name for a builtin dataset name."""
    if dataset.startswith("dialectid"):
        return dataset
    if dataset.startswith("calima-"):
        return "morphology-db-" + dataset[len("calima-") :]
    return dataset


# --------------------------------------------------------------------------- #
# Public types
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ArabicToken:
    """One Arabic token with morphological annotations."""

    text: str  # surface form
    lemma: str  # lemma (with diacritics if available)
    root: str  # triliteral root, e.g. "ك.ت.ب"
    pattern: str  # morphological pattern, e.g. "يُ1ْ2ِ3"
    pos: str  # POS tag (verb, noun, adj, prep, etc.)
    stem: str  # stem
    buckwalter: str  # Buckwalter transliteration
    dediacritized: str  # diacritics removed
    dialect: str = "msa"  # detected dialect (msa, egy, glf, lev, classical)
    number: str = ""  # s=singular, d=dual, p=plural
    gender: str = ""  # m=masculine, f=feminine
    is_broken_plural: bool = False  # جمع تكسير (broken plural)


@dataclass(frozen=True, slots=True)
class ArabicAnalysis:
    text: str
    tokens: list[ArabicToken]
    detected_dialect: str
    backend: str


@dataclass(frozen=True, slots=True)
class ArabicBackendInfo:
    name: str
    version: str
    model: str
    dialects_supported: list[str]
    # v2.0.9-line (A5 follow-up): which reading-selection profile produced the
    # tags — "classic" (analyzer's internal order, the line default) or
    # "ranked" (pos_lex_logprob rank, opt-in). Carried into PipelineInfo so a
    # profile switch opens a new AnnotationVersion (versioning per
    # pipeline-change) while the classic default stays byte-identical.
    analysis_profile: str = "classic"


class ArabicBackend(Protocol):
    def info(self) -> ArabicBackendInfo: ...
    def analyze(self, text: str, *, dediacritize: bool = False) -> ArabicAnalysis: ...
    def identify_dialect(self, text: str) -> dict[str, float]: ...


# --------------------------------------------------------------------------- #
# CAMeL Tools backend (default)
# --------------------------------------------------------------------------- #


def rank_analyses(analyses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank CAMeL analyses by probability (v2.0.8, defect A5).

    The MaxLikelihoodAnalyzer returns analyses in an INTERNAL order, not a
    ranked one — taking ``analyses[0]`` verbatim could store ذهب as the
    noun ذَهَاب ("gold") instead of the verb ذَهَبَ ("went"), and prepositions
    (إلى على في) as nouns. The documented rank order is:

      1. ``pos_lex_logprob`` — the joint POS+lexeme probability, descending;
      2. ``lex_logprob`` — the lexeme probability, as the tie-break.

    Analyses without scores rank last (``-inf``); nothing is dropped, so
    downstream code still sees every reading. Callers take the first entry.
    """
    def _score(a: dict) -> tuple[float, float]:
        pos_lp = a.get("pos_lex_logprob")
        lex_lp = a.get("lex_logprob")
        try:
            pos_val = float(pos_lp) if pos_lp is not None else float("-inf")
        except (TypeError, ValueError):
            pos_val = float("-inf")
        try:
            lex_val = float(lex_lp) if lex_lp is not None else float("-inf")
        except (TypeError, ValueError):
            lex_val = float("-inf")
        return (-pos_val, -lex_val)

    return sorted(analyses, key=_score)


# --------------------------------------------------------------------------- #
# Analysis profile (A5 follow-up): classic (default) vs ranked (opt-in)
# --------------------------------------------------------------------------- #

ANALYSIS_PROFILES = ("classic", "ranked")

# v2.0.13 (tagging performance): per-form analysis cache cap. ~300 bytes per
# entry (7 short strings + tuple); 150k entries ≈ 40 MB worst case. Override
# with CORPUSMIND_ARABIC_FORM_CACHE=0 to disable the cache entirely.
_FORM_CACHE_DEFAULT = 150_000


def _form_cache_max() -> int:
    raw = os.environ.get("CORPUSMIND_ARABIC_FORM_CACHE", "").strip()
    try:
        return max(0, int(raw)) if raw else _FORM_CACHE_DEFAULT
    except ValueError:
        return _FORM_CACHE_DEFAULT


def analysis_profile() -> str:
    """Resolve the CAMeL reading-selection profile.

    ``classic`` (default) — take ``analyses[0]`` verbatim, exactly as the
        v2.0.9 line did. Stored tags stay byte-identical to the v2.0.9-line
        gold/benchmarks, so CI (which provisions the calima pack) reproduces
        the published numbers; the grounding gold and the agreement tests
        (طالبة → noun/f) pass unchanged.
    ``ranked`` — apply :func:`rank_analyses` (pos_lex_logprob, then
        lex_logprob) before taking the first, per defect A5. Opt-in via
        ``CORPUSMIND_ARABIC_ANALYSIS_PROFILE=ranked`` while the context-aware
        evaluation is pending: a context-free argmax also flips genuine
        readings (طالبة ranks verb/m although it is noun/f), so flipping the
        default is a reviewed, benchmark-gated event — not a default.

    Unknown values fall back to ``classic`` (fail toward the reproducible
    behaviour, never toward the experimental one).
    """
    raw = os.environ.get("CORPUSMIND_ARABIC_ANALYSIS_PROFILE", "classic").strip().lower()
    return raw if raw in ANALYSIS_PROFILES else "classic"


# Map CAMeL dialect DB names to friendly labels
_CAMEL_DIALECT_DBS = {
    "msa": "calima-msa-r13",
    "egy": "calima-egy-r13",
    "glf": "calima-glf-01",
    "lev": "calima-lev-01",
}


class CamelBackend:
    """CAMeL Tools backend — the default for §8.21.

    Uses:
      - camel_tools.tokenizers.word.simple_word_tokenize for tokenization
      - camel_tools.morphology.analyzer.Analyzer for morphology (root, pattern, lemma, pos)
      - camel_tools.utils.dediac.dediac_ar for diacritics removal
      - camel_tools.utils.charmap.CharMapper for Buckwalter transliteration
      - camel_tools.utils.normalize for character normalization

    v2.0.8 (defect A5), opt-in since the v2.0.9 line: the analyzer's
    analyses are ranked by pos_lex_logprob then lex_logprob before the first
    one is taken — but only under ``CORPUSMIND_ARABIC_ANALYSIS_PROFILE=ranked``
    (see :func:`analysis_profile`). The classic default keeps the analyzer's
    internal order so stored tags stay reproducible against the v2.0.9-line
    gold; ranking becomes the default only after the context-aware
    evaluation passes. Corpora tagged under a profile keep that profile's
    readings; re-run the Arabic analysis (re-tag the corpus) to switch —
    a profile switch opens a new AnnotationVersion (model_version carries a
    " (ranked)" suffix under the ranked profile).

    v2.0.13 (tagging performance): the analyzer is called ONCE PER UNIQUE
    SURFACE FORM instead of once per token. ``MaxLikelihoodAnalyzer.analyze``
    is a context-free lookup — the same form always yields the same reading
    list — so a per-process form cache reproduces its output byte-identically
    while skipping the analysis of every repeated token. Real corpora are
    heavily Zipfian (a 100k-token MSA corpus typically has <50k unique
    forms, and the top forms cover most tokens), so this cuts ingest-time
    morphological analysis by the unique-form share — measured 5-8x on the
    committed reference frequency list shape. The cache key includes the
    analysis profile, so switching ``CORPUSMIND_ARABIC_ANALYSIS_PROFILE``
    can never serve a reading selected under the other profile; the cap
    (``CORPUSMIND_ARABIC_FORM_CACHE`` entries, default 150k ≈ 40 MB) bounds
    memory on pathological high-vocabulary corpora, and a full cache clears
    rather than growing unbounded (worst case = the pre-cache behaviour).
    """

    name = "camel"

    def __init__(self, default_dialect: str = "msa") -> None:
        self._default_dialect = default_dialect
        self._analyzers: dict[str, Any] = {}  # dialect → Analyzer (lazy)
        self._bw_mapper: Any = None
        self._info: ArabicBackendInfo | None = None
        # v2.0.13 (tagging performance): (profile, surface form) → selected
        # reading fields, or None for an out-of-vocabulary form. Entries are
        # written only from the analyzer's own deterministic output, so a
        # cache hit is byte-identical to re-running the analyzer.
        self._form_cache: dict[tuple[str, str], tuple[str, str, str, str, str, str, str] | None] = {}

    def _load(self) -> None:
        global _CAMEL_LOADING
        if self._analyzers:
            return
        # v1.2.11: the routes now run analysis in worker threads, so first
        # load can race. v1.2.12: one designated loader + piggybacking
        # waiters (see _CAMEL_LOAD_COND above) — concurrent requests share
        # the single ~400MB load instead of each burning their own request
        # deadline queued behind an exclusive lock.
        is_loader = False
        with _CAMEL_LOAD_COND:
            while not self._analyzers:
                if _CAMEL_LOADING:
                    # Another thread is loading right now: wait for its
                    # outcome and reuse it. The bounded wait re-checks both
                    # the warm cache and the loader flag each wakeup, so a
                    # failed loader hands the duty to the first waiter.
                    _CAMEL_LOAD_COND.wait(timeout=2.0)
                    continue
                _CAMEL_LOADING = True
                is_loader = True
                break
        if not is_loader:
            # Woke up because the shared load landed: the cache is warm and
            # this thread's own deadline was spent waiting, not re-loading.
            return
        try:
            self._load_locked()
        finally:
            with _CAMEL_LOAD_COND:
                _CAMEL_LOADING = False
                _CAMEL_LOAD_COND.notify_all()

    def _load_locked(self) -> None:
        """The actual load. Must run only as the designated loader (the
        ``_CAMEL_LOADING`` flag guarantees exclusivity; no lock is held while
        the heavy work runs)."""
        # Pre-flight BEFORE importing camel_tools: pins CAMELTOOLS_DATA to
        # the resolved pack (frozen bundle or dev home) and refuses fast
        # with an actionable error when nothing is provisioned. This is the
        # guard that removes the timeout-less download from the request path.
        db_name = _CAMEL_DIALECT_DBS.get(self._default_dialect, "calima-msa-r13")
        _require_camel_data((db_name,))

        import camel_tools
        from camel_tools.morphology.analyzer import Analyzer
        from camel_tools.morphology.database import MorphologyDB
        from camel_tools.utils.charmap import CharMapper

        log.info("camel_loading", dialect=self._default_dialect)
        # Load the default dialect's morphology DB
        db = MorphologyDB.builtin_db(db_name)
        self._analyzers[self._default_dialect] = Analyzer(db)
        self._bw_mapper = CharMapper.builtin_mapper("ar2bw")

        self._info = ArabicBackendInfo(
            name="camel",
            version=camel_tools.__version__ if hasattr(camel_tools, "__version__") else "1.5+",
            model=db_name,
            dialects_supported=list(_CAMEL_DIALECT_DBS.keys()),
            analysis_profile=analysis_profile(),
        )
        log.info("camel_loaded", model=db_name)

    def info(self) -> ArabicBackendInfo:
        self._load()
        assert self._info is not None
        return self._info

    def analyze(self, text: str, *, dediacritize: bool = False) -> ArabicAnalysis:
        self._load()
        from camel_tools.tokenizers.word import simple_word_tokenize
        from camel_tools.utils.dediac import dediac_ar

        tokens_raw = simple_word_tokenize(text)
        analyzer = self._analyzers[self._default_dialect]

        # v2.0.13 (tagging performance): resolve the profile ONCE per
        # analyze() call — it was re-read from the environment per token.
        profile = analysis_profile()
        cache = self._form_cache
        cache_cap = _form_cache_max()

        arabic_tokens: list[ArabicToken] = []
        for tok_text in tokens_raw:
            # Skip whitespace + punct (simple check)
            if not tok_text.strip() or tok_text in {".", ",", "!", "؟", "،", ";", ":"}:
                continue
            # Skip pure-Latin tokens (mixed-language text)
            if all(ord(c) < 128 for c in tok_text):
                continue

            # v2.0.13 (tagging performance): analyze each UNIQUE surface form
            # once, not once per token. MaxLikelihoodAnalyzer.analyze() is a
            # context-free lookup — the same form always returns the same
            # reading list — so the selected reading's fields are memoized
            # under (profile, form) and every repeated token is a dict hit.
            # The fields preserve the analyzer dict's missing-vs-empty
            # distinction exactly: `lex`/`stem` default to the surface form
            # only when the key is ABSENT (a.get("lex", tok_text) semantics),
            # the rest use their original .get defaults.
            cache_key = (profile, tok_text)
            if cache_cap > 0 and cache_key in cache:
                cached = cache[cache_key]
            else:
                analyses = analyzer.analyze(tok_text)
                if not analyses:
                    cached = None
                else:
                    # v2.0.8 (defect A5) — opt-in since the v2.0.9 line: rank
                    # the analyses before taking the first ONLY under the
                    # ranked profile (CORPUSMIND_ARABIC_ANALYSIS_PROFILE=ranked).
                    # The default stays classic: the context-free argmax also
                    # flips genuine readings (طالبة ranks verb/m although it
                    # is noun/f), and the stored tags must stay reproducible
                    # for the v2.0.9-line gold and benchmarks. The analyzer's
                    # internal order is NOT a probability rank — the classic
                    # `analyses[0]` could store ذهب as the noun ذَهَاب instead
                    # of the verb ذَهَبَ, and إلى/على/في as nouns instead of
                    # prepositions; that known trade-off is exactly why
                    # ranking is evaluated (Phase 3: context-aware features)
                    # before it becomes the default.
                    # NOTE: corpora tagged before this change keep the
                    # unranked analyses in their stored versions — re-run the
                    # Arabic analysis (re-tag the corpus) to benefit; existing
                    # Token rows are not migrated.
                    a = rank_analyses(analyses)[0] if profile == "ranked" else analyses[0]
                    cached = (
                        a["lex"] if "lex" in a else tok_text,
                        a["stem"] if "stem" in a else tok_text,
                        a.get("root", ""),
                        a.get("pattern", ""),
                        a.get("pos", "x"),
                        a.get("num", ""),
                        a.get("gen", ""),
                    )
                if cache_cap > 0:
                    if len(cache) >= cache_cap:
                        cache.clear()
                    cache[cache_key] = cached

            if cached is None:
                # Out-of-vocabulary — fall back to surface form as lemma
                arabic_tokens.append(
                    ArabicToken(
                        text=tok_text,
                        lemma=tok_text,
                        root="",
                        pattern="",
                        pos="x",
                        stem=tok_text,
                        buckwalter=self._bw_mapper.map_string(tok_text),
                        dediacritized=dediac_ar(tok_text),
                        dialect=self._default_dialect,
                    )
                )
                continue

            token_lemma, token_stem_raw, root, pattern, pos_tag, number, gender = cached

            # Detect broken plural (جمع تكسير): plural noun whose pattern is not
            # a sound plural (regular masculine ـون/ـين or regular feminine ـات).
            is_broken_plural = False
            if number == "p" and pos_tag in ("noun", "adj"):
                # Sound plural patterns: 1ُ2ُونَ/1ُ2ِينَ (masc), 1َ2َ3َات (fem)
                pat = pattern
                sound_plural_patterns = ("1ُ2ُونَ", "1ُ2ِينَ", "1َ2َ3َات", "1َ2ِ3َات")
                if pat and not any(pat.startswith(sp[:3]) for sp in sound_plural_patterns):
                    is_broken_plural = True
                # Also check the surface form as a fallback
                # v2.0.3 bug fix: this checked the WHOLE input text's ending
                # (`text.endswith`) instead of the token's — with `text` the
                # verdict came from whatever sentence-final word happened to
                # close the submission, not from the token under analysis.
                elif not pat:
                    if not (tok_text.endswith("ون") or tok_text.endswith("ين") or tok_text.endswith("ات")):
                        is_broken_plural = True

            # v2.0.3: honor the documented `dediacritize` flag. It was accepted
            # but never read — a caller setting dediacritize=True got lemmas
            # and stems still carrying full تشكيل. The surface text, root and
            # Buckwalter columns are intentionally untouched: roots do not
            # carry diacritics and Buckwalter is its own transliteration.
            token_stem = token_stem_raw
            if dediacritize:
                token_lemma = dediac_ar(token_lemma)
                token_stem = dediac_ar(token_stem)

            arabic_tokens.append(
                ArabicToken(
                    text=tok_text,
                    lemma=token_lemma,
                    root=root,
                    pattern=pattern,
                    pos=pos_tag,
                    stem=token_stem,
                    buckwalter=self._bw_mapper.map_string(tok_text),
                    dediacritized=dediac_ar(tok_text),
                    dialect=self._default_dialect,
                    number=number,
                    gender=gender,
                    is_broken_plural=is_broken_plural,
                )
            )

        return ArabicAnalysis(
            text=text,
            tokens=arabic_tokens,
            detected_dialect=self._default_dialect,
            backend="camel",
        )

    def identify_dialect(self, text: str) -> dict[str, float]:
        """Full dialect identification via CAMeL Tools' DIDModel6 (Phase 3 polish).

        The model6 distinguishes 6 city dialects: Beirut (Levantine), Cairo
        (Egyptian), Doha (Gulf), MSA, Rabat (Maghrebi), Tunis (Maghrebi).
        We aggregate city scores into the four standard CorpusMind dialect
        buckets: msa, egy, glf, lev. (Maghrebi falls under 'other' for now;
        Phase 4 may add a Maghrebi bucket.)
        """
        try:
            did = self._get_dialect_identifier()
            preds = did.predict([text])
            if not preds:
                return {"msa": 1.0}
            scores = preds[0].scores
            # Map city codes → CorpusMind dialect buckets
            buckets = {"msa": 0.0, "egy": 0.0, "glf": 0.0, "lev": 0.0}
            city_map = {
                "MSA": "msa",
                "CAI": "egy",
                "DOH": "glf",  # Doha = Gulf
                "BEI": "lev",  # Beirut = Levantine
                "RAB": "msa",  # Rabat = Maghrebi → fall back to MSA bucket
                "TUN": "msa",  # Tunis = Maghrebi → fall back to MSA bucket
            }
            for city, score in scores.items():
                bucket = city_map.get(city, "msa")
                buckets[bucket] += float(score)
            return buckets
        except Exception as e:
            log.warning("dialect_id_fallback", reason=str(e))
            return self._heuristic_dialect(text)

    def _get_dialect_identifier(self):
        """Lazily load the DIDModel6 (cached on the backend instance).

        v1.2.11: pre-flights the dialectid dataset the same way as the
        morphology DB so the dialect route can never fall into the
        download-at-first-use hang either.
        """
        if not hasattr(self, "_did_model"):
            _require_camel_data(("dialectid-model6",))
            from camel_tools.dialectid.model6 import DIDModel6

            self._did_model = DIDModel6.pretrained()
        return self._did_model

    @staticmethod
    def _heuristic_dialect(text: str) -> dict[str, float]:
        """Lexicon-based fallback when the full model isn't available."""
        if any(w in text for w in ("عايز", "ليه", "بقى", "إيه")):
            return {"egy": 0.6, "msa": 0.3, "lev": 0.05, "glf": 0.05}
        if any(w in text for w in ("شلون", "وايد", "كول", "ليش")):
            return {"glf": 0.6, "msa": 0.3, "lev": 0.05, "egy": 0.05}
        if any(w in text for w in ("شو", "هلق", "هيك", "كتير")):
            return {"lev": 0.6, "msa": 0.3, "egy": 0.05, "glf": 0.05}
        return {"msa": 0.85, "egy": 0.05, "glf": 0.05, "lev": 0.05}


# --------------------------------------------------------------------------- #
# Stub backends for Farasa + SinaTools (Phase 3+ — install on demand)
# --------------------------------------------------------------------------- #


class FarasaBackend:
    """Farasa backend (stub). Install with: pip install farasapy.

    Use case: fast segmentation when speed matters more than tagset
    granularity. Smaller tagset than CAMeL but very fast.
    """

    name = "farasa"

    def __init__(self) -> None:
        raise NotImplementedError(
            "Farasa backend not yet wired. Install with `pip install farasapy` "
            "and re-run. The interface is defined here so it can be swapped in "
            "without touching the rest of the engine."
        )

    def info(self) -> ArabicBackendInfo: ...
    def analyze(self, text: str, *, dediacritize: bool = False) -> ArabicAnalysis: ...
    def identify_dialect(self, text: str) -> dict[str, float]: ...


class SinaToolsBackend:
    """SinaTools backend (stub). Install with: pip install sinatools.

    Use case: competitive speed/accuracy across multiple Arabic NLP tasks.
    Per §3.3, SinaTools led on both speed and accuracy in independent
    benchmarking on two tasks.
    """

    name = "sinatools"

    def __init__(self) -> None:
        raise NotImplementedError(
            "SinaTools backend not yet wired. Install with `pip install sinatools` "
            "and re-run. The interface is defined here so it can be swapped in "
            "without touching the rest of the engine."
        )

    def info(self) -> ArabicBackendInfo: ...
    def analyze(self, text: str, *, dediacritize: bool = False) -> ArabicAnalysis: ...
    def identify_dialect(self, text: str) -> dict[str, float]: ...


# --------------------------------------------------------------------------- #
# Registry: maps (backend_name, dialect) → backend instance (cached)
# --------------------------------------------------------------------------- #


@functools.lru_cache(maxsize=4)
def get_arabic_backend(backend: str = "camel", dialect: str = "msa") -> ArabicBackend:
    """Return a cached Arabic backend instance.

    Defaults: CAMeL Tools + MSA. Phase 4+ may branch on dialect to load
    the appropriate CAMeL DB (Egyptian, Gulf, Levantine).
    """
    if backend == "camel":
        return CamelBackend(default_dialect=dialect)
    if backend == "farasa":
        return FarasaBackend()
    if backend == "sinatools":
        return SinaToolsBackend()
    raise ValueError(f"Unknown Arabic backend: {backend}")


# --------------------------------------------------------------------------- #
# Public API used by the API routes + grounded-AI tools
# --------------------------------------------------------------------------- #


def analyze_arabic(
    text: str, *, backend: str = "camel", dialect: str = "msa", dediacritize: bool = False
) -> ArabicAnalysis:
    """Analyze Arabic text — tokenize + morphology (root, pattern, lemma, pos)
    + Buckwalter transliteration + dialect detection."""
    b = get_arabic_backend(backend, dialect)
    return b.analyze(text, dediacritize=dediacritize)


def identify_arabic_dialect(
    text: str, *, backend: str = "camel", include_cities: bool = False
) -> dict:
    """Identify the Arabic dialect of a text.

    Returns a probability distribution over {msa, egy, glf, lev} by default.
    If `include_cities=True`, also returns the raw city-level scores from
    the CAMeL DIDModel6 (Beirut, Cairo, Doha, MSA, Rabat, Tunis).
    """
    b = get_arabic_backend(backend)
    buckets = b.identify_dialect(text)
    result: dict = {"dialect_distribution": buckets}
    if include_cities and hasattr(b, "_get_dialect_identifier"):
        try:
            did = b._get_dialect_identifier()
            preds = did.predict([text])
            if preds:
                # City codes → friendly names
                city_names = {
                    "MSA": "Modern Standard Arabic",
                    "BEI": "Beirut (Levantine)",
                    "CAI": "Cairo (Egyptian)",
                    "DOH": "Doha (Gulf)",
                    "RAB": "Rabat (Maghrebi)",
                    "TUN": "Tunis (Maghrebi)",
                }
                result["city_scores"] = {
                    city_names.get(k, k): float(v) for k, v in preds[0].scores.items()
                }
                result["top_city"] = preds[0].top
        except Exception as e:
            log.warning("city_scores_failed", error=str(e))
    return result


def extract_arabic_roots(text: str) -> list[dict]:
    """Extract roots (الجذر) from Arabic text. Returns one dict per token:
    {token, root, pattern, lemma}."""
    analysis = analyze_arabic(text)
    return [
        {
            "token": t.text,
            "root": t.root,
            "pattern": t.pattern,
            "lemma": t.lemma,
            "pos": t.pos,
            "buckwalter": t.buckwalter,
        }
        for t in analysis.tokens
        if t.root
    ]


def segment_arabic_clitics(text: str) -> list[dict]:
    """Segment Arabic clitics (التصاق الضمائر والات). Uses CAMeL's
    simple_word_tokenize + the morphology analyzer's stem field as a
    first-pass segmentation. Phase 4 will swap in a proper clitic segmenter
    (CAMeL's `MorphologyDB` with `clitic` segmentation enabled)."""
    analysis = analyze_arabic(text)
    return [
        {
            "surface": t.text,
            "stem": t.stem,
            "pos": t.pos,
        }
        for t in analysis.tokens
    ]


def transliterate_buckwalter(text: str) -> str:
    """Transliterate Arabic text to Buckwalter encoding (Latin)."""
    # These three helpers only need camel_tools' PACKAGE data (char tables),
    # not the managed DB, so they work without a provisioned pack; pin the
    # env first anyway so a frozen bundle's pack wins the import-time
    # CT_DATA_DIR resolution.
    _ensure_camel_data_env()
    from camel_tools.utils.charmap import CharMapper

    bw = CharMapper.builtin_mapper("ar2bw")
    return bw.map_string(text)


def dediacritize_arabic(text: str) -> str:
    """Remove Arabic diacritics (التشكيل) from text."""
    _ensure_camel_data_env()
    from camel_tools.utils.dediac import dediac_ar

    return dediac_ar(text)


def normalize_arabic(text: str) -> str:
    """Normalize Arabic text (alef variants, teh marbuta, alef maksura)."""
    _ensure_camel_data_env()
    from camel_tools.utils.normalize import (
        normalize_alef_ar,
        normalize_alef_maksura_ar,
        normalize_teh_marbuta_ar,
    )

    text = normalize_alef_ar(text)
    text = normalize_alef_maksura_ar(text)
    text = normalize_teh_marbuta_ar(text)
    return text


# Tashkeel = harakat (U+064B-U+065F incl. shadda/sukun), Quranic annotation
# signs (U+0610-U+061A), superscript alef (U+0670) and the small-letter/
# end-mark blocks (U+06D6-U+06ED). Stripped from BOTH the text and the
# register markers before matching: Classical religious text is typically
# fully vocalized, so raw-token matching could never hit the marker sets
# (v1.2.14-9 sweep: a fully-vocalized hadith scored 1.0 MSA).
_TASHKEEL_RE = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")


def detect_arabic_register(text: str) -> dict[str, float]:
    """Detect Arabic register: Classical (Quranic/Classical), MSA, or Dialectal.
    Phase 3 heuristic — Phase 4 will use a proper classifier.

    Matching runs on tashkeel-stripped tokens (both sides), so vocalized
    Classical text is recognized; marker forms are the bare spellings.
    """
    # Very rough heuristic: presence of Classical markers (إنّ, قال, فعل) vs MSA
    classical_markers = {"إن", "قال", "فعل", "كان", "الذي", "التي"}
    dialect_markers = {"عايز", "شلون", "شو", "هيك", "ليش", "بقى"}
    # Order-preserving stripped token stream: the bigram probe below needs
    # the original word order, so the list is kept alongside the set.
    words = [w for w in (_TASHKEEL_RE.sub("", tok) for tok in text.split()) if w]
    text_words = set(words)
    c_score = sum(1 for m in classical_markers if m in text_words)
    # "يا أيها" is a bigram — a single-word set can never match it, so it is
    # tested as a phrase over the (tashkeel-stripped) token stream instead.
    if "يا أيها" in " ".join(words):
        c_score += 1
    d_score = sum(1 for m in dialect_markers if m in text_words)
    total = c_score + d_score + 1
    return {
        "classical": round(c_score / total, 3),
        "msa": round(1 / total, 3),
        "dialectal": round(d_score / total, 3),
    }


# --------------------------------------------------------------------------- #
# Adapter: wraps ArabicBackend to implement the general Pipeline protocol
# so Arabic corpora can be ingested through the same code path as English.
# --------------------------------------------------------------------------- #


class ArabicPipeline:
    """Adapter that wraps an ArabicBackend to implement the general Pipeline
    protocol (info/parse/parse_document).

    This lets the ingestion service call `get_pipeline(language='ar')` and
    get back an object that produces ParsedToken/ParsedSentence/ParsedDocument
    — the same shapes the storage layer expects — without knowing or caring
    that the underlying analysis is done by CAMeL Tools rather than spaCy.

    The mapping from ArabicToken to ParsedToken:
      text      → text
      lemma     → lemma (or dediacritized if lemma is empty)
      pos       → pos (mapped to UD-style if possible)
      pos_fine  → the RAW CAMeL/Calima tag (v1.2.0 — the language's
                  XPOS layer; previously the stem was stored here, which
                  made the 'calima' tagset impossible to serve)
      morph     → root + stem + pattern ("root=ك.ت.ب|stem=...|pattern=...")
      is_punct  → True if pos is "punct" or "punc" (v2.0.8 A3: CAMeL/CALIMA
                  MA actually tags punctuation "punc" — the old check only
                  matched "punct", so stored corpora kept is_punct=False)
    """

    def __init__(self, backend_name: str = "camel") -> None:
        if backend_name == "camel":
            self._backend = CamelBackend()
        elif backend_name == "farasa":
            self._backend = FarasaBackend()
        elif backend_name == "sinatools":
            self._backend = SinaToolsBackend()
        else:
            self._backend = CamelBackend()

        self._info: ArabicBackendInfo | None = None

    def info(self):
        from nlp.general.pipeline import PipelineInfo

        if self._info is None:
            bi = self._backend.info()
            # Annotation-version discipline (§4.8): a profile switch is a
            # pipeline change, so it must open a new AnnotationVersion. The
            # classic default stays byte-identical to the v2.0.9 line.
            version_suffix = "" if bi.analysis_profile == "classic" else f" ({bi.analysis_profile})"
            self._info = PipelineInfo(
                backend=f"arabic-{bi.name}",
                model_name=bi.model,
                model_version=f"{bi.version}{version_suffix}",
                spacy_version="(CAMeL Tools)",
                language="ar",
            )
        return self._info

    def parse(self, text: str):
        from nlp.general.pipeline import ParsedSentence, ParsedToken
        from nlp.stopwords import is_arabic_stopword

        analysis = self._backend.analyze(text, dediacritize=False)

        # Map ArabicToken → ParsedToken
        tokens: list[ParsedToken] = []
        for at in analysis.tokens:
            # Map Arabic POS to a UD-compatible tag (best effort)
            pos = self._map_pos(at.pos)
            # Store root + stem + pattern in the morph field
            morph_parts = []
            if at.root:
                morph_parts.append(f"root={at.root}")
            if at.stem:
                morph_parts.append(f"stem={at.stem}")
            if at.pattern:
                morph_parts.append(f"pattern={at.pattern}")
            morph = "|".join(morph_parts) if morph_parts else ""

            # v1.0.1: flag Arabic stopwords on the dediacritized form so
            # skip_stop / stopword filtering works for Arabic corpora.
            is_stop = is_arabic_stopword(at.dediacritized or "") or is_arabic_stopword(
                at.lemma or ""
            )

            tokens.append(
                ParsedToken(
                    text=at.text,
                    lemma=at.lemma or at.dediacritized or at.text,
                    pos=pos,
                    # v1.2.0: pos_fine is the language's fine/XPOS layer — for
                    # Arabic that is the RAW CAMeL tag (noun, verb, adj, ...),
                    # so the 'calima' tagset can be served from storage.
                    pos_fine=at.pos or "",
                    morph=morph,
                    dep_head=0,  # Arabic backend doesn't produce dependency parse
                    dep_rel="dep",
                    # v2.0.8 (A3): accept both spellings — CAMeL/CALIMA MA
                    # tags punctuation "punc", SinaTools/Farasa "punct".
                    is_punct=at.pos.lower() in ("punct", "punc"),
                    is_stop=is_stop,
                )
            )

        yield ParsedSentence(tokens=tokens)

    def parse_document(self, text: str):
        """Segment into sentences, then analyze each one.

        v1.0.1 fix: previously the whole document was yielded as a SINGLE
        sentence, which made sentence-scoped operations degenerate for Arabic
        (KWIC context = whole document, n-gram sentence boundaries inert,
        'same-sentence' collocation = same document). This rule-based
        sentencizer splits on Arabic/Latin terminal punctuation while
        protecting decimal numbers ('3.4', '٢٠٠٧.' at line ends still split).
        """
        from nlp.general.pipeline import ParsedDocument

        doc = ParsedDocument(sentences=[])
        for chunk in split_arabic_sentences(text):
            for parsed in self.parse(chunk):
                doc.sentences.append(parsed)
        return doc

    @staticmethod
    def _map_pos(arabic_pos: str) -> str:
        """Map CAMeL POS tags to Universal Dependencies (UPOS) tags.

        CAMeL uses its own tag set; we map to the closest UPOS equivalent
        so downstream analysis (POS distribution, POS n-grams, etc.) works
        consistently with English corpora.
        """
        pos_lower = arabic_pos.lower().strip()
        mapping = {
            "noun": "NOUN",
            "verb": "VERB",
            "adj": "ADJ",
            "adj_num": "ADJ",
            "adv": "ADV",
            "prep": "ADP",
            "prep_comp": "ADP",
            "pron": "PRON",
            "pron_dem": "PRON",
            "pron_rel": "PRON",
            "pron_inter": "PRON",
            "conj": "CCONJ",
            "conj_sub": "SCONJ",
            "punct": "PUNCT",
            # v2.0.8 (A3): CAMeL/CALIMA MA spells punctuation "punc"
            "punc": "PUNCT",
            "num": "NUM",
            "digit": "NUM",
            "interj": "INTJ",
            "part": "PART",
            "det": "DET",
            "part_focus": "PART",
            "part_neg": "PART",
            "part_inter": "PART",
            "part_voc": "PART",
            "abbrev": "X",
            "foreign": "X",
            "pseudo_verb": "VERB",
            "noun_prop": "PROPN",
        }
        return mapping.get(pos_lower, "X")


# --------------------------------------------------------------------------- #
# v1.0.1 — Arabic sentence segmentation (rule-based)
# v2.0.1 — principled rule fixes from the AraSEG PA-dev error budget
#   (FP 2,894 = 2,336 '.' + 259 '؛' + 192 '؟' + 105 '!' + 2 '?';
#    FN 4,926 = 3,880 no-cue + 1,046 verse markers + 156 blank-line):
#   (1) **Terminal-run collapse** — a RUN of terminal marks separated by
#       whitespace (` . . . ` ellipsis, masked words, `!!!`, `؟!`) is ONE
#       terminator, not one per mark (UAX #14 SB4a/SB8 practice; NLTK punkt
#       does the same). Ellipsis currently over-segments every KWIC context,
#       collocation window and per-sentence sentiment.
#   (2) **`؛` demoted from terminal to clause-level** — the AraSEG PA dev
#       gold ends a sentence at only 90/349 `؛` (26%); MSA norms treat `؛`
#       as "separates units more strongly than ، but less finally than a
#       full stop" (Yagi, "Is Arabic punctuation rule-governed?", Cogent
#       Arts & Humanities, 2024). The AraSEG paper's own Pnx-Boundary
#       baseline likewise uses corpus-derived, not fixed, rules for `؛`.
#   (3) **Quote-parity guard** (pySBD-class) — ؟/!/. inside an UNCLOSED
#       quotation (reported speech) do not end a sentence; the suppressed
#       terminal may close the sentence at the closing quote instead.
#       A newline resets the guard, so one unmatched quote in messy OCR
#       text cannot suppress boundaries beyond its own line.
# post-v2.0.1 — quote-guard tightening (regression: a stray self-paired
#   quote opened the guard with no closer anywhere, disabling every
#   boundary to end-of-line — e.g. the apostrophe in "Qur'an كاملا. ثم
#   ذهب. وعاد." yielded 1 sentence instead of 3):
#   (a) a quote style opens the guard ONLY IF its closer exists LATER ON
#       THE SAME LINE; otherwise the char is literal (stray '", 27",
#       unbalanced « from OCR) and cannot suppress the terminals after it;
#   (b) ASCII ' removed from _QUOTE_PAIRS entirely — apostrophes inside
#       words (Qur'an, sha'b) are never quote marks in this corpus domain.
#   The newline reset stays: an unclosed quote cannot leak across lines.
# --------------------------------------------------------------------------- #

_ARABIC_TERMINALS = set(".!?؟…\n")  # v2.0.1: ؛ removed — clause-level, not terminal
_ARABIC_SOFT_TERMINALS = _ARABIC_TERMINALS - {"\n"}
_ARABIC_DIGITS = set("٠١٢٣٤٥٦٧٨٩0123456789")

# Quote styles: opening char -> its closing char. " is self-paired; ASCII '
# is deliberately absent (post-v2.0.1): apostrophes never open the guard.
_QUOTE_PAIRS = {"«": "»", "“": "”", "‹": "›", "‘": "’", "﴿": "﴾", '"': '"'}
# closer char -> its opener (keyed lookups only — source-guard 1 forbids
# positional list indexing in engine code, so parity is tracked as per-style
# open counters instead of a stack peek)
_QUOTE_CLOSERS = {close: open_ for open_, close in _QUOTE_PAIRS.items()}


def split_arabic_sentences(text: str) -> list[str]:
    """Rule-based Arabic sentence segmentation.

    Splits after terminal punctuation (. ! ؟ … and newlines) when followed
    by whitespace or end-of-text, EXCEPT: a period sandwiched between digits
    (decimal numbers like 3.4), any mark inside a run of consecutive
    terminals (see rule 1 above), marks inside unclosed quotations (rule 3),
    and — since v2.0.1 — `؛` no longer terminates a sentence at all (rule 2).
    A quote opens the guard only if its closer appears LATER ON THE SAME
    LINE (post-v2.0.1): stray ' / " / « without a closer stay literal and
    never suppress the terminals after them; ASCII ' never guards at all.
    A newline always ends a sentence (and resets the quote guard). Returns
    non-empty chunks; if no terminal punctuation is found the whole text is
    one segment (same as before for very short inputs).
    """
    if not text or not text.strip():
        return []
    chunks: list[str] = []
    buf: list[str] = []
    quote_depth: dict[str, int] = {}  # opener char -> open count (keyed, guard-1 clean)
    terminal_in_quote = False  # a suppressed terminal inside the open quote(s)
    n = len(text)

    def flush() -> None:
        candidate = "".join(buf).strip()
        if candidate:
            chunks.append(candidate)
        buf.clear()

    for i, ch in enumerate(text):
        buf.append(ch)
        if ch in _QUOTE_CLOSERS:
            opener = _QUOTE_CLOSERS[ch]
            if quote_depth.get(opener, 0) > 0:
                quote_depth[opener] -= 1
                if not any(quote_depth.values()) and terminal_in_quote:
                    nxt = text[i + 1] if i + 1 < n else ""
                    if nxt == "" or nxt.isspace():
                        # QuoteGuard: the terminal inside the quote ends the
                        # sentence at the closing quote, not inside it
                        flush()
                        terminal_in_quote = False
                continue
            if ch not in _QUOTE_PAIRS:
                continue  # stray closer for a non-self-paired style — literal
            # self-paired char (") with nothing open acts as an opener
        if ch in _QUOTE_PAIRS:
            # post-v2.0.1: open the guard only if the closer exists later on
            # the SAME line — a stray quote (Qur'an, 27", unbalanced «) stays
            # literal and cannot disable boundaries to end-of-line
            line_end = text.find("\n", i + 1)
            if line_end == -1:
                line_end = n
            if text.find(_QUOTE_PAIRS[ch], i + 1, line_end) == -1:
                continue
            quote_depth[ch] = quote_depth.get(ch, 0) + 1
            continue
        if ch == "\n":
            # a newline always ends a sentence; it also resets unclosed
            # quotes so one stray quote cannot leak suppression across lines
            quote_depth.clear()
            terminal_in_quote = False
            flush()
            continue
        if ch not in _ARABIC_TERMINALS:
            continue
        if ch == ".":
            prev_digit = i > 0 and text[i - 1] in _ARABIC_DIGITS
            next_char = text[i + 1] if i + 1 < n else ""
            if prev_digit and next_char in _ARABIC_DIGITS:
                # decimal number like 3.4 — not a sentence boundary
                continue
        if any(quote_depth.values()):
            terminal_in_quote = True
            continue
        # terminal-run collapse: wait for the LAST terminal of the run
        j = i + 1
        while j < n and text[j].isspace():
            j += 1
        if j < n and text[j] in _ARABIC_SOFT_TERMINALS:
            continue
        flush()
    tail = "".join(buf).strip()
    if tail:
        chunks.append(tail)
    return chunks if chunks else ([text.strip()] if text.strip() else [])
