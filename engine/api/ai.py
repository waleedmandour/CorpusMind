"""AI Assistant endpoints — grounded chat (§11)."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ai import Assistant
from ai.providers import ModelProvider
from ai.tools import list_tools
from app.logging import get_logger
from storage.models import Conversation, Corpus
from storage.session import get_session

log = get_logger(__name__)
router = APIRouter()

# v1.2.14 (P2.3): overall wall-clock deadline for a chat turn. The
# assistant chains up to 4 LLM calls + 3 tool calls (45s each via P2.4);
# the deadline returns a 504 with an actionable message instead of an
# indefinite "Thinking…" spinner. Env-overridable for classroom deployments.
# v2.0.14-rc5: 180 → 420. The old 180 s predated the rc4 context-window
# work: with the window resolved from the user's RAM (8k-16k) a CPU-only
# Windows box legitimately spends 60-120 s prefilling ONE grounded call,
# so two calls could not fit under 180 s and the deadline cancelled turns
# that were going to succeed. 420 s = cold model load (~120 s worst) +
# two grounded calls at the local read timeout (120 s each) + tool time,
# with headroom. On GPU machines nothing changes (calls return in
# seconds; the deadline is only a cap).
_CHAT_TIMEOUT_S = float(os.environ.get("CORPUSMIND_CHAT_TIMEOUT_S", "420"))

# v2.0.14-rc6: SSE heartbeat cadence. During a long CPU prefill the turn
# produces NO events for up to the local read timeout (120 s); a quiet
# keep-alive event proves the connection is alive to proxies, Tauri's
# webview fetch and the user.
_STREAM_HEARTBEAT_S = 15.0


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    provider: str = Field("ollama")
    model: str | None = Field(None)
    conversation_id: str | None = Field(None)
    corpus_id: str | None = Field(None)
    context: str | None = Field(None, description="v1.2.0: short UI context, prepended to the system prompt")
    # v2.0.8 (B1/B4): the analysis panel's current node and settings —
    # optional; absent (= None) keeps the previous behaviour.
    node: str | None = Field(None, description="the node word currently in the analysis panel")
    analysis_params: dict[str, Any] | None = Field(None, description="panel settings: level/window/span_left/span_right/min_freq/stopword_list_id/pos_exclude/normalize_arabic")
    # v2.0.10 (Part 3): the analysis panels' transient context —
    # {"feature": "dispersion", "corpus_id": ..., "params": {...}}. Never
    # persisted; used only to fill tool arguments the contract allows from
    # the panel, and dropped when the corpus or panel changes.
    panel_context: dict[str, Any] | None = Field(None, description="transient analysis-panel context: feature/corpus_id/params")


class ChatResponse(BaseModel):
    conversation_id: str
    # Issue 5 fix: DB id of the persisted assistant turn — the frontend needs
    # it to call POST /research/turns/{turn_id}/verify (Accept/Reject/Edit).
    turn_id: int | None = None
    content: str
    grounded: bool
    tool_calls: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    elapsed_ms: int
    provider: str
    model: str
    # Confidence layer (deterministic interpretation)
    confidence: float = 1.0
    confidence_reasoning: str = ""
    needs_validation: bool = False
    mcqs: list[dict[str, Any]] = []
    # v1.2.14-8 (r8, P0-2): honest enrichment flags. partial=True means the
    # overall deadline fired AFTER the answer was persisted and recovered
    # here instead of a bare 504; confidence_assessed=False means the
    # confidence layer did not run to completion (skipped for local
    # providers by default, capped out, or cut by the deadline).
    partial: bool = False
    confidence_assessed: bool = False


@router.post("/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> ChatResponse | JSONResponse:
    # v2.0.14-rc6: the provider/student/model preflight is shared with the
    # SSE twin below — one source of truth for provider resolution, the
    # student-model redirect, auto-selection and the health gate.
    provider = await _prepare_chat_provider(req, request)

    # CRITICAL GREENLET FIX: Don't pass the request's session to answer().
    # The answer() method calls execute_tool() which opens its own session_scope()
    # — a second session on the same async engine. When two async sessions
    # coexist in the same event loop, SQLAlchemy's greenlet machinery throws
    # "greenlet_spawn has not been called; can't call await_only() here".
    # Fix: answer() uses its OWN session_scope() for ALL database operations.
    # The request session is only used to create the conversation row, then
    # committed and closed before answer() is called.
    # Issue 8: use selectinload for the conversation lookup too — the
    # api/ai.py chat endpoint still used session.get() which lazy-loads
    # turns and triggers the greenlet error on the next line.
    convo = None
    if req.conversation_id:
        stmt = (
            select(Conversation)
            .options(selectinload(Conversation.turns))
            .where(Conversation.id == req.conversation_id)
        )
        result = await session.execute(stmt)
        convo = result.scalar_one_or_none()
    if convo is None:
        convo = Conversation(provider=req.provider, model=req.model or "")
        session.add(convo)
        await session.flush()
    convo_id = convo.id
    # Commit the request session so it's fully done before answer() opens its own.
    await session.commit()

    assistant = Assistant(
        provider, model=req.model, corpus_id=req.corpus_id,
        node=req.node, analysis_params=req.analysis_params,
        panel_context=req.panel_context,
    )
    # v1.2.14-8 (r8, P0-2): deadline-recovery payload. answer() fills this
    # right after persisting the turn; the dict is shared by reference so it
    # survives the wait_for cancellation below.
    progress: dict[str, Any] = {}
    try:
        # v1.2.14 (P2.3): overall deadline for the chat turn. The
        # assistant chains up to 4 LLM calls + 3 tool calls; without
        # this cap a cold Ollama 7B + slow tool produced a 5-10 min
        # "Thinking…" with no recovery short of a page reload.
        # r8 (P0-2): the turn is persisted BEFORE the optional confidence
        # layer runs, and the layer has its own short cap — so this
        # deadline now only ever fires while the MODEL is still working,
        # and a completed answer is recovered below instead of discarded.
        try:
            turn = await asyncio.wait_for(
                assistant.answer(convo_id, req.message, context=req.context, progress=progress),
                timeout=_CHAT_TIMEOUT_S,
            )
        except TimeoutError:
            log.warning("chat_timeout", conversation_id=convo_id,
                         timeout_s=_CHAT_TIMEOUT_S,
                         recovered=bool(progress.get("turn_id") is not None))
            # v1.2.9 audit: failed classroom chats are recorded too (anonymously).
            _student_audit(request, question=req.message,
                           error=f"chat_timeout_{_CHAT_TIMEOUT_S:.0f}s",
                           model=req.model or "")
            if progress.get("turn_id") is not None:
                # r8 P0-2: the answer was fully generated and persisted —
                # return it (flagged partial) instead of throwing it away.
                return ChatResponse(
                    turn_id=progress.get("turn_id"),
                    conversation_id=convo_id,
                    content=progress.get("content", ""),
                    grounded=bool(progress.get("grounded")),
                    tool_calls=progress.get("tool_calls", []),
                    evidence=progress.get("evidence", []),
                    elapsed_ms=progress.get("elapsed_ms", 0),
                    provider=req.provider,
                    model=req.model or str(getattr(provider, "default_model", "")),
                    confidence=1.0,
                    confidence_reasoning="",
                    needs_validation=False,
                    mcqs=[],
                    partial=True,
                    confidence_assessed=False,
                )
            return JSONResponse(
                status_code=504,
                content={
                    "detail": (
                        f"Assistant turn exceeded the {_CHAT_TIMEOUT_S:.0f}s deadline. "
                        "Retry with a simpler query, fewer tool calls, or "
                        "switch to a smaller model. If this happens often, "
                        "set CORPUSMIND_CHAT_TIMEOUT_S to raise the budget."
                    ),
                    "error": "chat_timeout",
                    "timeout_s": _CHAT_TIMEOUT_S,
                },
            )
    except Exception as e:
        error_msg = str(e)
        log.error("chat_failed", error=error_msg)
        # v1.2.9 audit: failed classroom chats are recorded too (anonymously).
        _student_audit(request, question=req.message, error=error_msg, model=req.model or "")
        if "connection refused" in error_msg.lower() or "connect" in error_msg.lower():
            raise HTTPException(
                status_code=502,
                detail="Could not connect to the AI model. Please make sure "
                "Ollama or LM Studio is running and a model is loaded.",
            ) from e
        # v2.0.14-rc4: the turn was already shrunk (top rows, older turns,
        # panel block) before this point — a residual context-overflow error
        # means even the trimmed prompt does not fit, so the advice must be
        # concrete (new conversation / bigger-context model / env override)
        # instead of the raw server body.
        if "context length" in error_msg.lower() or "prompt is longer" in error_msg.lower():
            raise HTTPException(
                status_code=502,
                detail="The assistant turn is still larger than the model's context "
                "window even after automatic trimming. Start a NEW conversation, or "
                "switch to a model with a larger context (Settings > Model Providers). "
                "Power users: raise CORPUSMIND_OLLAMA_NUM_CTX (the context window is "
                "otherwise auto-tuned to this machine's RAM).",
                headers={"X-Error-Class": "context_overflow"},
            ) from e
        else:
            raise HTTPException(status_code=502, detail=f"Model call failed: {error_msg}") from e

    # v1.2.9 Student Mode audit: record the exact question the student sent
    # to the local LM and the full response it produced (anonymously — the
    # alias mapping lives in process memory only; see app/classroom_audit.py).
    _student_audit(
        request,
        question=req.message,
        response=turn.content,
        model=req.model or "",
        elapsed_ms=turn.elapsed_ms,
        grounded=turn.grounded,
        turn_id=turn.turn_id,
    )

    return ChatResponse(
        turn_id=turn.turn_id,
        conversation_id=convo_id,
        content=turn.content,
        grounded=turn.grounded,
        tool_calls=turn.tool_calls,
        evidence=[{"kind": e.kind, "ref": e.ref, "snippet": e.snippet} for e in turn.evidence],
        elapsed_ms=turn.elapsed_ms,
        provider=req.provider,
        model=req.model or str(getattr(provider, "default_model", "")),
        confidence=turn.confidence,
        confidence_reasoning=turn.confidence_reasoning,
        needs_validation=turn.needs_validation,
        mcqs=turn.mcqs,
        partial=False,
        confidence_assessed=turn.confidence_assessed,
    )


async def _prepare_chat_provider(req: ChatRequest, request: Request) -> ModelProvider:
    """Shared /chat + /chat/stream preflight (v2.0.14-rc6).

    Resolves the provider, applies the Student-Mode model redirect,
    auto-selects a model, health-gates the provider and 422s when nothing
    usable is found — exactly as the pre-rc6 /chat body did, now with one
    source of truth for both endpoints. Mutates req.model / req.provider.
    """
    try:
        provider = request.app.state.providers.get(req.provider)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Provider error: {e}") from e

    if provider is None:
        raise HTTPException(
            status_code=400,
            detail=f"AI provider '{req.provider}' is not available. "
            f"Make sure Ollama or LM Studio is running, or configure a cloud provider in Settings.",
        )

    # v1.2.9 Student Mode: classroom chats run on the small classroom model
    # the teacher picked in Settings — never on whatever large model the
    # teacher uses for solo research (and a student cannot name a bigger
    # one; the override wins over any req.model). The classroom model lives
    # in Ollama, so a student request pointed at another provider is
    # redirected to the Ollama provider.
    sm = getattr(request.app.state, "server_mode", None)
    if (
        sm is not None
        and getattr(request.state, "role", "") == "student"
        and sm.config.student_model
        and req.model != sm.config.student_model
    ):
        req.model = sm.config.student_model
        if req.provider != "ollama":
            req.provider = "ollama"
            try:
                provider = request.app.state.providers.get("ollama")
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Provider error: {e}") from e

    # If no model is specified, auto-detect one. v1.2.0: prefer a model
    # with the 'tools' capability (OllamaProvider.pick_default_model) —
    # the first model in /api/tags is often an embedding model, which made
    # every grounded turn fail with a 400.
    if not req.model:
        try:
            if hasattr(provider, "pick_default_model"):
                req.model = await provider.pick_default_model()
            else:
                available_models = await provider.list_models()
                req.model = available_models[0] if available_models else None
            if req.model:
                log.info("auto_selected_model", model=req.model, provider=req.provider)
        except Exception as e:
            log.warning("auto_select_model_failed", error=str(e))

    # Check if the provider is healthy before attempting the chat
    try:
        is_healthy = await provider.health()
    except Exception:
        is_healthy = False
    if not is_healthy:
        provider_name = getattr(provider, "name", req.provider)
        if provider_name == "ollama":
            raise HTTPException(
                status_code=503,
                detail="Ollama is not running or no model is loaded. "
                "Please start Ollama and pull a model (e.g. llama3.2:3b) "
                "via Settings > Model Providers > Download models.",
            )
        elif provider_name == "lmstudio":
            raise HTTPException(
                status_code=503,
                detail="LM Studio is not running or no model is loaded. "
                "Please start LM Studio and enable the local server "
                "(Developer > Start Local Server).",
            )
        else:
            raise HTTPException(
                status_code=503,
                detail=f"The {provider_name} provider is not available. "
                f"Please check Settings > Model Providers.",
            )

    # v1.2.14-8 (r8, P0-3a): auto-selection found nothing usable. Answer
    # with an actionable 4xx instead of letting the request die later as a
    # bare 502 against whatever the server does with a missing model.
    if not req.model:
        if req.provider == "lmstudio":
            raise HTTPException(
                status_code=422,
                detail="No chat model found in LM Studio — it is serving only "
                "embedding/rerank models, or none are loaded. Load a chat "
                "model in LM Studio (Developer → Load Model), then try again.",
            )
        raise HTTPException(
            status_code=422,
            detail=f"No model is available on the '{req.provider}' provider. "
            "Pick a model in Settings > Model Providers and try again.",
        )
    return cast(ModelProvider, provider)


def _student_audit(request: Request, **kwargs: Any) -> None:
    """v1.2.9 classroom audit, factorised (rc6): record the exact question /
    response the student exchanged with the local LM (anonymously — the
    alias mapping lives in process memory only; see app/classroom_audit.py).
    The audit must never break a lesson."""
    sm = getattr(request.app.state, "server_mode", None)
    if sm is None or getattr(request.state, "role", "") != "student":
        return
    try:
        sm.log_chat(request, **kwargs)
    except Exception:
        pass


@router.post("/chat/stream")
async def chat_stream(
    req: ChatRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> StreamingResponse:
    """SSE twin of POST /chat (v2.0.14-rc6) — show the words as they arrive,
    the behavior users know from every other LM platform.

    On a CPU-only Windows box a grounded turn spends 40-150 s prefilling
    and 1-4 min decoding; the JSON endpoint could only show a static
    "Thinking…" for all of it. This endpoint runs the SAME turn — same
    Assistant.answer(), same deadline, same persistence, same audit — with
    progressive events so the user watches the answer being written.

    Wire format: one JSON object per ``data:`` line, blank line between
    events (text/event-stream). Event types:

    - ``stage``        : {"type":"stage","stage":"planning"|"grounding"|"writing"}
    - ``tool``         : {"type":"tool","name":"…"} — one per tool execution
    - ``stream_start`` : the answer stream (re)starts — clients reset their draft
    - ``delta``        : {"type":"delta","text":"…"} — answer tokens as they decode
    - ``final``        : {"type":"final","payload":{…}} — EXACTLY the POST /chat body
    - ``error``        : {"type":"error","status":…,"detail":"…"}
    - ``ping``         : keep-alive while the model prefills (nothing else flows)

    The overall deadline (CORPUSMIND_CHAT_TIMEOUT_S) still caps the turn:
    a deadline hit AFTER persistence delivers the recovered answer as
    ``final`` with ``partial:true`` — identical to POST /chat.
    """
    provider = await _prepare_chat_provider(req, request)

    convo = None
    if req.conversation_id:
        stmt = (
            select(Conversation)
            .options(selectinload(Conversation.turns))
            .where(Conversation.id == req.conversation_id)
        )
        result = await session.execute(stmt)
        convo = result.scalar_one_or_none()
    if convo is None:
        convo = Conversation(provider=req.provider, model=req.model or "")
        session.add(convo)
        await session.flush()
    convo_id = convo.id
    await session.commit()

    assistant = Assistant(
        provider, model=req.model, corpus_id=req.corpus_id,
        node=req.node, analysis_params=req.analysis_params,
        panel_context=req.panel_context,
    )
    progress: dict[str, Any] = {}

    def _final_payload(partial: bool) -> dict[str, Any]:
        return ChatResponse(
            turn_id=progress.get("turn_id"),
            conversation_id=convo_id,
            content=progress.get("content", ""),
            grounded=bool(progress.get("grounded")),
            tool_calls=progress.get("tool_calls", []),
            evidence=progress.get("evidence", []),
            elapsed_ms=progress.get("elapsed_ms", 0),
            provider=req.provider,
            model=req.model or str(getattr(provider, "default_model", "")),
            confidence=1.0,
            confidence_reasoning="",
            needs_validation=False,
            mcqs=[],
            partial=partial,
            confidence_assessed=False,
        ).model_dump()

    async def event_gen() -> AsyncIterator[str]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        _DONE = object()

        async def run() -> None:
            try:
                turn = await asyncio.wait_for(
                    assistant.answer(
                        convo_id, req.message, context=req.context,
                        progress=progress, emit=queue.put,
                    ),
                    timeout=_CHAT_TIMEOUT_S,
                )
                _student_audit(
                    request,
                    question=req.message,
                    response=turn.content,
                    model=req.model or "",
                    elapsed_ms=turn.elapsed_ms,
                    grounded=turn.grounded,
                    turn_id=turn.turn_id,
                )
                await queue.put({
                    "type": "final",
                    "payload": ChatResponse(
                        turn_id=turn.turn_id,
                        conversation_id=convo_id,
                        content=turn.content,
                        grounded=turn.grounded,
                        tool_calls=turn.tool_calls,
                        evidence=[
                            {"kind": e.kind, "ref": e.ref, "snippet": e.snippet}
                            for e in turn.evidence
                        ],
                        elapsed_ms=turn.elapsed_ms,
                        provider=req.provider,
                        model=req.model or str(getattr(provider, "default_model", "")),
                        confidence=turn.confidence,
                        confidence_reasoning=turn.confidence_reasoning,
                        needs_validation=turn.needs_validation,
                        mcqs=turn.mcqs,
                        partial=False,
                        confidence_assessed=turn.confidence_assessed,
                    ).model_dump(),
                })
            except TimeoutError:
                log.warning("chat_stream_timeout", conversation_id=convo_id,
                            timeout_s=_CHAT_TIMEOUT_S,
                            recovered=bool(progress.get("turn_id") is not None))
                _student_audit(request, question=req.message,
                               error=f"chat_timeout_{_CHAT_TIMEOUT_S:.0f}s",
                               model=req.model or "")
                if progress.get("turn_id") is not None:
                    # r8 P0-2: the answer was fully generated and persisted —
                    # deliver it (flagged partial) instead of throwing it away.
                    await queue.put({"type": "final", "payload": _final_payload(partial=True)})
                else:
                    await queue.put({
                        "type": "error",
                        "status": 504,
                        "detail": (
                            f"Assistant turn exceeded the {_CHAT_TIMEOUT_S:.0f}s deadline. "
                            "Retry with a simpler query, fewer tool calls, or "
                            "switch to a smaller model. If this happens often, "
                            "set CORPUSMIND_CHAT_TIMEOUT_S to raise the budget."
                        ),
                    })
            except Exception as e:
                error_msg = str(e)
                log.error("chat_stream_failed", error=error_msg)
                _student_audit(request, question=req.message, error=error_msg, model=req.model or "")
                # Same error classes as POST /chat — same advice, delivered
                # as an event the client renders inside the conversation.
                low = error_msg.lower()
                if "connection refused" in low or "connect" in low:
                    await queue.put({
                        "type": "error", "status": 502,
                        "detail": "Could not connect to the AI model. Please make sure "
                        "Ollama or LM Studio is running and a model is loaded.",
                    })
                elif "context length" in low or "prompt is longer" in low:
                    await queue.put({
                        "type": "error", "status": 502,
                        "error_class": "context_overflow",
                        "detail": "The assistant turn is still larger than the model's context "
                        "window even after automatic trimming. Start a NEW conversation, or "
                        "switch to a model with a larger context (Settings > Model Providers). "
                        "Power users: raise CORPUSMIND_OLLAMA_NUM_CTX (the context window is "
                        "otherwise auto-tuned to this machine's RAM).",
                    })
                else:
                    await queue.put({
                        "type": "error", "status": 502,
                        "detail": f"Model call failed: {error_msg}",
                    })
            finally:
                await queue.put(_DONE)

        runner = asyncio.create_task(run())

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(_STREAM_HEARTBEAT_S)
                await queue.put({"type": "ping"})

        hb = asyncio.create_task(heartbeat())
        try:
            while True:
                evt = await queue.get()
                if evt is _DONE:
                    break
                yield f"data: {json.dumps(evt, ensure_ascii=False, default=str)}\n\n"
        finally:
            hb.cancel()
            # Client disconnected mid-turn: stop the model work too (the
            # JSON endpoint gets the same effect via the request deadline).
            if not runner.done():
                runner.cancel()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations")
async def list_conversations(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    stmt = (
        select(Conversation)
        .options(selectinload(Conversation.turns))
        .order_by(Conversation.updated_at.desc())
        .limit(50)
    )
    convos = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": c.id,
            "provider": c.provider,
            "model": c.model,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
            "turn_count": len(c.turns),
        }
        for c in convos
    ]


@router.get("/conversations/{cid}")
async def get_conversation(cid: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    stmt = (
        select(Conversation).options(selectinload(Conversation.turns)).where(Conversation.id == cid)
    )
    result = await session.execute(stmt)
    convo = result.scalar_one_or_none()
    if not convo:
        raise HTTPException(404, "Conversation not found")
    return {
        "id": convo.id,
        "provider": convo.provider,
        "model": convo.model,
        "created_at": convo.created_at.isoformat(),
        "updated_at": convo.updated_at.isoformat(),
        "turns": [
            {
                # Issue 5 fix: expose the persisted turn id so clients can
                # cross-reference turns for verification after page reloads.
                "id": t.id,
                "idx": t.idx,
                "role": t.role,
                "content": t.content,
                "grounded": t.grounded,
                "tool_calls": t.tool_calls,
                "evidence": t.evidence,
                "elapsed_ms": t.elapsed_ms,
            }
            for t in convo.turns
        ],
    }


@router.get("/tools")
async def tools() -> dict[str, Any]:
    return {"tools": list_tools()}


@router.delete("/conversations/{cid}")
async def delete_conversation(cid: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    convo = await session.get(Conversation, cid)
    if not convo:
        raise HTTPException(404, "Conversation not found")
    await session.delete(convo)
    return {"deleted": cid}


# --------------------------------------------------------------------------- #
# Issue 2: Query suggestions (pre-fabricated + dynamic)
# --------------------------------------------------------------------------- #


class DynamicSuggestionsRequest(BaseModel):
    provider: str = Field("ollama")
    model: str | None = Field(None)
    corpus_id: str | None = Field(None)
    # v1.2.11: widened to accept ur/hi/fa. Prefabricated suggestions fall back
    # to Arabic labels for these languages (honest degradation); dynamic LLM
    # suggestions are generated in the requested language.
    language: str = Field("en", pattern="^(en|ar|ur|hi|fa)$")
    recent_analysis: dict[str, Any] | None = Field(
        None,
        description="Optional: the user's most recent analysis result, for context-aware suggestions",
    )


@router.get("/query-suggestions")
async def get_query_suggestions(
    language: str = Query("en", pattern="^(en|ar|ur|hi|fa)$"),
    corpus_id: str | None = Query(None),
    shell: str = Query("main", pattern="^(main|lens)$"),
) -> dict[str, Any]:
    """Return the pre-fabricated query catalogue, always visible in the UI.

    Each suggestion has ``available`` set based on whether the user's
    current state (corpus loaded, reference installed) satisfies the
    suggestion's requirements. The UI uses this to grey out unavailable
    suggestions instead of hiding them — so the user always sees the
    full range of what CorpusMind can do.

    v1.0.9: ``shell=lens`` prepends the vision-oriented catalogue so the
    Assistant in CorpusMind Lens suggests image-set / OCR / cross-modal
    questions instead of text-only ones.
    """
    from ai.query_suggestions import has_reference_for_language, list_prefabricated

    suggestions: list[dict[str, Any]] = []
    if shell == "lens":
        from ai.query_suggestions import list_vision_prefabricated
        suggestions.extend(list_vision_prefabricated(language=language))
    suggestions.extend(list_prefabricated(language=language))

    # Determine availability flags.
    has_corpus = bool(corpus_id)
    # We need to know the corpus's language to check reference availability.
    # If no corpus is loaded, treat reference availability as False so the
    # UI greys out keyness suggestions.
    ref_available = False
    if corpus_id:
        try:
            c = await session_get_corpus(corpus_id)
            if c is not None:
                ref_available = has_reference_for_language(c.language or "en")
        except Exception:
            pass
    else:
        # No corpus loaded — but the user might still want to see what
        # references are available. Check English (the default).
        ref_available = has_reference_for_language("en")

    for s in suggestions:
        s["available"] = True
        if s["requires_corpus"] and not has_corpus:
            s["available"] = False
            s["unavailable_reason"] = "Requires an active corpus"
        elif s["requires_reference"] and not ref_available:
            s["available"] = False
            s["unavailable_reason"] = "Requires an installed reference corpus for this language"

    return {"suggestions": suggestions, "has_corpus": has_corpus, "ref_available": ref_available}


@router.post("/query-suggestions/dynamic")
async def get_dynamic_suggestions(
    req: DynamicSuggestionsRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Generate LLM-powered follow-up research questions.

    Returns a merged list: pre-fabricated first (always), then dynamic.
    The dynamic part is empty when no corpus is loaded, no LLM is
    available, or the LLM returns unparseable output. The UI should
    treat this as "no dynamic suggestions available" rather than an error.
    """
    from ai.query_suggestions import (
        generate_dynamic_queries,
        list_prefabricated,
    )

    # Pre-fabricated (always present)
    out = list_prefabricated(language=req.language)

    # Dynamic (best-effort)
    dynamic: list[dict[str, Any]] = []
    try:
        provider = request.app.state.providers.get(req.provider)
        if provider is not None:
            # Auto-select first model if none specified.
            model = req.model
            if not model:
                try:
                    models = await provider.list_models()
                    if models:
                        model = models[0]
                except Exception:
                    pass
            if model:
                suggestions = await generate_dynamic_queries(
                    session,
                    corpus_id=req.corpus_id,
                    provider=provider,
                    model=model,
                    recent_analysis=req.recent_analysis,
                    language=req.language,
                )
                for s in suggestions:
                    dynamic.append(
                        {
                            "id": f"dyn_{abs(hash(s.query)) % 100000}",
                            "category": s.category,
                            "label": s.query[:80] + ("…" if len(s.query) > 80 else ""),
                            "query": s.query,
                            "rationale": s.rationale,
                            "requires_corpus": True,
                            "requires_reference": False,
                            "available": True,
                            "source": "dynamic",
                        }
                    )
    except Exception as e:
        log.warning("dynamic_suggestions_endpoint_failed", error=str(e))

    return {
        "suggestions": out + dynamic,
        "dynamic_count": len(dynamic),
        "provider_requested": req.provider,
        "model_used": req.model,
    }


# Helper for the query-suggestions endpoint — avoids a circular import
# by getting a fresh session only when needed.
async def session_get_corpus(corpus_id: str) -> Corpus | None:
    from storage.models import Corpus
    from storage.session import session_scope

    async with session_scope() as s:
        return await s.get(Corpus, corpus_id)
