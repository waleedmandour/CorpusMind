"""Analysis API routes: concordance, frequency, collocation, keyness, dispersion."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.corpora import resolve_subcorpus_document_ids
from api.wordlists import resolve_stopword_set
from stats.cql import (
    STUDENT_MATCH_LIMITS,
    CqlDeadlineExceededError,
    CqlSyntaxError,
    CqlTooExpensiveError,
    MatchLimits,
    search_concordance_cql,
)
from stats.service import (
    compute_collocations,
    compute_corpus_readability,
    compute_dispersion,
    compute_document_stats,
    compute_frequency,
    compute_group_frequency,
    compute_keyness,
    search_concordance,
)
from storage.models import Corpus
from storage.session import get_session

# Fix #8: Concurrency limiter for expensive analysis queries.
# Prevents a single user from exhausting RAM by issuing many concurrent
# collocation/keyness queries, each of which loads tokens into memory.
_analysis_semaphore = asyncio.Semaphore(4)

router = APIRouter()


# --------------------------------------------------------------------------- #
# Concordance (§8.4)
# --------------------------------------------------------------------------- #


class SortSpec(BaseModel):
    side: Literal["left", "right"] = "right"
    offset: int = Field(1, ge=1, le=3)


class ConcordanceRequest(BaseModel):
    query: str = Field(..., min_length=1)
    level: Literal["word", "lemma", "pos", "root", "pattern"] = "word"
    case_sensitive: bool = False
    regex: bool = False  # v1.0.1: Python-regex matching (word/lemma/pos)
    window: int = Field(5, ge=1, le=20)
    limit: int = Field(100, ge=1, le=1000)
    offset: int = Field(0, ge=0)
    subcorpus_id: str | None = None  # Issue 2: optional subcorpus restriction
    random_sample: int | None = Field(None, ge=1, le=10000)  # Issue 17
    sample_seed: int | None = None  # Issue 17: reproducible sampling
    sort: list[SortSpec] | None = None  # v1.0.1: KWIC sort (L1/R1/L2/R2…)
    normalize_arabic: bool = False  # v1.2.0 item 6: unify أإآ→ا, ة→ه, ى→ي + strip harakat
    # v1.2.11: language-appropriate normalization. When set, the corpus
    # language decides the normalizer (ar → arnorm, ur/fa → urnorm/fanorm,
    # hi → hinorm, en → lowercase); the legacy normalize_arabic flag keeps
    # its exact old behavior. zwnj applies to fa/ur matching only.
    normalize: bool | None = None
    zwnj: Literal["keep", "space", "strip"] = "keep"


@router.post("/corpora/{cid}/concordance")
async def concordance(cid: str, body: ConcordanceRequest, session: AsyncSession = Depends(get_session)) -> dict:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    try:
        result = await search_concordance(
            session, cid, body.query,
            level=body.level, case_sensitive=body.case_sensitive,
            regex=body.regex,
            window=body.window, limit=body.limit, offset=body.offset,
            document_ids=document_ids,
            random_sample=body.random_sample, sample_seed=body.sample_seed,
            sort=[s.model_dump() for s in body.sort] if body.sort else None,
            normalize_arabic=body.normalize_arabic,
            normalize=body.normalize,
            zwnj=body.zwnj,
        )
    except ValueError as exc:
        # v1.2.13-2: catastrophic regexes are rejected at validation time
        # (shared ReDoS screen) — surface as 422, not a 500.
        raise HTTPException(422, detail=str(exc)) from exc
    return {
        "lines": [asdict(l) for l in result.lines],
        "total": result.total,
        "query": result.query,
    }


class CqlRequest(BaseModel):
    """CQL-lite concordance request (Phase 1 — no schema change).

    Grammar and semantics are documented in stats/cql.py. The response shape
    is identical to POST /corpora/{cid}/concordance so clients render CQL
    results with the existing KWIC components.
    """

    query: str = Field(
        ...,
        min_length=1,
        description='CQL-lite query, e.g. [lemma="take"] []{0,3} "risk" within sentence',
    )
    window: int = Field(5, ge=1, le=20)
    limit: int = Field(100, ge=1, le=1000)
    offset: int = Field(0, ge=0)
    subcorpus_id: str | None = None
    random_sample: int | None = Field(None, ge=1, le=10000)
    sample_seed: int | None = None
    sort: list[SortSpec] | None = None
    normalize: bool | None = None       # v1.2.11: language-appropriate normalization
    normalize_arabic: bool = False      # v1.2.0: legacy Arabic folding
    zwnj: Literal["keep", "space", "strip"] = "keep"
    # v1.2.13-2: opt-in CQP compat — quoted values are anchored regexes.
    cqp_compat: bool = False


@router.post("/corpora/{cid}/concordance/cql")
async def concordance_cql(
    cid: str, body: CqlRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    """CQL-lite concordance: token-attribute sequences, gaps, alternation,
    quantifiers, and sentence/document scoping over the stored token stream.

    Invalid queries return 422 with a position-annotated syntax message.
    Queries exceeding the matcher work budget return 422 with an actionable
    message; queries exceeding the wall-clock deadline return 504. Matching
    runs in a worker thread, so the event loop (and /health) stays responsive
    during heavy queries. Students run under a stricter budget
    (STUDENT_MATCH_LIMITS) — the endpoint is on the student allowlist ONLY
    with these guards in place.
    """
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    # v1.2.13-2: role-aware budget. request.state.role is set by the auth
    # middleware for classroom-proxied requests; direct loopback (the
    # teacher's desktop app) has no role set and gets the teacher limits.
    limits: MatchLimits = MatchLimits()
    if getattr(request.state, "role", None) == "student":
        limits = STUDENT_MATCH_LIMITS
    try:
        result = await search_concordance_cql(
            session, cid, body.query,
            window=body.window, limit=body.limit, offset=body.offset,
            document_ids=document_ids,
            random_sample=body.random_sample, sample_seed=body.sample_seed,
            sort=[s.model_dump() for s in body.sort] if body.sort else None,
            normalize=body.normalize, normalize_arabic=body.normalize_arabic,
            zwnj=body.zwnj, limits=limits, cqp_compat=body.cqp_compat,
        )
    except CqlSyntaxError as exc:
        raise HTTPException(422, detail=f"Invalid CQL query: {exc}") from exc
    except CqlTooExpensiveError as exc:
        raise HTTPException(422, detail=f"CQL query too expensive: {exc}") from exc
    except CqlDeadlineExceededError as exc:
        raise HTTPException(504, detail=f"CQL query timed out: {exc}") from exc
    return {
        "lines": [asdict(l) for l in result.lines],
        "total": result.total,
        "query": result.query,
    }


# --------------------------------------------------------------------------- #
# Vector KWIC (v1.2.0, item 4) — semantic re-ranking with sentence embeddings
# Method: Anthony, L. (2025). "Concordancing with AI: Applications of word
# and sentence embeddings." Applied Corpus Linguistics 5(3), 100164.
# --------------------------------------------------------------------------- #


class VectorKwicRequest(BaseModel):
    """Vector KWIC request.

    Mode A (``node`` set): deterministic KWIC candidates for the node are
    re-ranked by cosine similarity between each line's context embedding and
    the ``query`` embedding. Mode B (``node`` empty): top-k corpus sentences
    most similar to ``query`` (bounded scan).
    """
    query: str = Field(..., min_length=1, description="The research query / semantic target")
    node: str | None = Field(None, description="Optional node word - Mode A when set, Mode B when empty")
    level: Literal["word", "lemma", "pos"] = "word"
    regex: bool = False
    case_sensitive: bool = False
    window: int = Field(6, ge=1, le=20)
    top_k: int = Field(50, ge=1, le=500)
    min_similarity: float = Field(0.0, ge=-1.0, le=1.0)
    normalize_arabic: bool = False
    model: str | None = Field(None, description="Embedding model; chain: request → settings → bge-m3")
    subcorpus_id: str | None = None
    # v1.2.13-2 (CQL consumer): pre-filter Mode A candidates with a CQL
    # pattern instead of a single node word (node ignored when set).
    cql_query: str | None = None
    cqp_compat: bool = False


@router.post("/corpora/{cid}/concordance/vector")
async def concordance_vector(cid: str, body: VectorKwicRequest, request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    from semantic.vector_kwic import (
        EmbeddingModelError,
        EmbeddingModelTimeoutError,
        EmbeddingModelUnreachableError,
        resolve_embed_model,
        vector_kwic,
    )

    # Resolve the embedding provider up front so a cold Ollama fails loudly.
    try:
        provider = request.app.state.providers.get("ollama")
    except Exception as e:
        raise HTTPException(503, f"Ollama provider unavailable: {e}") from e

    # Cheap pre-flight so a missing model returns the actionable 409 BEFORE
    # any long-running scan (model chain: request → setting → bge-m3).
    # v1.2.2: compare canonical names — Ollama registers an untagged pull as
    # 'bge-m3:latest' while the model chain resolves to bare 'bge-m3'. This
    # API-layer copy of the pre-flight was missed by the v1.2.1 fix (only
    # semantic/vector_kwic.py and the Settings list were canonicalized), so
    # Vector KWIC kept returning 409 even right after a successful pull.
    embed_model = resolve_embed_model(body.model)
    try:
        installed = await provider.list_models()
    except Exception:
        installed = None
    if installed is not None:
        from ai.providers import canonical_model_name

        installed_canon = {canonical_model_name(m) for m in installed}
        if canonical_model_name(embed_model) not in installed_canon:
            raise HTTPException(
                409,
                detail={
                    "error": "embedding_model_missing",
                    "model": embed_model,
                    "hint": f"Run: ollama pull {embed_model}",
                    "note": "Vector KWIC embeds lines with a local sentence-embedding model. "
                            "bge-m3 is recommended (multilingual, strong Arabic).",
                    "settings_url": "/settings",
                },
            )

    try:
        r = await vector_kwic(
            session, cid, body.query,
            provider=provider,
            node=body.node, level=body.level, regex=body.regex,
            case_sensitive=body.case_sensitive,
            window=body.window, top_k=body.top_k,
            min_similarity=body.min_similarity,
            normalize_arabic=body.normalize_arabic,
            model=body.model,
            document_ids=document_ids,
            cql_query=body.cql_query, cqp_compat=body.cqp_compat,
        )
    except EmbeddingModelUnreachableError as e:
        # v1.2.5: Ollama dropped/refused the connection (crash, restart, or
        # down) — the model IS installed (the /api/tags pre-flight passed).
        # MUST precede the EmbeddingModelError handler: this error subclasses
        # it, and a 409 "run ollama pull" would be wrong advice.
        raise HTTPException(
            502,
            detail={
                "error": "embedding_unreachable",
                "model": e.model,
                "hint": "Ollama dropped or refused the connection - it may have "
                        "crashed, restarted, or is not running. Start (or restart) "
                        "Ollama, press “Warm up model” in the Vector KWIC panel, "
                        "then run the search again. The model is installed; no "
                        "pull is needed.",
                "note": e.detail,
                "settings_url": "/settings",
            },
        ) from e
    except EmbeddingModelError as e:
        raise HTTPException(
            409,
            detail={
                "error": "embedding_model_missing",
                "model": e.model,
                "hint": f"Run: ollama pull {e.model}",
                "note": e.detail,
                "settings_url": "/settings",
            },
        ) from e
    except EmbeddingModelTimeoutError as e:
        # v1.2.3: timeouts are NOT "model missing" — the model passed the
        # pre-flight and the embed call itself timed out (almost always the
        # cold first load paging ~1.2 GB into RAM, or an overloaded host).
        # Answer 503 embedding_timeout with a warm-up hint instead of the
        # misleading 409 "run ollama pull" (v1.2.2 misclassification).
        raise HTTPException(
            503,
            detail={
                "error": "embedding_timeout",
                "model": e.model,
                "hint": "The embedding model did not respond in time. Two common "
                        "causes: (1) the first call after Ollama starts must load "
                        "the model into memory (1-2 minutes) - press “Warm up "
                        "model” in the Vector KWIC panel first; once warm, it "
                        "stays resident. (2) On a CPU-only host a large search "
                        "can outlast the timeout even when the model is warm - "
                        "search a rarer word or narrow the filters to embed "
                        "fewer lines, or raise CORPUSMIND_EMBED_TIMEOUT_S.",
                "note": e.detail,
                "warmup_cmd": (
                    "curl http://localhost:11434/api/embed "
                    f"-d '{{\"model\":\"{e.model}\",\"input\":[\"warmup\"]}}'"
                ),
                "settings_url": "/settings",
            },
        ) from e
    return {
        "lines": r.lines,
        "total": r.total,
        "scanned": r.scanned,
        "mode": r.mode,
        "model": r.model,
        "query": r.query,
        "note": r.note,
        # v1.2.8 (review #4): per-phase latency profile (embed vs search).
        "timing": r.timing,
    }


# --------------------------------------------------------------------------- #
# Frequency (§8.5)
# --------------------------------------------------------------------------- #


class FrequencyRequest(BaseModel):
    unit: Literal["word", "lemma", "pos", "root", "pattern"] = "word"
    min_freq: int = Field(1, ge=1)
    limit: int = Field(1000, ge=1, le=10000)
    include_punct: bool = False
    subcorpus_id: str | None = None  # Issue 2: optional subcorpus restriction
    stopword_list_id: str | None = None  # v1.0.1: optional stopword filter
    normalize_arabic: bool = False  # v1.2.0 item 6
    normalize: bool | None = None   # v1.2.11: language-appropriate normalization
    zwnj: Literal["keep", "space", "strip"] = "keep"  # v1.2.11: fa/ur ZWNJ mode
    # v1.2.13-2 (CQL consumer, deliberate on the already-allowlisted route):
    # when set, frequency is computed over the CQL match node (unit becomes
    # word|lemma|pos of each match's first token).
    cql_query: str | None = None


@router.post("/corpora/{cid}/frequency")
async def frequency(cid: str, body: FrequencyRequest, session: AsyncSession = Depends(get_session)) -> dict:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    stopword_set = await resolve_stopword_set(session, body.stopword_list_id)
    if body.cql_query:
        # v1.2.13-2: frequency over the CQL match node (same row shape).
        from stats.cql_stats import compute_cql_frequency

        try:
            return await compute_cql_frequency(
                session, cid, body.cql_query,
                unit=body.unit if body.unit in ("word", "lemma", "pos") else "word",
                min_freq=body.min_freq, limit=body.limit,
                document_ids=document_ids,
                normalize=body.normalize, normalize_arabic=body.normalize_arabic,
                zwnj=body.zwnj,
            )
        except (CqlSyntaxError, CqlTooExpensiveError) as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        except CqlDeadlineExceededError as exc:
            raise HTTPException(504, detail=str(exc)) from exc
    r = await compute_frequency(
        session, cid,
        unit=body.unit, min_freq=body.min_freq, limit=body.limit, include_punct=body.include_punct,
        document_ids=document_ids,
        stopword_set=stopword_set,
        normalize_arabic=body.normalize_arabic,
        normalize=body.normalize,
        zwnj=body.zwnj,
    )
    return asdict(r)


# --------------------------------------------------------------------------- #
# Collocation (§8.6)
# --------------------------------------------------------------------------- #


class CollocationRequest(BaseModel):
    node: str = Field(..., min_length=1)
    level: Literal["word", "lemma"] = "word"
    window: int = Field(5, ge=1, le=20)
    span_left: int | None = Field(None, ge=0, le=20)   # v1.0.1: asymmetric span
    span_right: int | None = Field(None, ge=0, le=20)  # v1.0.1: asymmetric span
    min_freq: int = Field(3, ge=1)
    measures: list[str] | None = None
    limit: int = Field(100, ge=1, le=1000)
    subcorpus_id: str | None = None  # Issue 2: optional subcorpus restriction
    pos_include: list[str] | None = None   # v1.0.1: collocate UPOS whitelist (prefix match)
    pos_exclude: list[str] | None = None   # v1.0.1: collocate UPOS blacklist (prefix match)
    stopword_list_id: str | None = None    # v1.0.1: optional stopword filter
    normalize_arabic: bool = False         # v1.2.0 item 6
    normalize: bool | None = None          # v1.2.11: language-appropriate normalization
    zwnj: Literal["keep", "space", "strip"] = "keep"  # v1.2.11: fa/ur ZWNJ mode
    # v1.2.13-2 (CQL consumer, deliberate on the already-allowlisted route):
    # when set, the node is the CQL match span (and `node` is ignored).
    cql_query: str | None = None


@router.post("/corpora/{cid}/collocations")
async def collocations(cid: str, body: CollocationRequest, session: AsyncSession = Depends(get_session)) -> dict:
    # Fix #8: Limit concurrent expensive queries to prevent RAM exhaustion
    async with _analysis_semaphore:
        if not await session.get(Corpus, cid):
            raise HTTPException(404, "Corpus not found")
        document_ids = (
            await resolve_subcorpus_document_ids(session, body.subcorpus_id)
            if body.subcorpus_id
            else None
        )
        stopword_set = await resolve_stopword_set(session, body.stopword_list_id)
        if body.cql_query:
            # v1.2.13-2: collocations of the CQL match span (same measures).
            from stats.cql_stats import compute_cql_collocations

            try:
                return await compute_cql_collocations(
                    session, cid, body.cql_query,
                    window=body.window, min_freq=body.min_freq,
                    measures=body.measures, limit=body.limit,
                    document_ids=document_ids,
                    normalize=body.normalize, normalize_arabic=body.normalize_arabic,
                    zwnj=body.zwnj,
                )
            except (CqlSyntaxError, CqlTooExpensiveError) as exc:
                raise HTTPException(422, detail=str(exc)) from exc
            except CqlDeadlineExceededError as exc:
                raise HTTPException(504, detail=str(exc)) from exc
        r = await compute_collocations(
            session, cid, body.node,
            level=body.level, window=body.window,
            span_left=body.span_left, span_right=body.span_right,
            min_freq=body.min_freq,
            measures=body.measures, limit=body.limit,
            document_ids=document_ids,
            pos_include=body.pos_include, pos_exclude=body.pos_exclude,
            stopword_set=stopword_set,
            normalize_arabic=body.normalize_arabic,
            normalize=body.normalize,
            zwnj=body.zwnj,
        )
        return asdict(r)


# --------------------------------------------------------------------------- #
# Keyness (§8.7)
# --------------------------------------------------------------------------- #


class KeynessRequest(BaseModel):
    reference_corpus_id: str
    min_freq: int = Field(5, ge=1)
    measures: list[str] | None = None
    limit: int = Field(100, ge=1, le=1000)
    subcorpus_id: str | None = None  # Issue 2: optional subcorpus restriction on the TARGET corpus
    # v2.0.13-rc1 (E2/E3): optional subcorpus restriction on the REFERENCE
    # side too — register-matched comparisons within/across corpora.
    reference_subcorpus_id: str | None = None
    stopword_list_id: str | None = None  # v1.0.1: optional stopword filter
    normalize_arabic: bool = False  # v1.2.0 item 6
    normalize: bool | None = None   # v1.2.11: language-appropriate normalization
    zwnj: Literal["keep", "space", "strip"] = "keep"  # v1.2.11: fa/ur ZWNJ mode


async def _comparison_size(
    session: AsyncSession, corpus_id: str, document_ids: list[str] | None
) -> int:
    """Document count for one comparison side (restricted or whole corpus)."""
    if document_ids is not None:
        return len(set(document_ids))
    return (await session.execute(_select_doc_count(corpus_id))).scalar() or 0


def _select_doc_count(corpus_id: str):
    from sqlalchemy import func as _func
    from sqlalchemy import select as _select

    from storage.models import Document as _Document

    return _select(_func.count(_Document.id)).where(_Document.corpus_id == corpus_id)


@router.post("/corpora/{cid}/keyness")
async def keyness(cid: str, body: KeynessRequest, session: AsyncSession = Depends(get_session)) -> dict:
    # Fix #8: Limit concurrent expensive queries
    async with _analysis_semaphore:
        if not await session.get(Corpus, cid):
            raise HTTPException(404, "Target corpus not found")
        if not await session.get(Corpus, body.reference_corpus_id):
            raise HTTPException(404, "Reference corpus not found")
        target_document_ids = (
            await resolve_subcorpus_document_ids(session, body.subcorpus_id)
            if body.subcorpus_id
            else None
        )
        reference_document_ids = (
            await resolve_subcorpus_document_ids(session, body.reference_subcorpus_id)
            if body.reference_subcorpus_id
            else None
        )
        try:
            r = await compute_keyness(
                session, cid, body.reference_corpus_id,
                min_freq=body.min_freq, measures=body.measures, limit=body.limit,
                target_document_ids=target_document_ids,
                reference_document_ids=reference_document_ids,
                stopword_set=await resolve_stopword_set(session, body.stopword_list_id),
                normalize_arabic=body.normalize_arabic,
                normalize=body.normalize,
                zwnj=body.zwnj,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        result = asdict(r)
        # v2.0.13-rc1 (E2): balanced-comparison guard — sizes + instability
        # warning attached to every keyness response (statistics unchanged).
        from stats.service import build_comparison_meta

        result["comparison_meta"] = build_comparison_meta(
            target_docs=await _comparison_size(session, cid, target_document_ids),
            target_tokens=result.get("N1") or 0,
            reference_docs=await _comparison_size(
                session, body.reference_corpus_id, reference_document_ids
            ),
            reference_tokens=result.get("N2") or 0,
        )
        return result


# --------------------------------------------------------------------------- #
# Dispersion (§8.9)
# --------------------------------------------------------------------------- #


class DispersionRequest(BaseModel):
    term: str = Field(..., min_length=1)
    level: Literal["word", "lemma"] = "word"
    # v1.2.13-2 (CQL consumer, deliberate on the already-allowlisted route):
    # when set, dispersion counts the CQL match spans per document and
    # `term`/`level` are ignored (term echoes the query for the UI).
    cql_query: str | None = None
    # v2.0.13-rc1: subcorpus scoping — parts are the subcorpus's documents.
    # Filters for real (compute_dispersion supports document_ids); an unknown
    # id answers 404 from the resolver, never a silent whole-corpus result.
    subcorpus_id: str | None = None


@router.post("/corpora/{cid}/dispersion")
async def dispersion(cid: str, body: DispersionRequest, session: AsyncSession = Depends(get_session)) -> dict:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    if body.cql_query:
        from stats.cql_stats import compute_cql_dispersion

        try:
            r = await compute_cql_dispersion(
                session, cid, body.cql_query,
                normalize_arabic=False,
                document_ids=document_ids,
            )
        except (CqlSyntaxError, CqlTooExpensiveError) as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        except CqlDeadlineExceededError as exc:
            raise HTTPException(504, detail=str(exc)) from exc
        return asdict(r)
    r = await compute_dispersion(session, cid, body.term, level=body.level,
                                 document_ids=document_ids)
    return asdict(r)


# --------------------------------------------------------------------------- #
# v1.0.1 — Document statistics, readability, metadata-group pivot
# --------------------------------------------------------------------------- #


@router.get("/corpora/{cid}/documents/stats")
async def document_stats(cid: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Per-document statistics: tokens, types, sentences, TTR, LIX, RIX."""
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    rows = await compute_document_stats(session, cid)
    return {"items": rows}


@router.get("/corpora/{cid}/readability")
async def readability(cid: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Corpus-level readability panel (Flesch for EN; LIX/RIX for all)."""
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    return await compute_corpus_readability(session, cid)


class GroupFrequencyRequest(BaseModel):
    meta_field: str = Field(..., min_length=1, max_length=64)
    unit: Literal["word", "lemma", "pos"] = "word"
    min_freq: int = Field(1, ge=1)
    limit: int = Field(200, ge=1, le=2000)
    subcorpus_id: str | None = None
    stopword_list_id: str | None = None
    # v2.0.13-rc1 (E1): optional date bucketing for DATE-typed fields.
    date_part: Literal["year", "year_month"] | None = None
    # v2.0.13-rc1: per-text rate comparison (Brezina & Meyerhoff 2014) for ONE
    # term across the groups — Mann–Whitney U / Kruskal–Wallis + effect size.
    compare_term: str | None = Field(None, min_length=1, max_length=128)


@router.post("/corpora/{cid}/groups/frequency")
async def group_frequency(cid: str, body: GroupFrequencyRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """Frequency pivot grouped by a metadata variable (genre, year, …)."""
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    stopword_set = await resolve_stopword_set(session, body.stopword_list_id)
    result = await compute_group_frequency(
        session, cid, body.meta_field,
        unit=body.unit, min_freq=body.min_freq, limit=body.limit,
        document_ids=document_ids, stopword_set=stopword_set,
        date_part=body.date_part,
    )
    # v2.0.13-rc1: the pooled pivot stays, but a per-text comparison of ONE term
    # rides alongside so group claims never rest on pooled counts alone.
    if body.compare_term:
        from stats.service import compute_per_text_comparison

        result["per_text_comparison"] = await compute_per_text_comparison(
            session, cid, body.meta_field, body.compare_term,
            unit=body.unit, document_ids=document_ids,
        )
    return result


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (E3): keyness over metadata groups — the register-aware
# comparison the metadata layer exists for (storage/models.py's stated
# purpose for genre/register).
# --------------------------------------------------------------------------- #


class KeynessMetaGroupsRequest(BaseModel):
    field: str = Field(..., min_length=1, max_length=64)
    group_a: str = Field(..., min_length=1, max_length=128)
    group_b: str | None = None  # null → the REST OF THE CORPUS is the reference
    min_freq: int = Field(5, ge=1)
    limit: int = Field(100, ge=1, le=1000)
    stopword_list_id: str | None = None
    # v2.0.13-rc1: per-text confirmation for one term. Default: the strongest
    # positive keyword (so a pooled keyness claim can be checked against
    # between-text variation without a second request).
    compare_term: str | None = Field(None, min_length=1, max_length=128)
    compare_auto: bool = True


@router.post("/corpora/{cid}/keyness/meta-groups")
async def keyness_meta_groups(
    cid: str, body: KeynessMetaGroupsRequest, session: AsyncSession = Depends(get_session)
) -> dict:
    """Keyness between two metadata-matched groups of ONE corpus (v2.0.13-rc1
    E3): ``group_a`` vs ``group_b`` over ``field`` — ``group_b=null`` compares
    against the rest of the corpus. Both scopes are resolved from
    ``Document.meta`` with the same exact-value matching subcorpora use, then
    delegated to the standard keyness computation (statistics unchanged),
    with ``comparison_meta`` attached (E2 guard)."""
    async with _analysis_semaphore:
        if not await session.get(Corpus, cid):
            raise HTTPException(404, "Corpus not found")
        if body.group_b is not None and body.group_a == body.group_b:
            raise HTTPException(422, "group_a and group_b must differ")

        from sqlalchemy import select as _select

        from storage.models import Document as _Document

        doc_rows = (
            await session.execute(
                _select(_Document.id, _Document.meta).where(_Document.corpus_id == cid)
            )
        ).all()
        a_ids = [d_id for d_id, m in doc_rows if (m or {}).get(body.field) is not None and str((m or {}).get(body.field)) == body.group_a]
        if body.group_b is not None:
            b_ids = [d_id for d_id, m in doc_rows if (m or {}).get(body.field) is not None and str((m or {}).get(body.field)) == body.group_b]
        else:
            b_ids = [d_id for d_id, _m in doc_rows if d_id not in set(a_ids)]
        if not a_ids:
            raise HTTPException(422, f"No documents carry {body.field}={body.group_a!r}")
        if not b_ids:
            raise HTTPException(422, "The reference group resolved to zero documents")

        stopword_set = await resolve_stopword_set(session, body.stopword_list_id)
        try:
            r = await compute_keyness(
                session, cid, cid,
                min_freq=body.min_freq, limit=body.limit,
                target_document_ids=a_ids,
                reference_document_ids=b_ids,
                stopword_set=stopword_set,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        result = asdict(r)
        from stats.service import build_comparison_meta

        result["comparison_meta"] = build_comparison_meta(
            target_docs=len(set(a_ids)),
            target_tokens=result.get("N1") or 0,
            reference_docs=len(set(b_ids)),
            reference_tokens=result.get("N2") or 0,
        )
        result["field"] = body.field
        result["group_a"] = {"value": body.group_a, "document_ids": a_ids}
        result["group_b"] = {
            "value": body.group_b,
            "document_ids": b_ids,
            "rest_of_corpus": body.group_b is None,
        }
        # v2.0.13-rc1: per-text rate comparison (Brezina & Meyerhoff 2014) —
        # the pooled keyness stays, but the strongest keyword (or the caller's
        # term) is cross-checked with per-text Mann–Whitney + effect size.
        compare_term = body.compare_term
        if compare_term is None and body.compare_auto:
            positives = result.get("positive_keywords") or []
            if positives and isinstance(positives[0], dict):
                compare_term = str(positives[0].get("term") or "") or None
        if compare_term:
            from stats.service import compute_per_text_comparison

            doc_group_map = {}
            for d_id, m in doc_rows:
                value = (m or {}).get(body.field)
                doc_group_map[d_id] = str(value) if value not in (None, "") else "(uncategorised)"
            result["per_text_comparison"] = await compute_per_text_comparison(
                session, cid, body.field, compare_term,
                document_ids=None, doc_groups=doc_group_map,
            )
        return result
