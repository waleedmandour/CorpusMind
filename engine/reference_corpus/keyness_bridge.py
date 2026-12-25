"""Bridge between installed reference frequency lists and keyness analysis.

The existing ``stats.service.compute_keyness`` requires both the target and
the reference to be ``Corpus`` rows in the database (it joins on
``AnnotationVersion`` → ``Token`` to compute word frequencies). That's the
right design for *user-uploaded* reference corpora, but it's overkill for
*bundled* reference frequency lists: we already know the per-word
frequencies, we don't need to re-tokenise a 12 MB reference corpus on every
keyness run.

This module provides:

  * ``load_frequency_list(name)`` — read an installed reference's file
    (TSV / CSV / JSON) into a ``Counter`` of ``{word: freq}``.
  * ``compute_keyness_with_reference_list(target_corpus_id, ref_name)``
    — run keyness using the *target corpus* frequencies (computed live
    via the existing DB query) against the *reference list* frequencies
    (loaded from disk). Returns the same ``KeynessResult`` shape as
    ``stats.service.compute_keyness``, so the API and UI are unchanged.

The mathematical formulas are reused from ``stats.measures`` — we don't
reimplement keyness here, we just feed the bridge's frequency counters
into the same per-row calculator.
"""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from functools import lru_cache
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from stats.measures import (
    benjamini_hochberg,
    compute_keyness_row,
    p_value_ll,
    split_keywords_by_direction,
)
from stats.service import KeynessResult, _corpus_size, _latest_version_id

from .manager import ReferenceCorpusManager, get_manager

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Frequency-list loaders (one per ReferenceFormat)
# --------------------------------------------------------------------------- #


def _load_tsv_freq(path: Path, delimiter: str = "\t") -> Counter[str]:
    """Load a ``word<TAB>freq`` file. Skips comment lines starting with #."""
    out: Counter[str] = Counter()
    with open(path, encoding="utf-8") as f:
        reader = csv.reader(f, delimiter=delimiter)
        for row in reader:
            if not row or row[0].startswith("#"):
                continue
            if len(row) < 2:
                continue
            word = row[0].strip().lower()
            try:
                freq = int(row[1])
            except ValueError:
                continue
            if word and freq > 0:
                out[word] += freq
    return out


def _load_csv_freq(path: Path) -> Counter[str]:
    return _load_tsv_freq(path, delimiter=",")


def _load_json_freq(path: Path) -> Counter[str]:
    """Load a ``[{"word": ..., "freq": ...}, ...]`` JSON file."""
    out: Counter[str] = Counter()
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array, got {type(data).__name__}")
    for item in data:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word", "")).strip().lower()
        try:
            freq = int(item.get("freq", 0))
        except (ValueError, TypeError):
            continue
        if word and freq > 0:
            out[word] += freq
    return out


_LOADERS = {
    "tsv_freq": _load_tsv_freq,
    "csv_freq": _load_csv_freq,
    "json_freq": _load_json_freq,
}


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def load_frequency_list(
    name: str,
    *,
    manager: ReferenceCorpusManager | None = None,
) -> Counter[str]:
    """Load an installed reference frequency list into a ``Counter``.

    Results are cached per-process keyed by (name, mtime, size) so repeated
    keyness calls against the same reference don't re-parse the file. The
    cache invalidates automatically if the file changes on disk (e.g. the
    user re-downloads a newer version).
    """
    manager = manager or get_manager()
    spec = manager.spec(name)
    entry = manager.manifest.get(name)
    if entry is None:
        raise FileNotFoundError(f"Reference '{name}' is not installed")
    path = manager.resolve_path(name)
    loader = _LOADERS.get(spec.format)
    if loader is None:
        raise ValueError(f"Unsupported format '{spec.format}' for '{name}'")
    return _cached_load(path, spec.format, entry.sha256)


@lru_cache(maxsize=8)
def _cached_load(path_str: str, fmt: str, sha256: str) -> Counter[str]:
    """Inner cached loader. The cache key includes the SHA-256 so a
    re-download with a new hash automatically invalidates the cache."""
    path = Path(path_str)
    loader = _LOADERS[fmt]
    freqs = loader(path)
    log.info(
        "reference_freq_list_loaded",
        path=str(path), types=len(freqs), tokens=sum(freqs.values()),
        sha256_prefix=sha256[:12],
    )
    return freqs


def invalidate_cache(name: str | None = None) -> None:
    """Clear the frequency-list cache. Call after a re-download."""
    if name is None:
        _cached_load.cache_clear()
    else:
        # lru_cache doesn't support selective invalidation; clear all.
        # This is fine — we rarely have more than 2-3 references cached.
        _cached_load.cache_clear()


# --------------------------------------------------------------------------- #
# Keyness against a reference frequency list
# --------------------------------------------------------------------------- #


async def compute_keyness_with_reference_list(
    session: AsyncSession,
    target_corpus_id: str,
    reference_name: str,
    *,
    min_freq: int = 5,
    measures: list[str] | None = None,
    limit: int = 500,
) -> KeynessResult:
    """Keyness with a bundled reference frequency list.

    Reuses the same per-row formula calculator as
    ``stats.service.compute_keyness`` so the math stays identical. Only
    the input pipeline differs: the reference frequencies come from the
    on-disk frequency list, not from a DB query against a reference Corpus.
    """
    from sqlalchemy import select

    from storage.models import Token

    if measures is None:
        measures = [
            "log_likelihood", "chi_square", "log_ratio",
            "pct_diff", "simple_maths", "odds_ratio",
        ]

    # 1) Target frequencies from the DB.
    target_vid = await _latest_version_id(session, target_corpus_id)
    if not target_vid:
        return KeynessResult(
            target_corpus_id=target_corpus_id,
            reference_corpus_id=f"ref:{reference_name}",
            measures=measures, positive_keywords=[], negative_keywords=[],
            N1=0, N2=0,
        )

    N1 = await _corpus_size(session, target_vid)
    stmt = (
        select(Token.text, )
        .where(
            Token.version_id == target_vid,
            Token.is_punct == False,  # noqa: E712
            Token.pos != "SPACE",
        )
    )
    rows = (await session.execute(stmt)).all()
    target_freqs: Counter[str] = Counter()
    for (text,) in rows:
        target_freqs[(text or "").lower()] += 1

    # 2) Reference frequencies from disk.
    manager = get_manager()
    spec = manager.spec(reference_name)
    ref_freqs = load_frequency_list(reference_name)

    # v2.0.9 (keyness-validity fix): N2 must be the SOURCE corpus's token
    # total, not the sum of the listed counts. For any top-N list the sum
    # of listed counts is far below the real corpus (the mislabelled BE06
    # list summed to 397,094 against an advertised 1M-token corpus), which
    # inflated reference relative frequencies and pushed keyness negative.
    # Priority: explicit registry metadata (`reference_tokens`, populated
    # from the documented source size or the list's own per-million
    # normalization) → fall back to the list total with an explicit caveat.
    N2: int
    warnings: list[str] = []
    if spec.reference_tokens and spec.reference_tokens > 0:
        N2 = spec.reference_tokens
        warnings.append(
            f"N2 = {N2} tokens (reference_tokens metadata for '{reference_name}' — "
            f"the documented size of the source corpus behind the list, not the "
            f"sum of the listed counts)."
        )
    else:
        N2 = sum(ref_freqs.values())
        warnings.append(
            f"N2 = {N2} = the sum of the listed counts — the source corpus size "
            f"for '{reference_name}' is unknown, so reference relative "
            f"frequencies may be inflated and keyness pushed negative. Prefer a "
            f"reference with documented size metadata or a full corpus."
        )

    # v1.0.1 methodological fix: a bundled *top-N* list is not a full corpus.
    # A target word absent from the list is NOT absent from the reference
    # corpus — treating f2=0 as a real zero produced floods of spurious
    # infinite-effect keywords (Log Ratio / %DIFF = ±inf). Default now:
    # exclude target words that the list doesn't cover, and say so.
    ref_types = len(ref_freqs)
    if ref_types < 5000:
        warnings.append(
            f"The reference list '{reference_name}' covers only {ref_types} types - "
            f"it is a top-N frequency list, not a full corpus. Words absent from "
            f"the list are excluded from this ranking; for publishable keyness, "
            f"install and use a full bundled reference corpus (e.g. BNC Baby, "
            f"BAWE, Leipzig) instead."
        )
    covered = set(ref_freqs)
    skipped = sum(1 for term in target_freqs if term not in covered)
    if skipped:
        warnings.append(
            f"{skipped} target type(s) absent from the reference list were excluded "
            f"from the ranking (f2=0 against a top-N list is not a true zero)."
        )

    # 3) Compute per-row keyness using the shared formula.
    # ``compute_keyness_row`` always computes the full §12 battery; the FULL
    # battery values are captured below BEFORE any measure-subset filtering,
    # because p_ll/q_bh and the direction split both need log_likelihood /
    # log_ratio even when the caller requests a subset that omits them.
    all_terms = set(target_freqs) & set(ref_freqs)
    results = []
    for term in all_terms:
        f1 = target_freqs.get(term, 0)
        f2 = ref_freqs.get(term, 0)
        # Skip terms that don't meet the min-frequency threshold in the
        # target corpus — they wouldn't be interpretable as keywords anyway.
        if f1 < min_freq:
            continue
        results.append(compute_keyness_row(term, f1, f2, N1, N2))

    full_ll = {r.term: r.measures.get("log_likelihood", 0.0) for r in results}
    full_lr = {r.term: r.measures.get("log_ratio", 0.0) for r in results}

    # v2.0.0 (F4): exact per-word p-values + Benjamini–Hochberg FDR over
    # ALL tested terms — computed from the full battery, before any subset
    # filtering and before sorting/limiting.
    ll_vals = [r.measures.get("log_likelihood", 0.0) for r in results]
    p_vals = [p_value_ll(ll) if math.isfinite(ll) else 1.0 for ll in ll_vals]
    q_vals = benjamini_hochberg(p_vals)
    for r, p, q in zip(results, p_vals, q_vals, strict=True):
        r.measures["p_ll"] = round(p, 6)
        r.measures["q_bh"] = round(q, 6)

    # v2.0.0 (§1): apply the requested measure subset AFTER the p/q step —
    # p_ll and q_bh are ALWAYS attached, and the direction split reads
    # log_ratio from the full battery captured above (G² is unsigned).
    # KeynessRow is frozen, so the dict is edited in place (the previous
    # rebind `row.measures = {...}` would raise FrozenInstanceError on any
    # subset request).
    allowed = set(measures) | {"p_ll", "q_bh"}
    for r in results:
        if set(r.measures) != allowed:
            for k in [k for k in r.measures if k not in allowed]:
                del r.measures[k]

    # 4) Sort + split into positive / negative via the shared helper
    # (positive = log_ratio > 0, negative = log_ratio < 0).
    triples = [(r, full_ll[r.term], full_lr[r.term]) for r in results]
    triples.sort(key=lambda t: t[1], reverse=True)
    positive, negative = split_keywords_by_direction(triples, limit=limit)

    return KeynessResult(
        target_corpus_id=target_corpus_id,
        reference_corpus_id=f"ref:{reference_name}",
        measures=measures,
        positive_keywords=positive,
        negative_keywords=negative,
        N1=N1, N2=N2,
        warnings=[
            *warnings,
            f"{len(results)} words tested; log-likelihood thresholds are PER-WORD. "
            f"Significance after multiple-testing correction = q_bh < 0.05 "
            f"(Benjamini–Hochberg FDR); always read alongside an effect size "
            f"(log_ratio / pct_diff).",
        ],
    )
