"""v2.0.14-rc5 — the local-model TIME budget (Windows/CPU field report).

Field report: grounded turns died as

    HTTP 502: Model call failed: [ollama] chat request failed: ReadTimeout:

on Windows boxes running a 1.7B model on CPU, and the user experienced
"the assistant only reads metadata" — because only the tool-less turns
ever survived. rc4 fixed the SIZE budget but not the TIME budget: the
native tools path ran on the raw 60 s kwarg while CPU prefill of a
rc4-sized grounded prompt alone needs 40-150 s, model cold-load adds up
to ~120 s to the first call, and num_predict=2048 decodes for minutes.

What this file pins down:

  1. ONE local read timeout (CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S) honoured
     by every Ollama chat path, with friendly errors everywhere.
  2. Cold-start warm-up (ensure_model_loaded) decouples model load from the
     real call's read window.
  3. CPU-inference clamp: a CPU/iGPU-resident model gets num_ctx capped at
     8192 (prefill grows linearly with the window); env override wins.
  4. Small-model decode cap: ≤~3B models get num_predict ≤ 1024.
  5. Assistant: pass-1 tool-selection decode cap (max_tokens=1024), the
     TIME-aware degrade (engine-run tools + re-ask instead of a bare 502),
     and the per-turn warm-up call.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from ai.providers import (
    ChatResponse as ProviderChatResponse,
)
from ai.providers import (
    Message,
    ModelProviderError,
    OllamaProvider,
    _local_chat_timeout,
    local_chat_read_timeout_s,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from app.settings import Settings


@pytest.fixture(autouse=True)
def _pin_ram_below_cpu_probe_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default the RAM ladder to 8 GB (num_ctx 8192) so the /api/ps probe
    never fires implicitly; tests that exercise the CPU cap re-pin to 32 GB
    explicitly."""
    import ai.context_window as _cw
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 8.0)
    monkeypatch.setattr(_cw, "detect_ram_gb", lambda: 8.0)


def _settings_for_ollama() -> Settings:
    from app.settings import Settings

    return Settings(
        ollama_base_url="http://test-ollama.invalid:11434",
        ollama_default_model="llama3.2",
        lmstudio_base_url="http://test-lmstudio.invalid:1234/v1",
        lmstudio_default_model="test-model",
    )


def _swap(provider: OllamaProvider, transport: httpx.MockTransport) -> httpx.AsyncClient:
    original = provider._client
    provider._client = httpx.AsyncClient(
        base_url=original.base_url, headers=original.headers,
        transport=transport, timeout=httpx.Timeout(5.0, connect=2.0),
    )
    return original


# --------------------------------------------------------------------------- #
# 1. The shared local read-timeout helper
# --------------------------------------------------------------------------- #


def test_local_read_timeout_default_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S", raising=False)
    assert local_chat_read_timeout_s() == 120.0
    monkeypatch.setenv("CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S", "300")
    assert local_chat_read_timeout_s() == 300.0
    monkeypatch.setenv("CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S", "not-a-number")
    assert local_chat_read_timeout_s() == 120.0
    monkeypatch.setenv("CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S", "-5")
    assert local_chat_read_timeout_s() == 120.0


def test_local_chat_timeout_object_shape() -> None:
    t = _local_chat_timeout(60.0)
    assert t.connect == 5.0
    assert t.read == 120.0  # max(60, default 120)
    t2 = _local_chat_timeout(None)
    assert t2.read == 120.0
    t3 = _local_chat_timeout(240.0)
    assert t3.read == 240.0  # an explicitly larger timeout wins


# --------------------------------------------------------------------------- #
# 2. Friendly ReadTimeout errors on EVERY Ollama path
# --------------------------------------------------------------------------- #


def _timeout_handler(calls: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    """Answers the /api/show probe; every chat request raises ReadTimeout
    (the empty-string httpx message is the field report's bare tail)."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        calls.append(req.url.path)
        raise httpx.ReadTimeout("simulated slow CPU model")

    return handler


@pytest.mark.asyncio
async def test_native_tools_read_timeout_is_friendly() -> None:
    calls: list[str] = []
    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(_timeout_handler(calls)))
    try:
        with pytest.raises(ModelProviderError) as exc:
            await p.chat(
                [Message(role="user", content="top words?")],
                model="llama3.2",
                tools=[{"type": "function", "function": {"name": "x", "parameters": {}}}],
                native_tools=True,
            )
    finally:
        p._client = orig
        await orig.aclose()
    msg = str(exc.value)
    assert "did not respond within 120s" in msg, "the message must quote the enforced budget"
    assert "selecting tools" in msg
    assert "CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S" in msg
    assert calls == ["/api/chat"]


@pytest.mark.asyncio
async def test_plain_path_read_timeout_is_friendly() -> None:
    calls: list[str] = []
    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(_timeout_handler(calls)))
    try:
        with pytest.raises(ModelProviderError) as exc:
            await p.chat([Message(role="user", content="hello")], model="llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    msg = str(exc.value)
    assert "did not respond within 120s" in msg
    assert "CORPUSMIND_OLLAMA_NUM_CTX" in msg


@pytest.mark.asyncio
async def test_v1_path_read_timeout_is_friendly() -> None:
    calls: list[str] = []
    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(_timeout_handler(calls)))
    try:
        with pytest.raises(ModelProviderError) as exc:
            await p.chat(
                [Message(role="user", content="top words?")],
                model="llama3.2",
                tools=[{"type": "function", "function": {"name": "x", "parameters": {}}}],
                native_tools=False,  # force the /v1 compat path
            )
    finally:
        p._client = orig
        await orig.aclose()
    msg = str(exc.value)
    assert "did not respond within 120s" in msg
    assert "/v1 tool path" in msg


# --------------------------------------------------------------------------- #
# 3. Cold-start warm-up
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_warmup_pings_only_when_cold() -> None:
    """A cold model (absent from /api/ps) gets exactly ONE 4-token ping;
    the 60 s cache suppresses repeats; failures are swallowed."""
    calls: list[str] = []
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith("/api/ps"):
            return httpx.Response(200, json={"models": [{"name": "another-model:7b"}]})
        if req.url.path.endswith("/api/generate"):
            bodies.append(json.loads(req.content.decode()))
            return httpx.Response(200, json={"response": "OK", "done": True})
        return httpx.Response(404, json={"error": "unexpected"})

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        await p.ensure_model_loaded("llama3.2")
        await p.ensure_model_loaded("llama3.2")  # cached — no second ping
    finally:
        p._client = orig
        await orig.aclose()
    assert calls.count("/api/generate") == 1
    assert bodies and bodies[0]["options"]["num_predict"] == 4
    assert bodies[0]["model"] == "llama3.2"
    # v2.0.14-rc6: keep_alive default 5m → 30m — the 5m default unloaded the
    # model after a short pause and the NEXT turn paid the cold load again.
    assert bodies[0]["keep_alive"] == "30m"


@pytest.mark.asyncio
async def test_warmup_skips_resident_model() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith("/api/ps"):
            return httpx.Response(
                200, json={"models": [{"name": "llama3.2:latest", "size": 5, "size_vram": 5}]}
            )
        return httpx.Response(404, json={"error": "unexpected"})

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        await p.ensure_model_loaded("llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    assert "/api/generate" not in calls, "a resident model must not be re-warmed"


@pytest.mark.asyncio
async def test_warmup_never_raises() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("ollama is down")

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        await p.ensure_model_loaded("llama3.2")  # must not raise
    finally:
        p._client = orig
        await orig.aclose()


# --------------------------------------------------------------------------- #
# 4. CPU-inference clamp
# --------------------------------------------------------------------------- #


def _ps_model(name: str, size: float, vram: float) -> dict[str, Any]:
    return {"name": name, "size": size, "size_vram": vram}


@pytest.mark.asyncio
async def test_cpu_resident_model_gets_num_ctx_capped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 32.0)  # ladder → 16384

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        if req.url.path.endswith("/api/ps"):
            return httpx.Response(
                200,
                json={"models": [_ps_model("llama3.2:latest", 4_000_000_000, 100_000_000)]},
            )
        return httpx.Response(404, json={"error": "unexpected"})

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        num_ctx, profile = await p._resolve_num_ctx("llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    assert num_ctx == 8192, "a CPU-resident model must not be given a 16k window"
    assert "CPU-inference cap 8192" in profile


@pytest.mark.asyncio
async def test_gpu_resident_model_keeps_high_num_ctx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 32.0)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200, json={"model_info": {"llama.context_length": 131072}}
            )
        if req.url.path.endswith("/api/ps"):
            return httpx.Response(
                200,
                json={"models": [_ps_model("llama3.2:latest", 4_000_000_000, 3_900_000_000)]},
            )
        return httpx.Response(404, json={"error": "unexpected"})

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        num_ctx, profile = await p._resolve_num_ctx("llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    assert num_ctx == 16384
    assert "CPU-inference cap" not in profile


@pytest.mark.asyncio
async def test_env_override_bypasses_cpu_clamp(monkeypatch: pytest.MonkeyPatch) -> None:
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 32.0)
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "16384")
    ps_calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/ps"):
            ps_calls.append(req.url.path)
            return httpx.Response(
                200,
                json={"models": [_ps_model("llama3.2:latest", 4_000_000_000, 0)]},
            )
        return httpx.Response(404, json={"error": "unexpected"})

    p = OllamaProvider(_settings_for_ollama())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        num_ctx, _profile = await p._resolve_num_ctx("llama3.2")
    finally:
        p._client = orig
        await orig.aclose()
    assert num_ctx == 16384
    assert ps_calls == [], "the env override must short-circuit before any probe"


# --------------------------------------------------------------------------- #
# 5. Small-model decode cap
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_small_model_num_predict_capped_via_parameter_count() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200,
                json={"model_info": {
                    "general.parameter_count": 1_700_000_000,
                    "llama.context_length": 131072,
                }},
            )
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    p = OllamaProvider(_settings_for_ollama())
    seen: dict[str, Any] = {}

    def capture(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content.decode()))
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    orig = _swap(p, httpx.MockTransport(capture))
    try:
        await p.chat([Message(role="user", content="hi")], model="qwen3:1.7b")
    finally:
        p._client = orig
        await orig.aclose()
    assert seen["options"]["num_predict"] == 1024, "a 1.7B model must not be asked to decode 2048 tokens"


@pytest.mark.asyncio
async def test_large_model_keeps_num_predict_2048() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(
                200,
                json={"model_info": {
                    "general.parameter_count": 8_000_000_000,
                    "llama.context_length": 131072,
                }},
            )
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    p = OllamaProvider(_settings_for_ollama())
    seen: dict[str, Any] = {}

    def capture(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content.decode()))
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    orig = _swap(p, httpx.MockTransport(capture))
    try:
        await p.chat([Message(role="user", content="hi")], model="llama3.1")
    finally:
        p._client = orig
        await orig.aclose()
    assert seen["options"]["num_predict"] == 2048


@pytest.mark.asyncio
async def test_small_model_name_regex_fallback_when_probe_fails() -> None:
    """/api/show unreachable → the name regex decides (…:1.7b is small)."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    p = OllamaProvider(_settings_for_ollama())
    seen: dict[str, Any] = {}

    def capture(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content.decode()))
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done": True}
        )

    orig = _swap(p, httpx.MockTransport(capture))
    try:
        await p.chat([Message(role="user", content="hi")], model="qwen2.5:1.7b-instruct")
    finally:
        p._client = orig
        await orig.aclose()
    assert seen["options"]["num_predict"] == 1024


# --------------------------------------------------------------------------- #
# 6. Assistant: warm-up, pass-1 decode cap, TIME-aware degrade
# --------------------------------------------------------------------------- #


def _conv_env() -> tuple[Any, Callable[[], Awaitable[None]]]:
    import os

    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v215-time")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    return app, dispose_db


class _ScriptedProvider:
    """Records every chat() call; optionally raises on the tools pass."""

    name = "ollama"

    def __init__(
        self,
        answer: str = "Grounded synthesis from the engine-run results.",
        *,
        tools_error: Exception | None = None,
        warm: bool = True,
    ) -> None:
        self.answer = answer
        self.tools_error = tools_error
        self.calls: list[dict[str, Any]] = []
        self.warm_calls: list[str] = []

    async def health(self) -> bool:
        return True

    async def supports_tools(self, model: str | None = None) -> bool:
        return True

    async def ensure_model_loaded(self, model: str | None = None) -> None:
        self.warm_calls.append(model or "")

    async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
        self.calls.append(dict(kwargs))
        if kwargs.get("tools") and self.tools_error is not None:
            raise self.tools_error
        return ProviderChatResponse(
            content=self.answer, model="m", provider=self.name, raw={}
        )


async def _mk_convo() -> str:
    import storage.session as _ss
    from storage.models import Conversation

    sm = _ss._sessionmaker
    assert sm is not None
    async with sm() as s:
        convo = Conversation(provider="ollama", model="m")
        s.add(convo)
        await s.flush()
        await s.commit()
        return convo.id


@pytest.mark.asyncio
async def test_assistant_warms_model_and_caps_tool_selection_decode() -> None:
    app, _dispose_db = _conv_env()
    provider = _ScriptedProvider()
    async with app.router.lifespan_context(app):
        import ai.assistant as assistant_mod

        convo_id = await _mk_convo()
        asst = assistant_mod.Assistant(
            provider, model="m", corpus_id="c1"  # type: ignore[arg-type]
        )
        await asst.answer(convo_id, "What are the top 10 words in the corpus?")
        assert provider.warm_calls == ["m"], "the model must be warmed once per turn"
        assert len(provider.calls) >= 1
        first = provider.calls[0]
        assert first.get("tools"), "an empirical question must attempt the tools pass"
        assert first.get("max_tokens") == 1024, (
            "tool SELECTION must not decode 2048 tokens on CPU"
        )


@pytest.mark.asyncio
async def test_assistant_pass1_timeout_degrades_to_auto_ground(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The field report's exact death: the tools pass ReadTimeouts. Instead
    of the bare 502 the engine runs the planner's tools itself and re-asks —
    the turn lands GROUNDED."""
    app, _dispose_db = _conv_env()

    async def fake_execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"rows": [{"word": "government", "count": 42}], "total": 1}

    monkeypatch.setattr("ai.assistant.execute_tool", fake_execute_tool)

    provider = _ScriptedProvider(
        tools_error=ModelProviderError(
            "[ollama] the model did not respond within 120s (read timeout) "
            "while selecting tools for this turn."
        )
    )
    async with app.router.lifespan_context(app):
        import ai.assistant as assistant_mod

        convo_id = await _mk_convo()
        asst = assistant_mod.Assistant(
            provider, model="m", corpus_id="c1"  # type: ignore[arg-type]
        )
        turn = await asst.answer(convo_id, "What are the top 10 words in the corpus?")
        assert turn.content == provider.answer, "the turn must ANSWER, not 502"
        auto = [c for c in turn.tool_calls if c.get("auto")]
        assert auto, "the degrade must have run engine-side tools"
        # exactly ONE tools attempt: pass 1 (failed) — the re-ask is tool-less
        tools_attempts = [c for c in provider.calls if c.get("tools")]
        assert len(tools_attempts) == 1
        assert provider.calls[-1].get("tools") is None or "tools" not in provider.calls[-1]


@pytest.mark.asyncio
async def test_assistant_connection_error_is_not_degraded() -> None:
    """A dead Ollama must keep its actionable 502 — degrading to engine-run
    tools would fail again and mask the real problem."""
    app, _dispose_db = _conv_env()
    provider = _ScriptedProvider(
        tools_error=ModelProviderError(
            "[ollama] chat request failed: ConnectError: connection refused"
        )
    )
    async with app.router.lifespan_context(app):
        import ai.assistant as assistant_mod

        convo_id = await _mk_convo()
        asst = assistant_mod.Assistant(
            provider, model="m", corpus_id="c1"  # type: ignore[arg-type]
        )
        with pytest.raises(ModelProviderError):
            await asst.answer(convo_id, "What are the top 10 words in the corpus?")


@pytest.mark.asyncio
async def test_assistant_overflow_error_degrades_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """A residual context-overflow on the tools pass (tiny serving context)
    takes the same degrade route — the size and time budgets share one
    philosophy: shrink/degrade, never throw."""
    app, _dispose_db = _conv_env()

    async def fake_execute_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"rows": [{"word": "government", "count": 42}], "total": 1}

    monkeypatch.setattr("ai.assistant.execute_tool", fake_execute_tool)

    provider = _ScriptedProvider(
        tools_error=ModelProviderError(
            "[ollama] chat request failed: HTTPStatusError - server said: "
            '{"error": "the prompt is longer than the context length"}'
        )
    )
    async with app.router.lifespan_context(app):
        import ai.assistant as assistant_mod

        convo_id = await _mk_convo()
        asst = assistant_mod.Assistant(
            provider, model="m", corpus_id="c1"  # type: ignore[arg-type]
        )
        turn = await asst.answer(convo_id, "What are the top 10 words in the corpus?")
        assert turn.content == provider.answer
        assert any(c.get("auto") for c in turn.tool_calls)
