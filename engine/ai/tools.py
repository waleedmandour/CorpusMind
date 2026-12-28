"""
Phase 1+2 grounded-AI tool registry (§11.2).

Each tool is a closure over an async session factory so it can run DB queries
on demand. Every tool returns plain dict / list output that the model can cite
in its final answer — and the assistant layer's `grounded: bool` flag flips
true whenever at least one tool was invoked.
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import asdict
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from ai.providers import ProviderRegistry
from ai.tool_contracts import (
    TOOL_CONTRACTS,
    invalid_value_error,
    missing_args_question,
)
from app.arabic_concurrency import ArabicBusyError, gate
from app.logging import get_logger
from app.settings import get_settings
from discourse.service import (
    compute_dependency_analysis,
    compute_discourse_analysis,
    compute_grammar_analysis,
    compute_metaphor_candidates,
    compute_ngrams,
    compute_pos_analysis,
    compute_sentiment,
    compute_vocab_profile,
)
from nlp.arabic.pipeline import (
    analyze_arabic,
    detect_arabic_register,
    extract_arabic_roots,
    identify_arabic_dialect,
    transliterate_buckwalter,
)
from stats.service import (
    _latest_version_id,
    compute_collocations,
    compute_dispersion,
    compute_frequency,
    compute_group_frequency,
    compute_keyness,
    search_concordance,
)
from storage.session import session_scope

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Tool implementations
# --------------------------------------------------------------------------- #
# Each is an async function taking a session and the tool's args.
# They return JSON-serializable dicts that get fed back to the LLM.


async def _search_cql(session: AsyncSession, *, corpus_id: str, query: str,
                      window: int = 5, limit: int = 20,
                      subcorpus_id: str | None = None) -> dict:
    """v1.2.13-2 AI tool: CQL-lite concordance with grounded line_ids.

    Runs under the SAME matcher guards as the HTTP route (work budget,
    deadline, thread offloading); returns KWIC lines the model can cite by
    line_id (grounded evidence, kind: concordance_line).
    v2.0.13-rc1 (F-impl-2): optional subcorpus scope.
    """
    from stats.cql import search_concordance_cql

    document_ids, err = await _resolve_tool_subcorpus(session, "search_cql", subcorpus_id)
    if err is not None:
        return err
    r = await search_concordance_cql(
        session, corpus_id, query, window=window, limit=max(1, min(limit, 50)),
        document_ids=document_ids,
    )
    return {
        "mode": "cql",
        "query": query,
        "parsed": r.query.get("parsed"),
        "within": r.query.get("within"),
        "total": r.total,
        "total_capped": bool(r.query.get("total_capped")),
        "lines": [
            {
                "line_id": l.line_id,
                "document": l.document_filename,
                "left": l.left,
                "node": l.node,
                "right": l.right,
                "pos": l.pos,
                "lemma": l.lemma,
            }
            for l in r.lines
        ],
    }


async def _search_concordance(session: AsyncSession, *, corpus_id: str, query: str,
                              level: str = "word", window: int = 5, limit: int = 20,
                              subcorpus_id: str | None = None) -> dict:
    """v2.0.13-rc1 (F-impl-2): optional subcorpus scope — the HTTP endpoint
    has accepted one since Issue 2; the tool surface now matches."""
    document_ids, err = await _resolve_tool_subcorpus(session, "search_concordance", subcorpus_id)
    if err is not None:
        return err
    r = await search_concordance(
        session, corpus_id, query, level=level, window=window, limit=limit,
        document_ids=document_ids,
    )
    return {
        "total_matches": r.total,
        "query": r.query,
        "lines": [
            {
                "line_id": l.line_id,
                "document": l.document_filename,
                "left": l.left,
                "node": l.node,
                "right": l.right,
                "pos": l.pos,
                "lemma": l.lemma,
            }
            for l in r.lines
        ],
    }


async def _get_frequency(session: AsyncSession, *, corpus_id: str, unit: str = "word",
                         limit: int = 20, subcorpus_id: str | None = None,
                         min_freq: int = 1, include_punct: bool = False,
                         stopword_list_id: str | None = None) -> dict:
    """v2.0.13-rc1 (F-impl-2): optional subcorpus scope.

    v2.0.14 (rc-review: "misses on-screen frequency settings"): the tool now
    accepts the frequency panel's on-screen settings — min_freq, include_punct
    and stopword_list_id (resolved exactly like the analysis endpoint) — so a
    tool call with the panel's settings reproduces the panel's numbers."""
    from api.wordlists import resolve_stopword_set

    document_ids, err = await _resolve_tool_subcorpus(session, "get_frequency", subcorpus_id)
    if err is not None:
        return err
    stopword_set = await resolve_stopword_set(session, stopword_list_id)
    r = await compute_frequency(session, corpus_id, unit=unit, min_freq=min_freq,
                                limit=limit, include_punct=include_punct,
                                document_ids=document_ids, stopword_set=stopword_set)
    return {
        "unit": r.unit,
        "total_tokens": r.total_tokens,
        "total_types": r.total_types,
        "sttr": r.sttr,
        "top_items": r.rows[:limit],
    }


async def _compute_collocations(session: AsyncSession, *, corpus_id: str, node: str,
                                 window: int = 5, min_freq: int = 3,
                                 measures: list[str] | None = None,
                                 level: Literal["word", "lemma"] = "word",
                                 span_left: int | None = None,
                                 span_right: int | None = None,
                                 pos_exclude: list[str] | None = None,
                                 stopword_list_id: str | None = None,
                                 normalize_arabic: bool = False,
                                 subcorpus_id: str | None = None) -> dict:
    """v2.0.8 (B4): accept the analysis panel's full parameter set so the
    tool's numbers can MATCH the panel when the panel's settings are passed
    (the panel sends level explicitly). v2.0.10 item 1.0: the DEFAULT is back
    to "word" (the v2.0.9 contract) — the B4 "lemma" default silently ran
    every assistant collocation call at lemma level and the gold re-freeze
    recorded those outputs. stopword_list_id resolves exactly like the
    analysis endpoint resolves it. v2.0.13-rc1 (F-impl-2): optional
    subcorpus scope."""
    from api.wordlists import resolve_stopword_set

    document_ids, err = await _resolve_tool_subcorpus(session, "compute_collocations", subcorpus_id)
    if err is not None:
        return err
    stopword_set = await resolve_stopword_set(session, stopword_list_id)
    r = await compute_collocations(
        session, corpus_id, node, level=level, window=window,
        span_left=span_left, span_right=span_right, min_freq=min_freq,
        measures=measures, pos_exclude=pos_exclude, stopword_set=stopword_set,
        normalize_arabic=normalize_arabic, limit=20,
        document_ids=document_ids,
    )
    return {
        "node": r.node,
        "window": r.window,
        "min_freq": r.min_freq,
        "span_left": r.span_left,
        "span_right": r.span_right,
        "measures": r.measures,
        "top_collocates": r.rows,
    }


async def _resolve_tool_subcorpus(
    session: AsyncSession, tool: str, subcorpus_id: str | None
) -> tuple[list[str] | None, dict | None]:
    """v2.0.13-rc1 (F-impl-2): resolve a tool's subcorpus_id to document ids,
    answering an unknown id with a READABLE question (never a bare 404) —
    list_subcorpora shows the saved ids."""
    if not subcorpus_id:
        return None, None
    from fastapi import HTTPException as _HTTPException

    from api.corpora import resolve_subcorpus_document_ids

    try:
        return await resolve_subcorpus_document_ids(session, subcorpus_id), None
    except _HTTPException as e:
        return None, {
            "error": "invalid_argument_value",
            "tool": tool,
            "argument": "subcorpus_id",
            "value": subcorpus_id,
            "question": (
                f"Unknown subcorpus id {subcorpus_id!r} ({e.detail}). Run "
                f"list_subcorpora first to see the saved subcorpus ids."
            ),
        }


async def _compute_keyness(session: AsyncSession, *, target_corpus_id: str,
                           reference_corpus_id: str | None = None, limit: int = 20,
                           target_subcorpus_id: str | None = None,
                           reference_subcorpus_id: str | None = None,
                           reference_list: str | None = None) -> dict:
    # v2.0.10 (Part 2): a missing reference answers with a readable question
    # (the reference must come from the panel's selector or the user) instead
    # of a raw TypeError. The model cannot guess a reference corpus.
    # v2.0.13-rc1 (F-impl-2): either side may be scoped to a saved subcorpus
    # (target_subcorpus_id / reference_subcorpus_id) — the same corpora stay
    # valid for whole-corpus use. comparison_meta (E2) rides along.
    if not reference_corpus_id:
        return {
            "error": "missing_arguments",
            "tool": "compute_keyness",
            "missing": ["reference_corpus_id"],
            "question": (
                "Keyness compares a TARGET corpus against a REFERENCE corpus. "
                "Which reference should I use? Pick it in the analysis panel "
                "(the reference selector) or name one of your other corpora — "
                "I will not pick one for you, because the choice changes the "
                "keywords. A BUNDLED reference frequency list is also valid: "
                "pass reference_list (e.g. 'be06') if the user names one."
            ),
        }
    # v2.0.13-rc1: bundled-reference keyness (the Learner CIA flow uses it too) —
    # the reference frequencies come from the on-disk list, same formulas.
    # The subcorpus scopes are resolved BEFORE any branch uses them — the
    # bundled-reference path passes target_document_ids too.
    target_document_ids, err = await _resolve_tool_subcorpus(session, "compute_keyness", target_subcorpus_id)
    if err is not None:
        return err
    reference_document_ids, err = await _resolve_tool_subcorpus(session, "compute_keyness", reference_subcorpus_id)
    if err is not None:
        return err
    if reference_list:
        from reference_corpus.keyness_bridge import compute_keyness_with_reference_list

        r = await compute_keyness_with_reference_list(
            session, target_corpus_id, reference_list,
            min_freq=5, limit=limit,
            target_document_ids=target_document_ids,
        )
        return {
            "target_corpus_id": r.target_corpus_id,
            "reference": f"bundled:{reference_list}",
            "N1": r.N1,
            "N2": r.N2,
            "positive_keywords": r.positive_keywords[:limit],
            "negative_keywords": r.negative_keywords[:limit],
            "note": "Bundled reference frequency list — same formulas as corpus keyness.",
        }
    from sqlalchemy import func as _func
    from sqlalchemy import select as _select

    from stats.service import build_comparison_meta
    from storage.models import Document as _Document

    async def _doc_count(corpus_id: str, ids: list[str] | None) -> int:
        if ids is not None:
            return len(set(ids))
        return (
            await session.execute(
                _select(_func.count(_Document.id)).where(_Document.corpus_id == corpus_id)
            )
        ).scalar() or 0

    r = await compute_keyness(
        session, target_corpus_id, reference_corpus_id, limit=limit,
        target_document_ids=target_document_ids,
        reference_document_ids=reference_document_ids,
    )
    out = {
        "target_corpus_id": r.target_corpus_id,
        "reference_corpus_id": r.reference_corpus_id,
        "N1": r.N1,
        "N2": r.N2,
        "positive_keywords": r.positive_keywords[:limit],
        "negative_keywords": r.negative_keywords[:limit],
        "comparison_meta": build_comparison_meta(
            target_docs=await _doc_count(target_corpus_id, target_document_ids),
            target_tokens=r.N1,
            reference_docs=await _doc_count(reference_corpus_id, reference_document_ids),
            reference_tokens=r.N2,
        ),
    }
    if target_subcorpus_id:
        out["target_subcorpus_id"] = target_subcorpus_id
    if reference_subcorpus_id:
        out["reference_subcorpus_id"] = reference_subcorpus_id
    return out


async def _get_dispersion(session: AsyncSession, *, corpus_id: str, term: str,
                          level: str = "word", subcorpus_id: str | None = None) -> dict:
    """v2.0.13-rc1 (F-impl-2): optional subcorpus scope — parts are the
    subcorpus's documents; formulas unchanged."""
    document_ids, err = await _resolve_tool_subcorpus(session, "get_dispersion", subcorpus_id)
    if err is not None:
        return err
    r = await compute_dispersion(session, corpus_id, term, level=level,
                                 document_ids=document_ids)
    return {
        "term": r.term,
        "juillands_d": r.juillands_d,
        "gries_dp": r.gries_dp,
        # v2.0.13-rc1: DP-norm was dropped by the tool wrapper — restored so the
        # assistant reports the same battery as the panel (cross-corpus
        # comparability needs the normalized value).
        "gries_dp_norm": r.gries_dp_norm,
        "range": r.range,
        "range_percent": r.range_percent,
        "per_part_freqs": r.per_part_freqs,
    }


# --------------------------------------------------------------------------- #
# Phase 2 tools
# --------------------------------------------------------------------------- #


async def _get_ngrams(session: AsyncSession, *, corpus_id: str, n: int = 2,
                     min_freq: int = 5, min_range: int = 1, limit: int = 20) -> dict:
    r = await compute_ngrams(session, corpus_id, n=n, min_freq=min_freq,
                              min_range=min_range, limit=limit)
    return {
        "n": r.n, "total_tokens": r.total_tokens,
        "top_ngrams": r.rows,
        "min_freq": r.min_freq, "min_range": r.min_range,
    }


async def _get_pos_analysis(session: AsyncSession, *, corpus_id: str,
                            n: int = 2, limit: int = 20) -> dict:
    r = await compute_pos_analysis(session, corpus_id, n=n, limit=limit)
    return {
        "total_tokens": r.total_tokens,
        "distribution_top": r.distribution[:10],
        "pos_ngrams_top": r.pos_ngrams[:limit],
    }


_GRAMMAR_PATTERN_NAMES = ("passive_voice", "modal", "negation",
                          "relative_clause", "complex_np", "tense")


async def _grammar_query(session: AsyncSession, *, corpus_id: str,
                         patterns: list[str] | None = None, limit: int = 10) -> dict:
    # v2.0.10 (Part 2): a bare string ("passive") must not be iterated into
    # letters, and an unknown name must be REJECTED with the valid list —
    # a count of 0 reads as a finding, so unknown names never reach the
    # detectors.
    if isinstance(patterns, str):
        patterns = [patterns]
    if patterns is not None:
        bad = [p for p in patterns if p not in _GRAMMAR_PATTERN_NAMES]
        if bad:
            return {
                "error": "invalid_argument_value",
                "tool": "grammar_query",
                "argument": "patterns",
                "value": bad,
                "allowed": list(_GRAMMAR_PATTERN_NAMES),
                "question": (
                    f"grammar_query: unknown pattern name(s) {', '.join(bad)}. "
                    f"Valid patterns: {', '.join(_GRAMMAR_PATTERN_NAMES)}."
                ),
            }
    r = await compute_grammar_analysis(session, corpus_id, patterns=patterns, limit=limit)
    return {
        "counts": r.counts,
        "examples": {p: r.patterns.get(p, [])[:limit] for p in (patterns or r.counts.keys())},
    }


async def _dependency_query(session: AsyncSession, *, corpus_id: str,
                             relation: str = "nsubj", limit: int = 20) -> dict:
    r = await compute_dependency_analysis(session, corpus_id, relation=relation, limit=limit)
    return {"relation": r.relation, "top_pairs": r.rows}


async def _discourse_analysis(session: AsyncSession, *, corpus_id: str,
                              taxonomy: str = "hyland2005") -> dict:
    # v2.0.10 (Part 2): expose the taxonomy — the UI has a selector; the tool
    # never accepted it, so Arabic discourse requests failed. compute_discourse_analysis
    # raises ValueError for an unknown taxonomy; translate to a readable answer.
    try:
        r = await compute_discourse_analysis(session, corpus_id, taxonomy=taxonomy)
    except ValueError as e:
        return {
            "error": "invalid_argument_value",
            "tool": "discourse_analysis",
            "argument": "taxonomy",
            "value": taxonomy,
            "allowed": list(("hyland2005", "hallidayhasan1976", "martinwhite2005", "usas")),
            "question": f"discourse_analysis: {e}",
        }
    return {
        "taxonomy": r.taxonomy,
        "total_tokens": r.total_tokens,
        "categories": r.categories,
    }


async def _vocab_profile(session: AsyncSession, *, corpus_id: str) -> dict:
    # v2.0.10 (Part 2): an unsupported language (e.g. Arabic — the band lists
    # are English) answers with an honest explanation instead of a raw
    # vocab_bands_missing:ar error string.
    try:
        r = await compute_vocab_profile(session, corpus_id)
    except ValueError as e:
        msg = str(e)
        if msg.startswith("vocab_bands_missing:"):
            lang = msg.split(":", 1)[1]
            return {
                "error": "unsupported_language",
                "tool": "vocab_profile",
                "language": lang,
                "question": (
                    f"The vocabulary band lists (West/General Service List, "
                    f"Academic Word List) are English resources — I can't "
                    f"produce a band profile for a {lang} corpus, and I won't "
                    f"pretend otherwise. For {lang} I can report raw type/token "
                    f"figures and frequency lists instead (get_frequency)."
                ),
            }
        raise
    return {
        "total_tokens": r.total_tokens,
        "total_types": r.total_types,
        "bands": r.bands,
        "rare_words_count": len(r.rare_words),
        "academic_words_count": len(r.academic_words),
    }


async def _sentiment(session: AsyncSession, *, corpus_id: str) -> dict:
    r = await compute_sentiment(session, corpus_id)
    return {
        "total_sentences": r.total_sentences,
        "positive": r.positive, "negative": r.negative, "neutral": r.neutral,
        "avg_score": r.avg_score,
    }


async def _metaphor_candidates(session: AsyncSession, *, corpus_id: str,
                                limit: int = 10) -> dict:
    r = await compute_metaphor_candidates(session, corpus_id, limit=limit)
    return {
        "pipeline": r.pipeline,
        "verified_count": r.verified_count,
        "candidate_count": len(r.candidates),
        "candidates": r.candidates[:limit],
        "note": ("These are candidates only - the LLM triages via MIPVU decision "
                 "steps, and a human must verify before any candidate counts as a "
                 "confirmed metaphor in export/statistics (§8.17)."),
    }


# --------------------------------------------------------------------------- #
# Phase 3 tools — Arabic (§8.21)
# --------------------------------------------------------------------------- #


def _arabic_morphology(*, text: str, dialect: str = "msa") -> dict:
    """Analyze Arabic text — root extraction, pattern (وزن) identification,
    lemma normalization, POS, Buckwalter transliteration. No session needed."""
    analysis = analyze_arabic(text, dialect=dialect)
    return {
        "backend": analysis.backend,
        "detected_dialect": analysis.detected_dialect,
        "token_count": len(analysis.tokens),
        "top_tokens": [
            {
                "text": t.text, "root": t.root, "pattern": t.pattern,
                "lemma": t.lemma, "pos": t.pos, "buckwalter": t.buckwalter,
            }
            for t in analysis.tokens[:20]
        ],
    }


def _arabic_dialect_id(*, text: str) -> dict:
    """Identify Arabic dialect (MSA / Egyptian / Gulf / Levantine).
    Returns a probability distribution."""
    return {"dialect_distribution": identify_arabic_dialect(text)}


def _arabic_roots(*, text: str) -> dict:
    """Extract roots (الجذر) + patterns (الوزن) from Arabic text."""
    return {"roots": extract_arabic_roots(text)[:20]}


def _arabic_register(*, text: str) -> dict:
    """Detect Arabic register: Classical / MSA / Dialectal."""
    return {"register_distribution": detect_arabic_register(text)}


def _arabic_transliterate(*, text: str) -> dict:
    """Transliterate Arabic to Buckwalter encoding."""
    return {"buckwalter": transliterate_buckwalter(text)}


# --------------------------------------------------------------------------- #
# Phase 5 tools — multimodal discourse (§9.10–9.14)
# --------------------------------------------------------------------------- #
# These wrap the engine's discourse functions for the AI Assistant.
# They're stateless + sync because the heavy DB work (image loading) is
# done by the caller — these functions just take pre-fetched analysis data.


async def _load_cached_image_analysis(
    session: AsyncSession, *, image_set_id: str | None = None,
    image_id: str | None = None,
) -> list[dict[str, Any]]:
    """v2.0.10 (Part 2): load the CACHED vision analysis (ocr/colours/
    composition dicts, exactly what /vision stores on Image.analysis) for an
    image set or one image — so the model never has to supply vision objects
    it cannot see."""
    from sqlalchemy import select

    from storage.models import Image

    if image_id:
        img = await session.get(Image, image_id)
        images = [img] if img is not None else []
    elif image_set_id:
        images = (
            await session.execute(
                select(Image)
                .where(Image.image_set_id == image_set_id)
                .order_by(Image.created_at)
            )
        ).scalars().all()
    else:
        return []
    rows: list[dict[str, Any]] = []
    for img in images:
        a = img.analysis or {}
        if not (a.get("ocr") or a.get("colours") or a.get("composition")):
            continue
        rows.append({
            "filename": img.filename,
            "caption": img.caption or "",
            "ocr": a.get("ocr") or {},
            "colours": a.get("colours") or {},
            "composition": a.get("composition") or {},
        })
    return rows


def _image_tool_question(tool: str) -> dict:
    return {
        "error": "missing_arguments",
        "tool": tool,
        "missing": ["image_set_id or image_id"],
        "question": (
            f"{tool} reads the CACHED vision analysis of uploaded images. "
            f"Give me an image_set_id (list_image_sets shows them) or an "
            f"image_id — if the images have not been analysed yet, run the "
            f"Lens batch runner first. I cannot invent colour/composition/OCR "
            f"objects I have not seen."
        ),
    }


def _vision_objects(colours: dict, composition: dict, ocr: dict):
    from vision.pipeline import ColourAnalysis, CompositionAnalysis, OCRResult

    ocr = ocr if isinstance(ocr, dict) else {"text": str(ocr or "")}
    colours_obj = ColourAnalysis(
        dominant_colours=colours.get("dominant_colours", []),
        warm_cold_balance=colours.get("warm_cold_balance", 0),
        brightness=colours.get("brightness", 0),
        contrast=colours.get("contrast", 0),
        saturation=colours.get("saturation", 0),
        colour_symbolism_notes=colours.get("colour_symbolism_notes", []),
    )
    comp_obj = CompositionAnalysis(
        information_value=composition.get("information_value", {}),
        rule_of_thirds_intersections=composition.get("rule_of_thirds_intersections", []),
        salience_centre=tuple(composition.get("salience_centre", [0.5, 0.5])),
        visual_balance=composition.get("visual_balance", 0),
        framing_balance=composition.get("framing_balance", 0),
        vectors=composition.get("vectors", []),
    )
    ocr_obj = OCRResult(
        text=ocr.get("text", ""), confidence=ocr.get("confidence", 0),
        word_count=ocr.get("word_count", 0), engine=ocr.get("engine", "none"),
        language=ocr.get("language", "auto"),
    )
    return colours_obj, comp_obj, ocr_obj


async def _run_image_tool(
    session: AsyncSession | None, tool: str,
    *, image_set_id: str | None, image_id: str | None,
    colours: dict | None, composition: dict | None, ocr: dict | str | None,
    caption: str, analyse_fn, ocr_only: bool = False, info_needed: bool = False,
) -> dict:
    """Shared runner for the five vision-lens tools: load cached analysis by
    id when given, fall back to directly-passed dicts (panel/tests), aggregate
    claims across the set."""
    rows: list[dict[str, Any]] = []
    if session is not None and (image_set_id or image_id):
        rows = await _load_cached_image_analysis(
            session, image_set_id=image_set_id, image_id=image_id)
    if not rows:
        if colours is None and composition is None and ocr is None:
            return _image_tool_question(tool)
        rows = [{
            "filename": "(direct input)", "caption": caption or "",
            "colours": colours or {}, "composition": composition or {},
            "ocr": ocr if isinstance(ocr, dict) else {"text": str(ocr or "")},
        }]
    from vision.pipeline import ImageInfo

    claims: list[dict[str, Any]] = []
    framework = ""
    for row in rows:
        colours_obj, comp_obj, ocr_obj = _vision_objects(
            row["colours"], row["composition"], row["ocr"])
        if info_needed:
            info = ImageInfo(width=0, height=0, format="", mode="RGB", size_bytes=0)
            r = analyse_fn(info, ocr_obj, colours_obj, comp_obj)
        elif ocr_only:
            r = analyse_fn(ocr_obj, row["caption"])
        else:
            r = analyse_fn(colours_obj, comp_obj, ocr_obj, row["caption"])
        framework = r.framework
        for c in r.claims:
            claims.append({
                "category": getattr(c, "category", "") or getattr(c, "metafunction", ""),
                "claim": c.claim, "confidence": c.confidence,
            })
    return {
        "framework": framework,
        "image_count": len(rows),
        "sources": [row["filename"] for row in rows],
        "claim_count": len(claims),
        "top_claims": claims[:5],
    }


async def _visual_grammar(session: AsyncSession | None = None, *, image_set_id: str | None = None,
                          image_id: str | None = None, colours: dict | None = None,
                          composition: dict | None = None, ocr: dict | str | None = None,
                          caption: str = "") -> dict:
    """Analyse an image against Kress & van Leeuwen's Visual Grammar (§9.10) —
    reads the CACHED analysis of an image set/image, or direct dicts."""
    from multimodal.visual_grammar import analyse_visual_grammar

    return await _run_image_tool(
        session, "visual_grammar", image_set_id=image_set_id, image_id=image_id,
        colours=colours, composition=composition, ocr=ocr, caption=caption,
        analyse_fn=analyse_visual_grammar, info_needed=True,
    )


async def _social_semiotic(session: AsyncSession | None = None, *, image_set_id: str | None = None,
                           image_id: str | None = None, colours: dict | None = None,
                           composition: dict | None = None, ocr: dict | str | None = None,
                           caption: str = "") -> dict:
    """Social semiotic analysis (§9.11) — cached-analysis loading."""
    from multimodal.discourse import analyse_social_semiotic

    return await _run_image_tool(
        session, "social_semiotic", image_set_id=image_set_id, image_id=image_id,
        colours=colours, composition=composition, ocr=ocr, caption=caption,
        analyse_fn=analyse_social_semiotic,
    )


async def _cda(session: AsyncSession | None = None, *, image_set_id: str | None = None,
               image_id: str | None = None, colours: dict | None = None,
               composition: dict | None = None, ocr: dict | str | None = None,
               caption: str = "", framework: str = "fairclough") -> dict:
    """Critical Discourse Analysis (§9.12) — cached-analysis loading."""
    from multimodal.discourse import analyse_cda

    def _run(colours_obj, comp_obj, ocr_obj, cap):
        return analyse_cda(colours_obj, comp_obj, ocr_obj, cap, framework=framework)

    return await _run_image_tool(
        session, "cda", image_set_id=image_set_id, image_id=image_id,
        colours=colours, composition=composition, ocr=ocr, caption=caption,
        analyse_fn=_run,
    )


async def _persuasion(session: AsyncSession | None = None, *, image_set_id: str | None = None,
                      image_id: str | None = None, ocr: dict | str | None = None,
                      caption: str = "") -> dict:
    """Persuasion analysis (§9.13) — Aristotle + Toulmin. Accepts an ocr
    STRING gracefully (a model that pastes raw OCR text must not crash the
    tool with an AttributeError)."""
    from multimodal.discourse import analyse_persuasion

    return await _run_image_tool(
        session, "persuasion", image_set_id=image_set_id, image_id=image_id,
        colours=None, composition=None, ocr=ocr, caption=caption,
        analyse_fn=analyse_persuasion, ocr_only=True,
    )


async def _framing(session: AsyncSession | None = None, *, image_set_id: str | None = None,
                   image_id: str | None = None, ocr: dict | str | None = None,
                   caption: str = "") -> dict:
    """Framing analysis (§9.14) — Entman's 4 functions. Cached-analysis loading."""
    from multimodal.discourse import analyse_framing

    return await _run_image_tool(
        session, "framing", image_set_id=image_set_id, image_id=image_id,
        colours=None, composition=None, ocr=ocr, caption=caption,
        analyse_fn=analyse_framing, ocr_only=True,
    )


# --------------------------------------------------------------------------- #
# Registry factory
# --------------------------------------------------------------------------- #
# The tool schemas passed to the LLM. These match OpenAI's function-calling
# schema. Keep them tight — the more parameters the model has to fill, the
# more it gets wrong.


# --------------------------------------------------------------------------- #
# Vision / cross-modal tools (v1.2.0 Lens round) — DB-backed, read cached
# image analysis so the assistant can reason over BOTH text corpora and
# image sets. This is what lets Lens's assistant interpret collective data
# from textual and visual material in one conversation.
# --------------------------------------------------------------------------- #


async def _list_image_sets(session: AsyncSession, *, corpus_id: str) -> dict:
    """List the image sets inside a corpus (with per-set image counts)."""
    from sqlalchemy import func, select

    from storage.models import Corpus, Image, ImageSet

    corpus = await session.get(Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}
    rows = (
        await session.execute(
            select(ImageSet.id, ImageSet.name, func.count(Image.id))
            .outerjoin(Image, Image.image_set_id == ImageSet.id)
            .where(ImageSet.corpus_id == corpus_id)
            .group_by(ImageSet.id)
            .order_by(ImageSet.created_at)
        )
    ).all()
    return {
        "corpus_id": corpus_id,
        "corpus_name": corpus.name,
        "image_set_count": len(rows),
        "image_sets": [
            {"image_set_id": sid, "name": name, "image_count": n}
            for sid, name, n in rows
        ],
    }


async def _get_image_set_summary(session: AsyncSession, *, image_set_id: str) -> dict:
    """Digest of an image set's CACHED vision analysis (no model calls).

    Aggregates: VLM description coverage, recurring discourse themes,
    OCR-derived word list, and sample descriptions. Run the batch runner
    in the Lens UI first to populate more.
    """
    from collections import Counter

    from sqlalchemy import select

    from storage.models import Image, ImageSet

    iset = await session.get(ImageSet, image_set_id)
    if not iset:
        return {"error": f"Image set '{image_set_id}' not found."}
    images = (
        await session.execute(
            select(Image).where(Image.image_set_id == image_set_id).order_by(Image.created_at)
        )
    ).scalars().all()

    with_vlm = 0
    with_discourse = 0
    word_counter: Counter = Counter()
    theme_counts: dict[str, Counter] = {}
    description_samples: list[dict] = []

    for img in images:
        a = img.analysis or {}
        ocr_text = (a.get("ocr") or {}).get("text", "")
        if ocr_text:
            for w in ocr_text.lower().split():
                w = "".join(ch for ch in w if ch.isalpha())
                if len(w) > 2:
                    word_counter[w] += 1
        vlm = a.get("vision_llm") or {}
        if vlm:
            with_vlm += 1
            if len(description_samples) < 3:
                latest = max(vlm.values(), key=lambda d: d.get("timestamp", ""))
                description_samples.append(
                    {"filename": img.filename, "description": latest.get("description", "")[:400]}
                )
        discourse = a.get("vision_llm_discourse") or {}
        if discourse:
            with_discourse += 1
        for key, payload in discourse.items():
            framework = str(key).split(":")[0]
            bucket = theme_counts.setdefault(framework, Counter())
            for claim in payload.get("claims", []):
                bucket[claim.get("category", "?")] += 1

    recurring = [
        {
            "framework": fw,
            "total_claims": sum(c.values()),
            "categories": [{"category": cat, "count": n} for cat, n in c.most_common(5)],
        }
        for fw, c in sorted(theme_counts.items())
    ]

    return {
        "image_set_id": image_set_id,
        "name": iset.name,
        "image_count": len(images),
        "images_with_vlm": with_vlm,
        "images_with_discourse": with_discourse,
        "recurring_themes": recurring,
        "top_ocr_words": [{"word": w, "count": n} for w, n in word_counter.most_common(15)],
        "description_samples": description_samples,
        "note": (
            "Only CACHED analysis is shown. Run the batch runner "
            "(Vision view > Analyse set) to populate descriptions and "
            "discourse themes first."
        ) if with_vlm == 0 and with_discourse == 0 else "",
    }


async def _get_corpus_overview(session: AsyncSession, *, corpus_id: str) -> dict:
    """Cross-modal overview of a corpus: TEXT side (documents, tokens) +
    VISION side (image sets, images) in one result — the entry point for
    interpreting textual and visual data together."""
    from sqlalchemy import func, select

    from storage.models import AnnotationVersion, Corpus, Document, Image, ImageSet

    corpus = await session.get(Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}

    doc_count = (
        await session.execute(
            select(func.count(Document.id)).where(Document.corpus_id == corpus_id)
        )
    ).scalar_one()

    latest_version = (
        await session.execute(
            select(AnnotationVersion)
            .where(AnnotationVersion.corpus_id == corpus_id)
            .order_by(AnnotationVersion.created_at.desc())
            .limit(1)
        )
    ).scalars().first()

    set_rows = (
        await session.execute(
            select(ImageSet.id, ImageSet.name, func.count(Image.id))
            .outerjoin(Image, Image.image_set_id == ImageSet.id)
            .where(ImageSet.corpus_id == corpus_id)
            .group_by(ImageSet.id)
        )
    ).all()

    total_images = sum(n for _, _, n in set_rows)
    stats = corpus.stats or {}

    # v2.0.13-rc1 (F-impl-3/E4): the METADATA side — schema coverage, saved
    # subcorpora and the learner facets — joins text_side/vision_side so the
    # assistant can see what the corpus is tagged with before comparing
    # groups. Implemented with describe_coverage (storage.metadata).
    metadata_side: dict = {}
    try:
        from sqlalchemy import select as _select

        from storage.metadata import describe_coverage, ensure_default_schema
        from storage.models import Project
        from storage.models import Subcorpus as _Subcorpus

        project = (
            await session.get(Project, corpus.project_id) if corpus.project_id else None
        )
        if project is not None:
            schema = ensure_default_schema(project)
            meta_rows = (
                (await session.execute(
                    _select(Document.meta).where(Document.corpus_id == corpus_id)
                ))
                .scalars()
                .all()
            )
            coverage = describe_coverage([m or {} for m in meta_rows], schema)
            metadata_side = {
                "schema_fields": [
                    {
                        "key": key,
                        "type": entry.get("type"),
                        "coverage_pct": entry.get("pct"),
                    }
                    for key, entry in coverage.get("fields", {}).items()
                ],
                "custom_fields": [
                    c.get("key") for c in coverage.get("custom_fields", [])
                ],
                "learner": {"l1": corpus.l1 or "", "proficiency": corpus.proficiency or ""},
            }
            sub_rows = (
                (await session.execute(
                    _select(_Subcorpus)
                    .where(_Subcorpus.corpus_id == corpus_id)
                    .order_by(_Subcorpus.created_at)
                ))
                .scalars()
                .all()
            )
            sub_list = []
            for sc in sub_rows[:20]:
                matched = _match_meta_documents(sc.filter_criteria or {}, meta_rows)
                sub_list.append({
                    "id": sc.id,
                    "name": sc.name,
                    "criteria": sc.filter_criteria or {},
                    "docs": len(matched),
                })
            metadata_side["subcorpora"] = sub_list
    except Exception as e:  # metadata must never break the overview
        log.debug("overview_metadata_side_failed", corpus_id=corpus_id, error=str(e))

    return {
        "corpus_id": corpus_id,
        "name": corpus.name,
        "language": corpus.language,
        "genre": corpus.genre,
        "text_side": {
            "document_count": doc_count,
            "token_count": (latest_version.token_count if latest_version else stats.get("token_count", 0)),
            "type_count": (latest_version.type_count if latest_version else stats.get("type_count", 0)),
            "sentence_count": (latest_version.sentence_count if latest_version else stats.get("sentence_count", 0)),
        },
        "vision_side": {
            "image_set_count": len(set_rows),
            "image_count": total_images,
            "image_sets": [
                {"image_set_id": sid, "name": name, "image_count": n}
                for sid, name, n in set_rows
            ],
        },
        **({"metadata_side": metadata_side} if metadata_side else {}),
        "note": (
            "This corpus contains BOTH text documents and image sets. When "
            "interpreting them together, compare OCR vocabulary / visual themes "
            "with text-side keywords and phrase cross-modal claims as hypotheses."
        ) if doc_count > 0 and total_images > 0 else "",
    }


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (Workstream F-impl-1): METADATA + LEARNER + OCR tools.
# Read/analysis-only — the assistant can never WRITE metadata this round
# (§14); writes stay in the UI/API paths.
# --------------------------------------------------------------------------- #


def _match_meta_documents(
    criteria: dict, doc_rows: list[Any]
) -> list[str]:
    """Pure-Python mirror of the subcorpus criteria language (D6): exact
    key=value, year_min/year_max, <key>_in set membership and <key>_exists
    coverage filtering. Returns matching document ids.

    Rows arrive in three shapes: ``(doc_id, meta)``, ``(doc_id, filename,
    meta)``, or a bare meta dict (the corpus-overview caller only counts
    matches, so ids are synthesized per position). Rows are unpacked by
    SHAPE, never by tail position — the v1.2.7 USAS bug class that
    scripts/ci_source_guards.sh (guard 1) exists for: the previous
    tail-positional lookup read the meta dict positionally AND crashed
    with ``KeyError(0)`` for the dict-row caller whenever a corpus had a
    non-CQL subcorpus. A wrong-shape row now raises ``ValueError``
    instead of silently reading the wrong element as the meta dict."""
    if not criteria or criteria.get("kind") == "cql":
        return []
    out: list[str] = []
    for i, row in enumerate(doc_rows):
        if isinstance(row, dict):
            doc_id, meta = f"row-{i}", row
        elif len(row) == 3:
            doc_id, _filename, meta = row
        else:
            doc_id, meta = row  # (doc_id, meta); any other shape raises ValueError
        meta = meta or {}
        ok = True
        for key, value in criteria.items():
            if key == "year_min":
                ok = ok and str(meta.get("year", "")) >= str(value)
            elif key == "year_max":
                ok = ok and str(meta.get("year", "")) <= str(value)
            elif key.endswith("_in"):
                base = key[: -len("_in")]
                values = value if isinstance(value, list) else [value]
                ok = ok and str(meta.get(base)) in [str(v) for v in values]
            elif key.endswith("_exists"):
                base = key[: -len("_exists")]
                present = base in meta and meta.get(base) is not None
                ok = ok and (present if value else not present)
            else:
                ok = ok and str(meta.get(key)) == str(value)
            if not ok:
                break
        if ok:
            out.append(doc_id)
    return out


async def _get_metadata_schema(session: AsyncSession, *, corpus_id: str) -> dict:
    """The corpus's project metadata profile + per-field coverage (A1/E4)."""
    from sqlalchemy import select as _select

    from storage.metadata import describe_coverage, ensure_default_schema
    from storage.models import Corpus, Document, Project

    corpus = await session.get(Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}
    project = (
        await session.get(Project, corpus.project_id) if corpus.project_id else None
    )
    if project is None:
        return {"error": f"Corpus '{corpus_id}' has no project; no metadata schema exists."}
    schema = ensure_default_schema(project)
    meta_rows = (
        (await session.execute(
            _select(Document.meta).where(Document.corpus_id == corpus_id)
        ))
        .scalars()
        .all()
    )
    coverage = describe_coverage([m or {} for m in meta_rows], schema)
    fields = []
    for key, entry in coverage.get("fields", {}).items():
        fields.append({
            "key": key,
            "label_en": entry.get("label_en"),
            "label_ar": entry.get("label_ar"),
            "type": entry.get("type"),
            "coverage_pct": entry.get("pct"),
            "values_hidden": entry.get("values_hidden", False),
        })
    return {
        "corpus_id": corpus_id,
        "project_id": project.id,
        "project_name": project.name,
        "schema_version": schema.get("version"),
        "fields": fields,
        "custom_fields": [
            {"key": c.get("key"), "documents": c.get("documents")}
            for c in coverage.get("custom_fields", [])
        ],
        "total_documents": coverage.get("total_documents", 0),
        "note": (
            "coverage_pct is DATA COMPLETENESS — never compare groups built "
            "from a field with < 60% coverage without saying so."
        ),
    }


async def _get_metadata_distribution(session: AsyncSession, *, corpus_id: str, field: str) -> dict:
    """Value counts (+ per-value document/token sizes) for one metadata field,
    including the missing-value group under its exact '(uncategorised)'
    spelling (E1/F-impl-1)."""
    from storage.metadata import UNCATEGORISED

    result = await compute_group_frequency(
        session, corpus_id, field, unit="word", min_freq=1, limit=1
    )
    if not result.get("groups"):
        return {
            "corpus_id": corpus_id,
            "field": field,
            "values": [],
            "uncategorised": {"documents": 0, "tokens": 0},
            "note": "No documents carry this field — the corpus may be untagged.",
        }
    groups_meta = result.get("groups_meta") or {}
    values = []
    unc = None
    for g in result["groups"]:
        row = {
            "value": g["name"],
            "documents": g["documents"],
            "tokens": g["tokens"],
        }
        if g["name"] == UNCATEGORISED:
            unc = row
        else:
            values.append(row)
    return {
        "corpus_id": corpus_id,
        "field": field,
        "field_type": groups_meta.get("type"),
        "coverage_pct": groups_meta.get("coverage"),
        "total_documents": sum((unc or {}).get("documents", 0) for _ in [0]) + sum(v["documents"] for v in values),
        "values": values,
        "uncategorised": unc or {"documents": 0, "tokens": 0},
        "query": {"field": field, "unit": "word", "min_freq": 1},
        "note": (
            "Missing values are grouped under '(uncategorised)' — never "
            "dropped. Report group sizes (documents + tokens) with every "
            "proportion."
        ),
    }


async def _list_documents(
    session: AsyncSession, *, corpus_id: str, meta_filter: dict | None = None, limit: int = 20
) -> dict:
    """Documents with their metadata + token counts (grounded refs doc:<id>).
    ``meta_filter`` uses the SAME criteria language as subcorpora (D6)."""
    from sqlalchemy import func as _func
    from sqlalchemy import select as _select

    from storage.models import AnnotationVersion
    from storage.models import Corpus as _Corpus
    from storage.models import Document as _Document
    from storage.models import Token as _Token

    corpus = await session.get(_Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}
    doc_rows = (
        (await session.execute(
            _select(_Document.id, _Document.filename, _Document.meta)
            .where(_Document.corpus_id == corpus_id)
            .order_by(_Document.filename)
        ))
        .all()
    )
    if meta_filter:
        matched_ids = set(_match_meta_documents(meta_filter, doc_rows))
        doc_rows = [(d_id, fn, m) for d_id, fn, m in doc_rows if d_id in matched_ids]

    latest_version = (
        await session.execute(
            _select(AnnotationVersion).where(AnnotationVersion.corpus_id == corpus_id).order_by(AnnotationVersion.created_at.desc()).limit(1)
        )
    ).scalars().first()
    token_counts: dict[str, int] = {}
    if latest_version is not None:
        counts = (
            await session.execute(
                _select(_Token.document_id, _func.count(_Token.id))
                .where(_Token.version_id == latest_version.id)
                .group_by(_Token.document_id)
            )
        ).all()
        token_counts = {doc_id: n for doc_id, n in counts}

    total = len(doc_rows)
    documents = [
        {
            "ref": f"doc:{d_id}",
            "document_id": d_id,
            "filename": fn,
            "meta": m or {},
            "token_count": token_counts.get(d_id, 0),
        }
        for d_id, fn, m in doc_rows[: max(1, min(limit, 200))]
    ]
    return {
        "corpus_id": corpus_id,
        "meta_filter": meta_filter or {},
        "total_matching": total,
        "showing": len(documents),
        "documents": documents,
    }


async def _group_frequency(
    session: AsyncSession, *, corpus_id: str, meta_field: str, unit: str = "word",
    min_freq: int = 1, limit: int = 200, date_part: str | None = None,
    compare_term: str | None = None,
) -> dict:
    """Metadata pivot (E1) with the query echoed (ConcordanceResult.query
    pattern) so the model can state exactly what it is reporting.
    v2.0.13-rc1: ``compare_term`` adds the per-text rate comparison
    (Mann–Whitney/Kruskal–Wallis + effect size, Brezina & Meyerhoff 2014)."""
    result = await compute_group_frequency(
        session, corpus_id, meta_field, unit=unit, min_freq=min_freq,
        limit=limit, date_part=date_part,
    )
    if compare_term:
        from stats.service import compute_per_text_comparison

        result["per_text_comparison"] = await compute_per_text_comparison(
            session, corpus_id, meta_field, compare_term, unit=unit,
        )
        result["note_per_text"] = (
            "Pooled per-group frequencies are aggregate data; the "
            "per_text_comparison block (per-text rates, Mann–Whitney or "
            "Kruskal–Wallis + effect size) is the reliability check. Report "
            "both, and never rest a significance claim on pooled counts alone."
        )
    return {
        "query": {
            "meta_field": meta_field,
            "unit": unit,
            "min_freq": min_freq,
            "date_part": date_part,
            "compare_term": compare_term,
        },
        **result,
    }


async def _get_readability(session: AsyncSession, *, corpus_id: str) -> dict:
    """Corpus readability panel (Flesch for EN; LIX/RIX for every language),
    with plain-language interpretation rules attached (F-impl-4)."""
    from stats.service import compute_corpus_readability

    panel = await compute_corpus_readability(session, corpus_id)
    panel = dict(panel)
    panel["interpretation"] = (
        "Flesch Reading Ease (EN only): higher = EASIER. LIX and RIX (all "
        "languages): higher = HARDER. Report the per-document spread, not "
        "just the mean."
    )
    return panel


async def _learner_caf(session: AsyncSession, *, corpus_id: str, group_by: str = "none") -> dict:
    """The CAF battery (optionally grouped by the learner facet). The result
    carries formula citations — restate them, never reduce CAF to one score."""
    from learner.service import learner_caf_report

    if group_by not in ("none", "l1", "proficiency"):
        return {
            "error": "invalid_argument_value",
            "tool": "learner_caf",
            "argument": "group_by",
            "value": group_by,
            "allowed": ["none", "l1", "proficiency"],
            "question": "learner_caf: group_by must be one of none, l1, proficiency.",
        }
    report = await learner_caf_report(session, corpus_id, group_by=group_by)
    report = dict(report)
    report["note"] = (
        "Accuracy figures are heuristic proxies from seed rules — the notes "
        "field carries the formulas/citations; restate them and never reduce "
        "CAF to a single score."
    )
    return report


# --------------------------------------------------------------------------- #
# v2.0.13-rc1: the tools the assistant was still missing — Vector KWIC,
# collocation networks, document statistics, semantic (USAS) analysis, and
# the learner error/CIA surfaces (F-impl-1 additions from the rc review).
# --------------------------------------------------------------------------- #


async def _search_concordance_vector(
    session: AsyncSession, *, corpus_id: str, query: str,
    node: str | None = None, level: str = "word", window: int = 6,
    top_k: int = 20, model: str | None = None,
) -> dict:
    """Vector KWIC (semantic re-ranking / semantic search) over the corpus.
    Needs a running Ollama embedding model — a missing/unreachable model
    answers with the actionable error, never a fake result."""
    from semantic.vector_kwic import (
        EmbeddingModelError,
        EmbeddingModelTimeoutError,
        EmbeddingModelUnreachableError,
        vector_kwic,
    )

    provider = ProviderRegistry(get_settings()).get("ollama")
    try:
        r = await vector_kwic(
            session, corpus_id, query,
            provider=provider,
            node=(node or None) or None,
            level=level, window=window,
            top_k=max(1, min(top_k, 50)),
            model=model,
        )
    except EmbeddingModelUnreachableError as e:
        return {
            "error": "embedding_model_unreachable",
            "tool": "search_concordance_vector",
            "question": (
                f"Vector KWIC needs the Ollama embedding model ({e}). Start "
                f"Ollama / pull the model, or use search_concordance instead."
            ),
        }
    except (EmbeddingModelError, EmbeddingModelTimeoutError) as e:
        return {
            "error": "embedding_model_error",
            "tool": "search_concordance_vector",
            "question": f"Vector KWIC could not run: {e}. Use search_concordance instead.",
        }
    return {
        "mode": getattr(r, "mode", "vector"),
        "query": r.query,
        "model": getattr(r, "model", None),
        "total": r.total,
        "lines": [
            {
                "line_id": l.line_id,
                "document": l.document_filename,
                "left": l.left,
                "node": l.node,
                "right": l.right,
                "similarity": getattr(l, "similarity", None),
            }
            for l in r.lines
        ],
        "note": "Cite the line_id of any quoted line; similarity is a cosine, not a frequency.",
    }


async def _collocation_network(
    session: AsyncSession, *, corpus_id: str, node: str, level: str = "word",
    window: int = 5, min_freq: int = 3, top_n: int = 15,
) -> dict:
    """Local collocation network for a node word (graph of strongest
    collocates — the panel's Collocation network, computed fresh)."""
    from api.network import NetworkRequest, _collocation_network_impl

    req = NetworkRequest(
        node=node, level=level, window=window, min_freq=min_freq, top_n=max(1, min(top_n, 30)),
    )
    return await _collocation_network_impl(corpus_id, req, session)


async def _get_document_stats(session: AsyncSession, *, corpus_id: str, limit: int = 50) -> dict:
    """Per-document statistics table (tokens, types, sentences, TTR, LIX, RIX) —
    the per-text view behind every aggregate claim."""
    from stats.service import compute_document_stats

    rows = await compute_document_stats(session, corpus_id)
    return {
        "corpus_id": corpus_id,
        "document_count": len(rows),
        "items": rows[: max(1, min(limit, 200))],
        "note": (
            "Report the per-document SPREAD (min/median/max), not just corpus "
            "totals — aggregates hide between-text variation."
        ),
    }


async def _semantic_analysis(session: AsyncSession, *, corpus_id: str, limit: int = 20) -> dict:
    """USAS top-level semantic distribution (lexicon-based, experimental)."""
    from discourse.service import compute_semantic_analysis

    r = await compute_semantic_analysis(session, corpus_id, limit=limit)
    return {
        "total_tokens": r.total_tokens,
        "matched_tokens": r.matched_tokens,
        "unmatched_percent": r.unmatched_percent,
        "distribution": r.distribution[: max(1, min(limit, 24))],
        "tagset": r.tagset,
        "note": (
            "Lexicon-based USAS top-level lookup, NOT the licensed CLAWS/USAS "
            "tagger — report unmatched_percent alongside every claim."
        ),
    }


async def _learner_errors(
    session: AsyncSession, *, corpus_id: str, language: str | None = None, limit: int = 50,
) -> dict:
    """Rule-based error CANDIDATES (never confirmed errors) for learner corpora."""
    from learner.errors import detect_error_candidates
    from storage.models import Corpus as _Corpus

    corpus = await session.get(_Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}
    effective = language or corpus.language or "en"
    lang_lower = (effective or "en").lower()
    if lang_lower.startswith("ar"):
        effective = "ar"
    elif lang_lower.startswith("en"):
        effective = "en"
    try:
        result = await detect_error_candidates(session, corpus_id, language=effective, limit=limit)
    except ValueError as e:
        return {
            "error": "unsupported_language",
            "tool": "learner_errors",
            "question": (
                f"learner_errors: {e}. Error-candidate rules ship for English "
                f"and Arabic; other languages need their own rule set."
            ),
        }
    out = asdict(result)
    out["language"] = effective
    out["note"] = (
        "These are CANDIDATES from seed rules — a human (or human-confirmed "
        "LLM triage) must verify before any of them counts as an error."
    )
    return out


async def _learner_cia(
    session: AsyncSession, *, corpus_id: str,
    reference_corpus_id: str | None = None, reference_list: str | None = None,
    compare_corpus_id: str | None = None, min_freq: int = 5, limit: int = 50,
) -> dict:
    """Contrastive Interlanguage Analysis (Granger 1998): learner L2 vs a
    target-language reference (bundled list or corpus) and/or CAF deltas."""
    from learner.service import cia_compare

    try:
        return await cia_compare(
            session, corpus_id,
            reference_corpus_id=reference_corpus_id,
            reference_list=reference_list,
            compare_corpus_id=compare_corpus_id,
            min_freq=min_freq, limit=limit,
        )
    except ValueError as e:
        return {
            "error": "invalid_arguments",
            "tool": "learner_cia",
            "question": (
                f"learner_cia: {e}. Give a reference_corpus_id, a bundled "
                f"reference_list name, or a compare_corpus_id — the tool will "
                f"not pick a reference for you."
            ),
        }


async def _ocr_search(session: AsyncSession, *, image_set_id: str, query: str,
                      regex: bool = False, limit: int = 20) -> dict:
    """Concordance-style search over an image set's OCR text + captions."""
    from api.vision import ocr_search as _endpoint

    result = await _endpoint(
        iset_id=image_set_id, q=query, regex=regex,
        limit=max(1, min(limit, 50)), session=session,
    )
    result["note"] = (
        "OCR text contains recognition errors — treat low-frequency OCR terms "
        "as hypotheses and verify against these ocr_search lines before "
        "claiming anything."
    )
    return result


async def _ocr_frequency(session: AsyncSession, *, image_set_id: str,
                         stopwords: bool = True, min_len: int = 2, limit: int = 50) -> dict:
    """Frequency list over an image set's OCR text (surface forms)."""
    from api.vision import ocr_frequency as _endpoint

    result = await _endpoint(
        iset_id=image_set_id, stopwords=stopwords, min_len=min_len,
        limit=max(1, min(limit, 500)), session=session,
    )
    result["note"] = (
        "OCR errors distort frequencies (typos split counts) — treat the "
        "rankings as approximate and verify high-stakes claims with ocr_search."
    )
    return result


async def _ocr_keyness(session: AsyncSession, *, target_set_id: str,
                       reference_set_id: str, stopwords: bool = True,
                       min_freq: int = 2, limit: int = 60) -> dict:
    """Set-vs-set keyword comparison over OCR text (log-likelihood)."""
    from api.vision import ocr_keyness as _endpoint

    if not reference_set_id:
        return {
            "error": "missing_arguments",
            "tool": "ocr_keyness",
            "missing": ["reference_set_id"],
            "question": (
                "ocr_keyness compares TWO image sets. Which set is the "
                "reference? list_image_sets shows the ids."
            ),
        }
    result = await _endpoint(
        iset_id=target_set_id, other_iset_id=reference_set_id,
        stopwords=stopwords, min_freq=min_freq, limit=max(1, min(limit, 300)),
        session=session,
    )
    result["note"] = (
        "OCR errors distort keyness (typos inflate type counts) — verify "
        "top keywords with ocr_search before claiming."
    )
    return result


async def _list_subcorpora(session: AsyncSession, *, corpus_id: str) -> dict:
    """Saved subcorpus filters with their resolved document/token counts."""
    from sqlalchemy import func as _func
    from sqlalchemy import select as _select

    from storage.models import Corpus as _Corpus
    from storage.models import Document as _Document
    from storage.models import Subcorpus as _Subcorpus
    from storage.models import Token as _Token

    corpus = await session.get(_Corpus, corpus_id)
    if not corpus:
        return {"error": f"Corpus '{corpus_id}' not found."}
    subs = (
        (await session.execute(
            _select(_Subcorpus)
            .where(_Subcorpus.corpus_id == corpus_id)
            .order_by(_Subcorpus.created_at)
        ))
        .scalars()
        .all()
    )
    doc_rows = (
        (await session.execute(
            _select(_Document.id, _Document.meta).where(_Document.corpus_id == corpus_id)
        ))
        .all()
    )
    version_id = await _latest_version_id(session, corpus_id)
    token_counts: dict[str, int] = {}
    if version_id:
        counts = (
            await session.execute(
                _select(_Token.document_id, _func.count(_Token.id))
                .where(_Token.version_id == version_id)
                .group_by(_Token.document_id)
            )
        ).all()
        token_counts = {doc_id: n for doc_id, n in counts}

    items = []
    for sc in subs[:50]:
        criteria = sc.filter_criteria or {}
        if criteria.get("kind") == "cql":
            # CQL membership is token-level — resolve through the real
            # resolver (same guards as the HTTP surface).
            try:
                from api.corpora import resolve_subcorpus_document_ids

                ids = await resolve_subcorpus_document_ids(session, sc.id)
            except Exception:
                ids = []
        else:
            ids = _match_meta_documents(criteria, doc_rows)
        items.append({
            "id": sc.id,
            "name": sc.name,
            "criteria": criteria,
            "docs": len(ids),
            "tokens": sum(token_counts.get(d_id, 0) for d_id in ids),
        })
    return {
        "corpus_id": corpus_id,
        "subcorpus_count": len(subs),
        "subcorpora": items,
        "note": "CQL-defined subcorpora resolve at analysis time (re-annotation aware).",
    }


TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_concordance",
            "description": (
                "Search the corpus for a word, lemma, or POS tag and return KWIC concordance "
                "lines with stable line IDs. Cite the line_id in your answer. Use this whenever "
                "the user asks 'where does X appear' or 'find examples of X'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string", "description": "The active corpus ID"},
                    "query": {"type": "string", "description": "The search term (use * for wildcard)"},
                    "level": {"type": "string", "enum": ["word", "lemma", "pos"], "default": "word"},
                    "window": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
                    "subcorpus_id": {"type": "string", "description": "Optional saved subcorpus id (list_subcorpora shows them)"},
                },
                "required": ["corpus_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_cql",
            "description": (
                "Run a CQL-lite corpus query (token sequences with attributes, "
                "gaps, quantifiers, alternation) and return KWIC lines with "
                "stable line_ids. Cite the line_id in your answer. Use this "
                "instead of search_concordance when the user describes a "
                "PATTERN rather than a single word, e.g. [lemma=\"take\"] "
                "[]{0,3} \"risk\" or [pos=\"ADJ\"] \"dog\". Syntax: \"literal\" "
                "(wildcards * ?), [attr=\"value\"] over word/lemma/pos/xpos/rel/"
                "morph/root/pattern, [] any token, []{m,n} gap, (a|b) groups, "
                "? * + quantifiers, %c ignore case, %d fold diacritics, "
                "within sentence|document."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string", "description": "The active corpus ID"},
                    "query": {"type": "string", "description": 'CQL-lite pattern, e.g. [lemma="take"] []{0,3} "risk"'},
                    "window": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
                    "subcorpus_id": {"type": "string", "description": "Optional saved subcorpus id"},
                },
                "required": ["corpus_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_frequency",
            "description": (
                "Get frequency statistics (top items, total tokens/types, STTR) for a corpus. "
                "Use unit='word' for word frequencies, 'lemma' for lemmas, 'pos' for POS tags, 'root' or 'pattern' for the Arabic morph layer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "unit": {"type": "string", "enum": ["word", "lemma", "pos", "root", "pattern"], "default": "word"},
                    "limit": {"type": "integer", "default": 20},
                    "min_freq": {"type": "integer", "default": 1,
                                 "description": "Minimum frequency threshold (the panel's min_freq)"},
                    "include_punct": {"type": "boolean", "default": False,
                                      "description": "Count punctuation tokens (the panel's toggle)"},
                    "stopword_list_id": {"type": "string",
                                          "description": "Stopword list ('builtin:<lang>' or a saved list id)"},
                    "subcorpus_id": {"type": "string", "description": "Optional saved subcorpus id"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compute_collocations",
            "description": (
                "Compute collocation measures (MI, T-score, log-likelihood, Dice, LogDice, "
                "chi-square, Delta P) for a node word. Always report the window size alongside "
                "the measures (collocations without a stated window are not reproducible)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "node": {"type": "string", "description": "The node word"},
                    "level": {"type": "string", "enum": ["word", "lemma"], "default": "word",
                              "description": "word = surface forms (v2.0.9 default); lemma matches the analysis panel"},
                    "window": {"type": "integer", "default": 5},
                    "min_freq": {"type": "integer", "default": 3},
                    "span_left": {"type": "integer"},
                    "span_right": {"type": "integer"},
                    "pos_exclude": {"type": "array", "items": {"type": "string"}},
                    "stopword_list_id": {"type": "string"},
                    "normalize_arabic": {"type": "boolean"},
                    "subcorpus_id": {"type": "string", "description": "Optional saved subcorpus id"},
                },
                "required": ["corpus_id", "node"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compute_keyness",
            "description": (
                "Compare target vs reference corpus and return positive + negative keywords "
                "with both significance (log-likelihood, chi-square) and effect-size "
                "(Log Ratio, %DIFF, Simple Maths, Odds Ratio) measures. Always pair "
                "significance with effect size in your answer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target_corpus_id": {"type": "string"},
                    "reference_corpus_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 20},
                    "target_subcorpus_id": {"type": "string", "description": "Optional subcorpus scope for the TARGET side"},
                    "reference_subcorpus_id": {"type": "string", "description": "Optional subcorpus scope for the REFERENCE side"},
                    "reference_list": {"type": "string", "description": "Bundled reference frequency list name (alternative to reference_corpus_id)"},
                },
                # v2.0.13-rc1: reference_list (bundled list) is a valid alternative
                # to reference_corpus_id — only the target is always required.
                "required": ["target_corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_dispersion",
            "description": (
                "Compute dispersion statistics (Juilland's D, Gries' DP and DP-norm) for a "
                "term across the corpus's documents. Values closer to 1 (Juilland's D) or 0 "
                "(Gries' DP / DP-norm) mean more even distribution; always report DP-norm "
                "alongside DP when comparing corpora of different sizes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "term": {"type": "string"},
                    "level": {"type": "string", "enum": ["word", "lemma"], "default": "word"},
                    "subcorpus_id": {"type": "string", "description": "Optional saved subcorpus id"},
                },
                "required": ["corpus_id", "term"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ngrams",
            "description": (
                "Compute n-grams (2-10) with the frequency-and-range criterion (§8.8). "
                "Lexical bundles require BOTH a minimum frequency AND a minimum number "
                "of distinct documents - report both when summarizing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "n": {"type": "integer", "default": 2, "minimum": 2, "maximum": 10},
                    "min_freq": {"type": "integer", "default": 5},
                    "min_range": {"type": "integer", "default": 1, "description": "Min distinct documents"},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pos_analysis",
            "description": (
                "Get POS distribution + POS n-grams (§8.11). Use n=1 for distribution, "
                "n=2 for POS bigrams, etc. Useful for stylistic analysis."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "n": {"type": "integer", "default": 2, "minimum": 1, "maximum": 5},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grammar_query",
            "description": (
                "Run dependency-driven grammar pattern detectors (§8.12): passive_voice, "
                "modal, negation, relative_clause, complex_np, tense. Returns counts and "
                "example sentences with evidence IDs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "patterns": {
                        "type": "array",
                        "items": {"type": "string",
                                  "enum": ["passive_voice", "modal", "negation",
                                           "relative_clause", "complex_np", "tense"]},
                        "description": "Subset of: passive_voice, modal, negation, relative_clause, complex_np, tense. Default: all.",
                    },
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dependency_query",
            "description": (
                "Query dependency relations (§8.13): most common governor-dependent pairs "
                "for a given relation (nsubj, obj, iobj, obl, etc.). Useful for verb-valency "
                "and argument-structure analysis."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "relation": {"type": "string", "default": "nsubj",
                                 "enum": ["nsubj", "obj", "iobj", "obl", "amod", "nmod",
                                          "advmod", "acl", "aux", "aux:pass", "cop", "mark",
                                          "case", "cc", "conj", "xcomp", "ccomp",
                                          "compound", "det", "expl", "parataxis"],
                                 "description": "Universal Dependencies relation"},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discourse_analysis",
            "description": (
                "Detect Hyland's metadiscourse markers (§8.15): interactive (transitions, "
                "frame_markers, endophoric_markers, evidentials, code_glosses) + interactional "
                "(hedges, boosters, attitude_markers, self_mentions, engagement_markers). "
                "Always cite the taxonomy (Hyland 2005) in your answer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "taxonomy": {"type": "string",
                                 "enum": ["hyland2005", "hallidayhasan1976",
                                          "martinwhite2005", "usas"],
                                 "default": "hyland2005",
                                 "description": "Marker taxonomy (default Hyland 2005)"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "vocab_profile",
            "description": (
                "Profile vocabulary into frequency bands (K1, K2-K9, AWL, Off-list) - §8.10. "
                "Also reports rare words and academic words. Uses a starter AWL subset; "
                "Phase 3 swaps in a proper open frequency corpus."
            ),
            "parameters": {
                "type": "object",
                "properties": {"corpus_id": {"type": "string"}},
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sentiment",
            "description": (
                "Per-sentence sentiment analysis (§8.18). Returns positive/negative/neutral "
                "counts + average score (-1 to +1). Lexicon-based; Phase 3 swaps in VADER or "
                "a transformers model behind the same interface."
            ),
            "parameters": {
                "type": "object",
                "properties": {"corpus_id": {"type": "string"}},
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "metaphor_candidates",
            "description": (
                "Find metaphor candidates (§8.17) - verbs with abstract subjects. These are "
                "CANDIDATES ONLY. You (the LLM) triage them via MIPVU decision steps, and a "
                "HUMAN must verify before any candidate counts as a confirmed metaphor in "
                "export/statistics. This verification gate is load-bearing for validity."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arabic_morphology",
            "description": (
                "Analyze Arabic text morphologically (§8.21): tokenization + root "
                "extraction (الجذر) + pattern identification (الوزن) + lemma + POS + "
                "Buckwalter transliteration. Backend: CAMeL Tools (calima-msa-r13). "
                "Use this whenever the user asks about Arabic word structure, roots, "
                "or patterns."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Arabic text to analyze"},
                    "dialect": {
                        "type": "string", "enum": ["msa", "egy", "glf", "lev"], "default": "msa",
                        "description": "Dialect-specific morphology DB",
                    },
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arabic_dialect_id",
            "description": (
                "Identify the Arabic dialect of a text (§8.21): MSA, Egyptian, Gulf, "
                "or Levantine. Returns a probability distribution from the CAMeL "
                "DIDModel6 identifier (needs the dialectid-model6 data pack, "
                "provisioned via the in-app Arabic data installer)."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arabic_roots",
            "description": (
                "Extract triliteral roots (الجذر) and patterns (الوزن) from Arabic "
                "text. Useful for semantic-field analysis: all words sharing a root "
                "are semantically related (e.g. ك.ت.ب → كتاب، مكتبة، كاتب، يكتب)."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arabic_register",
            "description": (
                "Detect Arabic register: Classical (Quranic/Classical), MSA, or "
                "Dialectal. Useful for diachronic corpus analysis."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arabic_transliterate",
            "description": (
                "Transliterate Arabic text to Buckwalter encoding (Latin). Useful "
                "for researchers who can't read Arabic script but need to cite "
                "specific forms."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "visual_grammar",
            "description": (
                "Analyse an image against Kress & van Leeuwen's Visual Grammar (§9.10). "
                "Pass image_set_id (or image_id) and the engine loads the image's "
                "cached colour/composition/OCR analysis itself — you never need to "
                "supply vision objects. Returns claims across the 3 metafunctions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Analyse every analysed image in this set (list_image_sets shows them)"},
                    "image_id": {"type": "string", "description": "Analyse one image's cached analysis"},
                    "caption": {"type": "string", "description": "Optional co-occurring caption text"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "social_semiotic",
            "description": (
                "Social semiotic analysis (§9.11) - actors, processes, symbolic meaning, "
                "power, identity. Grounded in Kress & van Leeuwen's Social Semiotics."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Analyse every analysed image in this set"},
                    "image_id": {"type": "string", "description": "Analyse one image's cached analysis"},
                    "caption": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cda",
            "description": (
                "Critical Discourse Analysis (§9.12). Framework-selectable: "
                "fairclough, van_dijk, wodak, machin_mayr. Every claim is a "
                "framework-lensed hypothesis per §4 Principle 5."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Analyse every analysed image in this set"},
                    "image_id": {"type": "string", "description": "Analyse one image's cached analysis"},
                    "caption": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "persuasion",
            "description": (
                "Persuasion analysis (§9.13) - Aristotle's ethos/pathos/logos + "
                "Toulmin's argument structure. This is analysis of existing texts, "
                "not content generation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Analyse every analysed image in this set"},
                    "image_id": {"type": "string", "description": "Analyse one image's cached analysis"},
                    "caption": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "framing",
            "description": (
                "Framing analysis (§9.14) - Entman's 4 functions: problem definition, "
                "causal interpretation, moral evaluation, treatment recommendation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Analyse every analysed image in this set"},
                    "image_id": {"type": "string", "description": "Analyse one image's cached analysis"},
                    "caption": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ping",
            "description": "Health-check tool. Returns engine version + timestamp.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_image_sets",
            "description": (
                "List the image sets inside a corpus (id, name, image count). "
                "Use this first when the user asks about images or visual material - "
                "then feed an image_set_id into get_image_set_summary."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string", "description": "The active corpus ID"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_image_set_summary",
            "description": (
                "Aggregate CACHED vision analysis for one image set: how many images have "
                "vision-LM descriptions, recurring discourse themes by framework, the most "
                "common OCR words, and sample descriptions. No model is called. If coverage "
                "is zero, tell the user to run 'Analyse set' in the Vision view first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Image set ID from list_image_sets"},
                },
                "required": ["image_set_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_corpus_overview",
            "description": (
                "Cross-modal overview of a corpus in ONE call: text side (document count, "
                "token/type/sentence totals), vision side (image sets, image counts) AND the "
                "metadata side (schema field coverage, saved subcorpora, learner L1/proficiency). "
                "Use it to decide what to analyse next, or when the user asks what a corpus "
                "contains or wants text and images interpreted together. Call it FIRST when "
                "asked to compare or group by metadata."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string", "description": "The active corpus ID"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    # ------------------------------------------------------------- #
    # v2.0.13-rc1 (F-impl-1): metadata / learner / OCR / subcorpus
    # ------------------------------------------------------------- #
    {
        "type": "function",
        "function": {
            "name": "get_metadata_schema",
            "description": (
                "Get the project's metadata schema (typed fields, enum vocabularies, "
                "labels EN/AR) plus each field's coverage percentage. Call this first "
                "when the user asks what metadata exists or how complete the tagging is."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string", "description": "The active corpus ID"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_metadata_distribution",
            "description": (
                "Value counts for ONE metadata field (genre, register, year, l1, ...): "
                "per-value document and token sizes, missing values under '(uncategorised)', "
                "and field coverage. Call it BEFORE comparing groups so you can state group "
                "sizes and refuse comparisons built from sparse fields."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "field": {"type": "string", "description": "Metadata field key, e.g. genre"},
                },
                "required": ["corpus_id", "field"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_documents",
            "description": (
                "List documents with their metadata and token counts, optionally filtered by a "
                "meta_filter dict using the subcorpus criteria language (e.g. {\"genre\": "
                "\"news\"}, {\"genre_in\": [\"news\", \"blog\"]}, {\"year_exists\": true}, "
                "{\"year_min\": 2015}). Cite documents as doc:<id>."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "meta_filter": {"type": "object", "description": "Criteria matched against Document.meta"},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 200},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "group_frequency",
            "description": (
                "Frequency pivot grouped by a metadata field: per-group raw + per-million "
                "frequencies and group sizes. date_part='year'|'year_month' buckets a DATE "
                "field. Always report group sizes next to every proportion."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "meta_field": {"type": "string", "description": "Metadata field key, e.g. genre"},
                    "unit": {"type": "string", "enum": ["word", "lemma", "pos"], "default": "word"},
                    "min_freq": {"type": "integer", "default": 1},
                    "limit": {"type": "integer", "default": 200},
                    "date_part": {"type": "string", "enum": ["year", "year_month"], "description": "Bucket a date field by year or year-month"},
                    "compare_term": {"type": "string", "description": "Per-text rate comparison (Mann-Whitney/Kruskal-Wallis + effect size) for this term across the groups"},
                },
                "required": ["corpus_id", "meta_field"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_readability",
            "description": (
                "Corpus readability panel: Flesch Reading Ease + Flesch-Kincaid grade "
                "(ENGLISH ONLY), LIX and RIX (all languages), with per-document counts. "
                "Flesch: higher = easier. LIX/RIX: higher = harder. Report spread, not just means."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "learner_caf",
            "description": (
                "Learner-corpus CAF battery (Complexity, Accuracy, Fluency) over the latest "
                "annotation version, optionally grouped by the learner facet (l1 or "
                "proficiency). Accuracy is a heuristic proxy — the result carries formula "
                "citations; restate them and never reduce CAF to a single score."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "group_by": {"type": "string", "enum": ["none", "l1", "proficiency"], "default": "none"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_search",
            "description": (
                "Concordance-style search over an image set's OCR text and captions, with "
                "KWIC-style windows per image. OCR text contains recognition errors — verify "
                "low-frequency hits before claiming them."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Image set ID from list_image_sets"},
                    "query": {"type": "string"},
                    "regex": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 20, "maximum": 50},
                },
                "required": ["image_set_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_frequency",
            "description": (
                "Frequency list over an image set's OCR text (surface forms, shared EN/AR "
                "stopword lists). OCR errors distort frequencies (typos split counts) — "
                "treat rankings as approximate."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_set_id": {"type": "string", "description": "Image set ID from list_image_sets"},
                    "stopwords": {"type": "boolean", "default": True},
                    "min_len": {"type": "integer", "default": 2},
                    "limit": {"type": "integer", "default": 50, "maximum": 500},
                },
                "required": ["image_set_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_keyness",
            "description": (
                "Set-vs-set keyword comparison over OCR text (log-likelihood per term). Both "
                "sets must differ. Verify top keywords with ocr_search before claiming — OCR "
                "errors inflate type counts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target_set_id": {"type": "string", "description": "The target image set"},
                    "reference_set_id": {"type": "string", "description": "The comparison (reference) set"},
                    "stopwords": {"type": "boolean", "default": True},
                    "min_freq": {"type": "integer", "default": 2},
                    "limit": {"type": "integer", "default": 60, "maximum": 300},
                },
                "required": ["target_set_id", "reference_set_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_subcorpora",
            "description": (
                "List the corpus's saved subcorpus filters (id, name, criteria, resolved "
                "document and token counts). Use the returned ids as subcorpus_id arguments "
                "on frequency/concordance/collocations/dispersion/keyness tools."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                },
                "required": ["corpus_id"],
            },
        },
    },
    # ------------------------------------------------------------- #
    # v2.0.13-rc1: vector KWIC, network, document stats, semantic, learner
    # ------------------------------------------------------------- #
    {
        "type": "function",
        "function": {
            "name": "search_concordance_vector",
            "description": (
                "Vector KWIC: semantic re-ranking of KWIC candidates (Mode A, node set) or "
                "top-k sentences most similar to a research query (Mode B). Needs a running "
                "Ollama embedding model; a missing model answers with an actionable error — "
                "fall back to search_concordance. Cite line_ids; similarity is a cosine, NOT "
                "a frequency."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "query": {"type": "string", "description": "The semantic target / research query"},
                    "node": {"type": "string", "description": "Optional node word — Mode A when set"},
                    "level": {"type": "string", "enum": ["word", "lemma", "pos"], "default": "word"},
                    "window": {"type": "integer", "default": 6, "maximum": 20},
                    "top_k": {"type": "integer", "default": 20, "maximum": 50},
                },
                "required": ["corpus_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "collocation_network",
            "description": (
                "Build the local collocation network for a node word: the strongest collocates "
                "as a graph (same computation as the Collocations panel's network tab)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "node": {"type": "string"},
                    "level": {"type": "string", "enum": ["word", "lemma"], "default": "word"},
                    "window": {"type": "integer", "default": 5},
                    "min_freq": {"type": "integer", "default": 3},
                    "top_n": {"type": "integer", "default": 15, "maximum": 30},
                },
                "required": ["corpus_id", "node"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_document_stats",
            "description": (
                "Per-document statistics (tokens, types, sentences, TTR, LIX, RIX) — the "
                "per-text view. Report the SPREAD (min/median/max), not just corpus totals: "
                "aggregates hide between-text variation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 50, "maximum": 200},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "semantic_analysis",
            "description": (
                "USAS top-level semantic field distribution (lexicon-based, experimental). "
                "Report unmatched_percent alongside every claim — this is NOT the licensed "
                "CLAWS/USAS tagger."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 20, "maximum": 24},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "learner_errors",
            "description": (
                "Rule-based learner-error CANDIDATES (English + Arabic seed rules). Candidates "
                "only — a human must verify before anything counts as an error."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "language": {"type": "string", "description": "en | ar (default: corpus language)"},
                    "limit": {"type": "integer", "default": 50, "maximum": 200},
                },
                "required": ["corpus_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "learner_cia",
            "description": (
                "Contrastive Interlanguage Analysis (Granger 1998): learner L2 vs a "
                "target-language reference (a corpus id OR a bundled reference_list name) "
                "and/or CAF deltas vs another learner corpus. Give a reference — the tool "
                "will not pick one."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "corpus_id": {"type": "string"},
                    "reference_corpus_id": {"type": "string"},
                    "reference_list": {"type": "string", "description": "Bundled reference frequency list name"},
                    "compare_corpus_id": {"type": "string"},
                    "min_freq": {"type": "integer", "default": 5},
                    "limit": {"type": "integer", "default": 50},
                },
                "required": ["corpus_id"],
            },
        },
    },
]


# Maps tool name → implementation.
# - Async functions taking (session, **args) for corpus-backed tools
# - Sync functions taking (**args) for stateless tools (Arabic, ping)
TOOL_IMPLS = {
    # Phase 1 — corpus-backed
    "search_concordance": _search_concordance,
    "search_cql": _search_cql,
    "get_frequency": _get_frequency,
    "compute_collocations": _compute_collocations,
    "compute_keyness": _compute_keyness,
    "get_dispersion": _get_dispersion,
    # Phase 2 — corpus-backed
    "get_ngrams": _get_ngrams,
    "get_pos_analysis": _get_pos_analysis,
    "grammar_query": _grammar_query,
    "dependency_query": _dependency_query,
    "discourse_analysis": _discourse_analysis,
    "vocab_profile": _vocab_profile,
    "sentiment": _sentiment,
    "metaphor_candidates": _metaphor_candidates,
    # Phase 3 — Arabic (stateless, sync)
    "arabic_morphology": _arabic_morphology,
    "arabic_dialect_id": _arabic_dialect_id,
    "arabic_roots": _arabic_roots,
    "arabic_register": _arabic_register,
    "arabic_transliterate": _arabic_transliterate,
    # Phase 5 — multimodal discourse (stateless, sync — wraps engine functions)
    "visual_grammar": _visual_grammar,
    "social_semiotic": _social_semiotic,
    "cda": _cda,
    "persuasion": _persuasion,
    "framing": _framing,
    # v1.2.0 Lens round — vision / cross-modal (corpus-backed, async)
    "list_image_sets": _list_image_sets,
    "get_image_set_summary": _get_image_set_summary,
    "get_corpus_overview": _get_corpus_overview,
    # v2.0.13-rc1 — metadata, learner, OCR, subcorpus catalogue (F-impl-1)
    "get_metadata_schema": _get_metadata_schema,
    "get_metadata_distribution": _get_metadata_distribution,
    "list_documents": _list_documents,
    "group_frequency": _group_frequency,
    "get_readability": _get_readability,
    "learner_caf": _learner_caf,
    "ocr_search": _ocr_search,
    "ocr_frequency": _ocr_frequency,
    "ocr_keyness": _ocr_keyness,
    "list_subcorpora": _list_subcorpora,
    # v2.0.13-rc1 — the surfaces the assistant was still missing
    "search_concordance_vector": _search_concordance_vector,
    "collocation_network": _collocation_network,
    "get_document_stats": _get_document_stats,
    "semantic_analysis": _semantic_analysis,
    "learner_errors": _learner_errors,
    "learner_cia": _learner_cia,
    # Utility — stateless, sync
    "ping": lambda **_: {"ok": True, "engine": "corpusmind-engine", "ts": time.time()},
}

# Tools that don't need a DB session (stateless / sync)
_STATELESS_TOOLS = {
    "arabic_morphology", "arabic_dialect_id", "arabic_roots",
    "arabic_register", "arabic_transliterate", "ping",
    # v2.0.10 (Part 2): visual_grammar/social_semiotic/cda/persuasion/framing
    # left this set — they now take image_set_id/image_id and load the cached
    # analysis from the DB through a session, like the corpus-backed tools.
}

# v1.2.11 follow-up: the Arabic stateless tools share the SAME process-wide
# concurrency cap as the /arabic/* HTTP routes (one shared morphology DB,
# one CPU budget). A chat that asks for two Arabic tools while an analysis
# is running gets an immediate, clean ArabicBusyError instead of stacking
# another ~400MB DB load onto an already-busy machine.
_ARABIC_TOOLS = {
    "arabic_morphology", "arabic_dialect_id", "arabic_roots",
    "arabic_register", "arabic_transliterate",
}


async def execute_tool(name: str, args: dict) -> Any:
    """Execute a tool by name with the given args.

    Corpus-backed tools (Phase 1+2) are async and take an AsyncSession.
    Stateless tools (Phase 3 Arabic, ping) are sync and don't need a session.

    v1.2.14 (P2.4): every tool call is now wrapped in asyncio.wait_for
    with a 45-second budget (CORPUSMIND_AI_TOOL_TIMEOUT_S env-overridable).
    A slow tool — e.g. compute_collocations on a 100K-token corpus, or
    get_corpus_overview when the DB is cold — surfaces as a ToolTimeoutError
    that the assistant's tool loop records as a failed tool call
    ("Tool X timed out after 45s") instead of propagating the wait to the
    whole chat turn. Mirrors the v1.2.11 Arabic-tools pattern.
    """
    impl = TOOL_IMPLS.get(name)
    if impl is None:
        raise KeyError(f"Unknown tool: {name}")

    # v2.0.10 (Part 2): contract enforcement. Invalid enum values answer with
    # a readable error instead of silently falling back; a missing required
    # argument answers with a readable question instead of a raw TypeError.
    contract = TOOL_CONTRACTS.get(name)
    if contract is not None:
        for arg, allowed in contract.allowed.items():
            value = args.get(arg)
            if value is None:
                continue
            # v2.0.10 (Part 2, gold-gate fix): array-valued arguments
            # (grammar_query.patterns) are validated ELEMENT-WISE — the
            # scalar membership test rejected a valid ["passive_voice"] list
            # because a list is never a member of the allowed string tuple.
            if isinstance(value, (list, tuple)):
                bad = [v for v in value if v not in allowed]
                if bad:
                    return invalid_value_error(name, arg, bad, allowed)
            elif value not in allowed:
                return invalid_value_error(name, arg, value, allowed)

    # v1.2.14 (P2.4): per-tool deadline.
    _TOOL_TIMEOUT_S = float(os.environ.get("CORPUSMIND_AI_TOOL_TIMEOUT_S", "45"))

    async def _run() -> Any:
        try:
            return await _run_impl(impl, name, args)
        except TypeError as e:
            # v2.0.10 (Part 2): missing/unexpected arguments surface as a
            # readable question — never as a raw traceback the model cannot
            # answer with.
            import inspect as _inspect

            required = [
                pname
                for pname, p in _inspect.signature(impl).parameters.items()
                if pname != "session" and p.default is _inspect.Parameter.empty
                and p.kind in (_inspect.Parameter.POSITIONAL_OR_KEYWORD,
                               _inspect.Parameter.KEYWORD_ONLY)
            ]
            missing = [p for p in required if p not in args]
            question = (
                missing_args_question(name, missing)
                if missing
                else {"error": "invalid_arguments", "tool": name,
                      "question": f"Could not run {name}: {e}"}
            )
            log.warning("tool_invalid_args", tool=name, error=str(e))
            return question

    async def _run_impl(impl, name: str, args: dict) -> Any:
        if name in _STATELESS_TOOLS:
            # v1.2.11 (Arabic Tools hang fix): the Arabic stateless tools are
            # CPU-bound CAMeL calls. They used to run inline on the event loop,
            # freezing the whole engine for the duration (and forever when the
            # morphology data was missing). Async impls are awaited; sync impls
            # run in a worker thread so the loop never blocks.
            import inspect

            # v1.2.11 follow-up: Arabic tools honour the shared concurrency cap.
            # ArabicBusyError propagates to the assistant's tool loop, which
            # records it as a failed tool call (ok: False) the model can relay
            # to the user — the chat itself stays alive.
            if name in _ARABIC_TOOLS:
                if not gate.acquire():
                    log.warning("arabic_tool_busy", tool=name, cap=gate.cap)
                    raise ArabicBusyError()
                try:
                    if inspect.iscoroutinefunction(impl):
                        return await impl(**args)
                    return await asyncio.to_thread(impl, **args)
                finally:
                    gate.release()

            if inspect.iscoroutinefunction(impl):
                return await impl(**args)
            return await asyncio.to_thread(impl, **args)

        # Corpus-backed async tool — open a fresh session
        async with session_scope() as session:
            return await impl(session, **args)

    try:
        return await asyncio.wait_for(_run(), timeout=_TOOL_TIMEOUT_S)
    except TimeoutError as e:
        log.warning("tool_timeout", tool=name, timeout_s=_TOOL_TIMEOUT_S)
        raise ToolTimeoutError(name, _TOOL_TIMEOUT_S) from e


class ToolTimeoutError(Exception):
    """Raised when a tool call exceeds the per-tool budget.

    The assistant's tool loop catches this and surfaces it to the model as
    a failed tool call so the chat continues with an honest "Tool X timed
    out" message instead of an infinite spinner.
    """
    def __init__(self, tool: str, timeout_s: float):
        self.tool = tool
        self.timeout_s = timeout_s
        super().__init__(f"Tool '{tool}' timed out after {timeout_s:.0f}s")


def schemas_for_llm() -> list[dict]:
    """Return the JSON-schema list to pass to the model's `tools` parameter."""
    return TOOL_SCHEMAS


def list_tools() -> list[dict]:
    """Return a UI-facing summary of available tools."""
    return [{"name": s["function"]["name"], "description": s["function"]["description"]}
            for s in TOOL_SCHEMAS]
