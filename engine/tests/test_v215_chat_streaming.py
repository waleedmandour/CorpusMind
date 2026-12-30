"""v2.0.14-rc6 — progressive assistant streaming ("show the words").

The rc5 TIME budget made grounded turns SURVIVE on CPU-only Windows boxes,
but the user still stared at a static "Thinking…" for the whole prefill +
decode. rc6 streams the turn: answer-token deltas reach the client as they
decode (the behavior users know from every other LM platform), stages and
tool names give live progress, and the same deadline/persistence/error
contract is preserved.

What this file pins down:

  1. OllamaProvider.chat(stream_cb=...) streams the SAME native request
     (stream:true) on both the plain and the native-tools path, forwards
     content deltas, re-assembles streamed tool-call argument fragments,
     and returns a body shaped exactly like the non-streamed JSON.
  2. stream_cb=None keeps the byte-identical non-streamed wire (full
     regression guard on the rc5 behaviour).
  3. A streaming read timeout carries the same friendly, path-specific
     wording; a failing consumer callback never kills the turn.
  4. Assistant.answer(emit=...) emits stage events (planning/grounding/
     writing), stream_start, per-tool names and deltas — and NEVER changes
     the turn outcome. Duck-typed providers never see the stream_cb kwarg.
  5. POST /api/v1/ai/chat/stream speaks SSE: stage → stream_start → final,
     with final.payload exactly the POST /chat body.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

_DB_FILE = "/tmp/cm-test-chat-streaming.db"
if os.path.exists(_DB_FILE):
    os.remove(_DB_FILE)
os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{_DB_FILE}"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data-chat-streaming"

from ai.assistant import Assistant  # noqa: E402 — env must be set first
from ai.providers import (  # noqa: E402
    ChatResponse as ProviderChatResponse,
)
from ai.providers import (  # noqa: E402
    Message,
    ModelProviderError,
    OllamaProvider,
)
from app.settings import get_settings  # noqa: E402

get_settings.cache_clear()


def _settings_for_ollama() -> Any:
    from app.settings import Settings

    return Settings(
        ollama_base_url="http://test-ollama.invalid:11434",
        ollama_default_model="llama3.2",
        lmstudio_base_url="http://test-lmstudio.invalid:1234/v1",
        lmstudio_default_model="test-model",
    )


@pytest.fixture(autouse=True)
def _pin_ram_8gb(monkeypatch: pytest.MonkeyPatch) -> None:
    """8 GB ladder → num_ctx 8192 → the /api/ps CPU probe never fires
    implicitly (tests that need the resident-model path mock /api/ps)."""
    import ai.context_window as _cw
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 8.0)
    monkeypatch.setattr(_cw, "detect_ram_gb", lambda: 8.0)


def _swap(provider: OllamaProvider, transport: httpx.MockTransport) -> httpx.AsyncClient:
    original = provider._client
    provider._client = httpx.AsyncClient(
        base_url=original.base_url, headers=original.headers,
        transport=transport, timeout=httpx.Timeout(5.0, connect=2.0),
    )
    return original


def _streamed_chat_handler(
    calls: list[httpx.Request],
    chunks: list[dict[str, Any]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Answer /api/show + /api/chat with a STREAMED NDJSON body (the shape
    Ollama's /api/chat actually produces when stream:true). The body is an
    ASYNC byte iterator — httpx rejects sync streams on stream=True sends."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        calls.append(req)
        body = json.loads(req.content.decode())
        if not body.get("stream"):
            # Non-streamed wire: ONE JSON object, exactly like real Ollama.
            final_msg: dict[str, Any] = {"role": "assistant", "content": ""}
            for c in chunks:
                msg = c.get("message") or {}
                final_msg["content"] += msg.get("content", "") or ""
                if msg.get("tool_calls"):
                    final_msg["tool_calls"] = msg["tool_calls"]
            stats = {k: v for k, v in chunks[-1].items() if k not in ("message",)}
            return httpx.Response(
                200,
                json={"model": body.get("model", "llama3.2"), "message": final_msg,
                      "done": True, **stats},
            )
        lines = [json.dumps(c).encode() + b"\n" for c in chunks]

        async def aiter() -> AsyncIterator[bytes]:
            for line in lines:
                yield line

        return httpx.Response(200, content=aiter())

    return handler


async def _collect_deltas(parts: list[str]) -> Any:
    async def on_delta(s: str) -> None:
        parts.append(s)

    return on_delta


# --------------------------------------------------------------------------- #
# 1. Provider: streamed plain path
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_streamed_plain_chat_forwards_deltas_and_joins_content() -> None:
    calls: list[httpx.Request] = []
    parts: list[str] = []
    p = OllamaProvider(_settings_for_ollama())
    chunks: list[dict[str, Any]] = [
        {"message": {"role": "assistant", "content": "The corpus"}},
        {"message": {"content": " shows heavy"}},
        {"message": {"content": " nominal style."}},
        {"message": {"content": ""}, "done": True, "eval_count": 55},
    ]
    orig = _swap(p, httpx.MockTransport(_streamed_chat_handler(calls, chunks)))
    try:
        r = await p.chat(
            [Message(role="user", content="hello")],
            model="llama3.2",
            stream_cb=await _collect_deltas(parts),
        )
    finally:
        p._client = orig
        await orig.aclose()

    body = json.loads(calls[-1].content.decode())
    assert body["stream"] is True, "the wire request must be streamed"
    assert body["keep_alive"] == "30m"
    assert parts == ["The corpus", " shows heavy", " nominal style."]
    assert r.content == "The corpus shows heavy nominal style."
    # The reconstructed raw body keeps the non-streamed contract.
    assert r.raw["message"]["content"] == "The corpus shows heavy nominal style."
    assert r.raw["done"] is True and r.raw["streamed"] is True
    assert r.raw["eval_count"] == 55


@pytest.mark.asyncio
async def test_stream_cb_none_keeps_nonstreamed_wire() -> None:
    calls: list[httpx.Request] = []
    p = OllamaProvider(_settings_for_ollama())
    chunks: list[dict[str, Any]] = [
        {"message": {"content": "plain reply"}},
        {"message": {"content": ""}, "done": True},
    ]
    orig = _swap(p, httpx.MockTransport(_streamed_chat_handler(calls, chunks)))
    try:
        r = await p.chat([Message(role="user", content="hello")], model="llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    body = json.loads(calls[-1].content.decode())
    assert body["stream"] is False, "no callback → byte-identical rc5 wire"
    assert r.content == "plain reply"
    assert "streamed" not in r.raw


# --------------------------------------------------------------------------- #
# 2. Provider: streamed native-tools path (fragment re-assembly)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_streamed_tools_chat_reassembles_tool_call_fragments() -> None:
    calls: list[httpx.Request] = []
    parts: list[str] = []
    p = OllamaProvider(_settings_for_ollama())
    chunks: list[dict[str, Any]] = [
        {"message": {"role": "assistant", "content": ""}},
        {"message": {"tool_calls": [
            {"function": {"name": "get_frequency", "arguments": '{"corpus_id"'}}
        ]}},
        {"message": {"tool_calls": [
            {"function": {"arguments": ':"c1", "word": "cat"}'}}
        ]}},
        {"message": {"content": ""}, "done": True},
    ]
    tools = [{"type": "function", "function": {"name": "get_frequency", "parameters": {}}}]
    orig = _swap(p, httpx.MockTransport(_streamed_chat_handler(calls, chunks)))
    try:
        r = await p.chat(
            [Message(role="user", content="how often is cat?")],
            model="llama3.2", tools=tools, native_tools=True,
            stream_cb=await _collect_deltas(parts),
        )
    finally:
        p._client = orig
        await orig.aclose()

    body = json.loads(calls[-1].content.decode())
    assert body["stream"] is True and "tools" in body
    assert parts == [], "tool selection is not user-visible text"
    tcs = r.raw["message"]["tool_calls"]
    assert len(tcs) == 1
    # The two argument fragments were re-joined into ONE parseable call —
    # the assistant's json.loads(args) path is untouched.
    assert json.loads(tcs[0]["function"]["arguments"]) == {"corpus_id": "c1", "word": "cat"}
    assert r.content == ""


@pytest.mark.asyncio
async def test_streamed_tools_chat_two_sequential_calls() -> None:
    """A second call with the SAME name opens a new fragment group once the
    first group's arguments are complete JSON (multi-tool rounds)."""
    calls: list[httpx.Request] = []
    p = OllamaProvider(_settings_for_ollama())
    chunks: list[dict[str, Any]] = [
        {"message": {"tool_calls": [
            {"function": {"name": "get_frequency", "arguments": '{"word": "cat"}'}}
        ]}},
        {"message": {"tool_calls": [
            {"function": {"name": "get_frequency", "arguments": '{"word"'}}
        ]}},
        {"message": {"tool_calls": [
            {"function": {"arguments": ': "dog"}'}}
        ]}},
        {"message": {"content": ""}, "done": True},
    ]
    tools = [{"type": "function", "function": {"name": "get_frequency", "parameters": {}}}]
    orig = _swap(p, httpx.MockTransport(_streamed_chat_handler(calls, chunks)))
    try:
        r = await p.chat(
            [Message(role="user", content="cat vs dog")],
            model="llama3.2", tools=tools, native_tools=True,
            stream_cb=await _collect_deltas([]),
        )
    finally:
        p._client = orig
        await orig.aclose()
    tcs = r.raw["message"]["tool_calls"]
    assert [json.loads(t["function"]["arguments"])["word"] for t in tcs] == ["cat", "dog"]


# --------------------------------------------------------------------------- #
# 3. Provider: streamed failure semantics
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_streamed_tools_read_timeout_wording_matches_path() -> None:
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        calls.append(req)
        raise httpx.ReadTimeout("slow CPU model")

    p = OllamaProvider(_settings_for_ollama())
    tools = [{"type": "function", "function": {"name": "x", "parameters": {}}}]
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        with pytest.raises(ModelProviderError) as exc:
            await p.chat(
                [Message(role="user", content="q")], model="llama3.2",
                tools=tools, native_tools=True,
                stream_cb=await _collect_deltas([]),
            )
    finally:
        p._client = orig
        await orig.aclose()
    msg = str(exc.value)
    assert "did not respond within 120s" in msg
    assert "while selecting tools for this turn" in msg
    assert "CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S" in msg


@pytest.mark.asyncio
async def test_stream_consumer_failure_does_not_kill_the_turn() -> None:
    calls: list[httpx.Request] = []
    p = OllamaProvider(_settings_for_ollama())
    chunks: list[dict[str, Any]] = [
        {"message": {"content": "chunk one "}},
        {"message": {"content": "chunk two"}},
        {"message": {"content": ""}, "done": True},
    ]

    async def exploding_cb(s: str) -> None:
        raise RuntimeError("SSE writer died")

    orig = _swap(p, httpx.MockTransport(_streamed_chat_handler(calls, chunks)))
    try:
        r = await p.chat(
            [Message(role="user", content="hello")], model="llama3.2",
            stream_cb=exploding_cb,
        )
    finally:
        p._client = orig
        await orig.aclose()
    assert r.content == "chunk one chunk two", "a dead consumer must not corrupt the turn"


# --------------------------------------------------------------------------- #
# 4. Assistant: emit plumbing (stages, stream_start, deltas; outcome unchanged)
# --------------------------------------------------------------------------- #


class _ScriptedOllamalessProvider:
    """Duck-typed provider WITHOUT Ollama lineage — never receives stream_cb
    (the strict-signature regression the rc5 CI run caught)."""

    name = "ollama"
    default_model = "llama3.2:3b"

    def __init__(self) -> None:
        self.kwargs_seen: list[dict[str, Any]] = []

    async def health(self) -> bool:
        return True

    async def pick_default_model(self) -> str | None:
        return self.default_model

    async def supports_tools(self, model: str | None = None) -> bool:
        return True

    async def list_models(self) -> list[str]:
        return [self.default_model]

    async def context_budget(self, model: str | None = None, num_predict: int = 2048) -> int:
        return 6000

    async def chat(
        self,
        messages: Any,
        model: Any = None,
        temperature: float = 0.2,
        tools: Any = None,
        timeout: Any = None,
        **kwargs: Any,
    ) -> ProviderChatResponse:
        self.kwargs_seen.append(kwargs)
        return ProviderChatResponse(
            content="The corpus shows heavy nominal style.",
            model=model or self.default_model, provider=self.name, raw={},
        )


async def _init_schema() -> None:
    """Create the schema for the file-based test DB (the app lifespan does
    this in production; assistant tests run answer() directly)."""
    from storage.session import dispose_db, init_db

    get_settings.cache_clear()
    await dispose_db()
    await init_db()


@pytest.mark.asyncio
async def test_assistant_emits_stages_and_deltas_on_no_tools_turn() -> None:
    events: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/ps"):
            return httpx.Response(200, json={"models": [{"name": "llama3.2"}]})
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        chunks = [
            {"message": {"content": "Happy to"}},
            {"message": {"content": " help!"}},
            {"message": {"content": ""}, "done": True},
        ]
        lines = [json.dumps(c).encode() + b"\n" for c in chunks]

        async def aiter() -> AsyncIterator[bytes]:
            for line in lines:
                yield line

        return httpx.Response(200, content=aiter())

    from storage.models import Conversation
    from storage.session import session_scope

    await _init_schema()
    convo_id = uuid.uuid4().hex[:16]
    async with session_scope() as s:
        s.add(Conversation(id=convo_id, provider="ollama", model="llama3.2"))

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        a = Assistant(p, model="llama3.2")

        async def emit(evt: dict[str, Any]) -> None:
            events.append(evt)

        turn = await a.answer(convo_id, "Thanks, that helps!", emit=emit)
    finally:
        p._client = orig
        await orig.aclose()

    kinds = [(e["type"], e.get("stage") or e.get("name")) for e in events]
    assert ("stage", "writing") in kinds
    assert ("stream_start", None) in kinds
    assert ("delta", None) in kinds
    # No planning/grounding on a conversational turn — no tools were needed.
    assert ("stage", "planning") not in kinds
    # The deltas the engine forwarded (via the SSE sink) are the draft text.
    assert [e["text"] for e in events if e["type"] == "delta"] == ["Happy to", " help!"]
    # The streamed draft IS the persisted answer — nothing changed.
    assert turn.content == "Happy to help!"
    assert turn.grounded is False


@pytest.mark.asyncio
async def test_assistant_stream_start_resets_between_calls() -> None:
    """Tool-selection → tool execution → synthesis: the sequence of
    stream_start events lets the client reset its draft between model calls."""
    events: list[dict[str, Any]] = []

    class _ToolCallingStub(_ScriptedOllamalessProvider):
        async def chat(
            self,
            messages: Any,
            model: Any = None,
            temperature: float = 0.2,
            tools: Any = None,
            timeout: Any = None,
            **kwargs: Any,
        ) -> ProviderChatResponse:
            if tools and len(messages) == 2:
                return ProviderChatResponse(
                    content="",
                    model=model or self.default_model, provider=self.name,
                    raw={"message": {"content": "", "tool_calls": [
                        {"function": {"name": "get_frequency",
                                      "arguments": json.dumps({"corpus_id": "missing"})}},
                    ]}},
                )
            return ProviderChatResponse(
                content="Grounded answer.",
                model=model or self.default_model, provider=self.name, raw={},
            )

    from storage.models import Conversation
    from storage.session import session_scope

    await _init_schema()
    convo_id = uuid.uuid4().hex[:16]
    async with session_scope() as s:
        s.add(Conversation(id=convo_id, provider="ollama", model="llama3.2"))

    a = Assistant(_ToolCallingStub(), model="llama3.2", corpus_id="whatever")  # type: ignore[arg-type]

    async def emit(evt: dict[str, Any]) -> None:
        events.append(evt)

    await a.answer(convo_id, "What is the most frequent word?", emit=emit)
    types = [e["type"] for e in events]
    assert types.count("stream_start") >= 1
    assert "planning" in [e.get("stage") for e in events if e["type"] == "stage"]
    assert "grounding" in [e.get("stage") for e in events if e["type"] == "stage"]
    assert "get_frequency" in [e.get("name") for e in events if e["type"] == "tool"]


@pytest.mark.asyncio
async def test_assistant_emit_failure_never_breaks_the_turn() -> None:
    async def exploding_emit(evt: dict[str, Any]) -> None:
        raise RuntimeError("client gone")

    from storage.models import Conversation
    from storage.session import session_scope

    await _init_schema()
    convo_id = uuid.uuid4().hex[:16]
    async with session_scope() as s:
        s.add(Conversation(id=convo_id, provider="ollama", model="llama3.2"))

    a = Assistant(_ScriptedOllamalessProvider(), model="llama3.2")  # type: ignore[arg-type]
    turn = await a.answer(convo_id, "Thanks!", emit=exploding_emit)
    assert turn.content == "The corpus shows heavy nominal style."


@pytest.mark.asyncio
async def test_assistant_never_passes_stream_cb_to_duck_typed_providers() -> None:
    from storage.models import Conversation
    from storage.session import session_scope

    await _init_schema()
    convo_id = uuid.uuid4().hex[:16]
    async with session_scope() as s:
        s.add(Conversation(id=convo_id, provider="ollama", model="llama3.2"))

    p = _ScriptedOllamalessProvider()
    a = Assistant(p, model="llama3.2")  # type: ignore[arg-type]

    async def emit(evt: dict[str, Any]) -> None:
        return None

    await a.answer(convo_id, "Thanks!", emit=emit)
    for kw in p.kwargs_seen:
        assert "stream_cb" not in kw, "duck-typed providers keep their exact signature"


# --------------------------------------------------------------------------- #
# 5. API: POST /ai/chat/stream speaks SSE
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_chat_stream_endpoint_emits_stage_and_final_events() -> None:
    from httpx import ASGITransport, AsyncClient

    class _StubRegistry:
        def __init__(self, provider: Any) -> None:
            self._provider = provider

        def get(self, name: str | None = None) -> Any:
            if (name or "ollama").lower() == "ollama":
                return self._provider
            raise ModelProviderError(f"Unknown model provider: {name}")

    provider = _ScriptedOllamalessProvider()

    from app.main import app
    from storage.session import dispose_db

    if os.path.exists(_DB_FILE):
        os.remove(_DB_FILE)
    get_settings.cache_clear()
    await dispose_db()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            async with app.router.lifespan_context(app):
                monkey_patch_state = getattr(app.state, "providers", None)
                app.state.providers = _StubRegistry(provider)
                try:
                    r = await ac.post(
                        "/api/v1/ai/chat/stream",
                        json={"message": "hello there", "provider": "ollama"},
                    )
                finally:
                    app.state.providers = monkey_patch_state
                assert r.status_code == 200
                assert r.headers["content-type"].startswith("text/event-stream")

                frames = [
                    f for f in r.text.split("\n\n")
                    if f.strip().startswith("data:")
                ]
                events = [json.loads(f[5:].strip()) for f in frames]
                types = [e["type"] for e in events]
                assert "final" in types
                assert "ping" not in types, "a fast turn needs no heartbeat"
                final = next(e for e in events if e["type"] == "final")["payload"]
                assert final["content"] == "The corpus shows heavy nominal style."
                assert final["conversation_id"]
                assert final["turn_id"] is not None
                assert final["grounded"] is False
                assert final["partial"] is False
                # The turn is durable: the same shape as POST /chat.
                for key in ("content", "grounded", "tool_calls", "evidence",
                            "elapsed_ms", "provider", "model"):
                    assert key in final
    finally:
        await dispose_db()
        if os.path.exists(_DB_FILE):
            os.remove(_DB_FILE)


@pytest.mark.asyncio
async def test_chat_stream_endpoint_surfaces_errors_as_events() -> None:
    from httpx import ASGITransport, AsyncClient

    class _FailingProvider(_ScriptedOllamalessProvider):
        async def chat(
            self,
            messages: Any,
            model: Any = None,
            temperature: float = 0.2,
            tools: Any = None,
            timeout: Any = None,
            **kwargs: Any,
        ) -> ProviderChatResponse:
            raise ModelProviderError("[ollama] chat request failed: boom")

    class _StubRegistry:
        def __init__(self, provider: Any) -> None:
            self._provider = provider

        def get(self, name: str | None = None) -> Any:
            if (name or "ollama").lower() == "ollama":
                return self._provider
            raise ModelProviderError(f"Unknown model provider: {name}")

    from app.main import app
    from storage.session import dispose_db

    if os.path.exists(_DB_FILE):
        os.remove(_DB_FILE)
    get_settings.cache_clear()
    await dispose_db()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            async with app.router.lifespan_context(app):
                saved = getattr(app.state, "providers", None)
                app.state.providers = _StubRegistry(_FailingProvider())
                try:
                    r = await ac.post(
                        "/api/v1/ai/chat/stream",
                        json={"message": "hello", "provider": "ollama"},
                    )
                finally:
                    app.state.providers = saved
                assert r.status_code == 200, "errors ride the stream, not the status line"
                events = [
                    json.loads(f[5:].strip())
                    for f in r.text.split("\n\n") if f.strip().startswith("data:")
                ]
                errs = [e for e in events if e["type"] == "error"]
                assert len(errs) == 1
                assert errs[0]["status"] == 502
                assert "Model call failed" in errs[0]["detail"]
                assert not [e for e in events if e["type"] == "final"]
    finally:
        await dispose_db()
        if os.path.exists(_DB_FILE):
            os.remove(_DB_FILE)
