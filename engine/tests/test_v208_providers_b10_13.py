"""v2.0.8 defects B10-B13 — Ollama native tool path, local read timeouts,
LM Studio message order, import capability checks. MockTransport only."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
import pytest

if TYPE_CHECKING:
    from app.settings import Settings

from ai.providers import LMStudioProvider, Message, ModelProviderError, OllamaProvider
from ai.resilience import post_with_resilience


@pytest.fixture(autouse=True)
def _pin_ram_below_cpu_probe_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the RAM ladder to 8 GB (num_ctx 8192) for every test in this file.

    v2.0.14-rc5: _resolve_num_ctx probes /api/ps for the CPU-inference cap
    whenever the resolved window exceeds 8192 — on a 16 GB CI runner that
    probe would add an extra request and break the exact call-sequence
    assertions below (the handlers here answer chat-shaped JSON for every
    path). Pinning the RAM makes the sequence deterministic on any host;
    the CPU cap itself is covered by test_v215_local_time_budget.py."""
    import ai.context_window as _cw
    import ai.providers as _providers

    monkeypatch.setattr(_providers, "detect_ram_gb", lambda: 8.0)
    monkeypatch.setattr(_cw, "detect_ram_gb", lambda: 8.0)


def _settings() -> Settings:
    from app.settings import Settings

    return Settings(
        ollama_base_url="http://test-ollama.invalid:11434",
        ollama_default_model="llama3.2",
        lmstudio_base_url="http://test-lmstudio.invalid:1234/v1",
        lmstudio_default_model="test-model",
    )


def _swap(provider: OllamaProvider | LMStudioProvider, transport: httpx.MockTransport) -> httpx.AsyncClient:
    original = provider._client
    provider._client = httpx.AsyncClient(
        base_url=original.base_url, headers=original.headers,
        transport=transport, timeout=httpx.Timeout(5.0, connect=2.0),
    )
    return original


@pytest.mark.asyncio
async def test_b10_tools_go_to_native_api_chat_with_options() -> None:
    """Tool calls use /api/chat (so num_ctx is settable), keep_alive is a
    top-level field, num_predict raised to 2048, /v1 only a fallback."""
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["payload"] = json.loads(request.content.decode())
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": "ok", "tool_calls": []},
            "done": True,
        })

    p = OllamaProvider(_settings())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        resp = await p.chat(
            [Message(role="user", content="hi")], tools=[{"type": "function", "function": {"name": "ping", "parameters": {}}}],
            native_tools=True,
        )
    finally:
        p._client = orig
        await orig.aclose()
    assert resp.content == "ok"
    assert seen["path"] == "/api/chat", "tools must use the native endpoint"
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert "tools" in payload
    # v2.0.14-rc6: keep_alive default 5m → 30m (no cold reload between turns).
    assert payload["keep_alive"] == "30m" and "keep_alive" not in payload["options"]
    # v2.0.14-rc4: num_ctx is RESOLVED (env override > RAM ladder > model
    # trained context), no longer a fixed 8192 — assert the resolved value.
    from ai.context_window import detect_ram_gb, recommended_num_ctx

    assert payload["options"]["num_ctx"] == recommended_num_ctx(detect_ram_gb())
    assert payload["options"]["num_predict"] == 2048


@pytest.mark.asyncio
async def test_b10_v1_fallback_when_native_rejects_tools() -> None:
    """With native_tools opted IN, a native rejection falls back to the
    OpenAI-compat path (which keeps its own 400-retry machinery)."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/chat":
            return httpx.Response(400, json={"error": "template does not support tools"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "via-v1"}}]})

    p = OllamaProvider(_settings())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        resp = await p.chat([Message(role="user", content="hi")],
                            tools=[{"type": "function", "function": {"name": "ping", "parameters": {}}}],
                               native_tools=True)
    finally:
        p._client = orig
        await orig.aclose()
    assert resp.content == "via-v1"
    # v2.0.14-rc4: chat() now resolves num_ctx first, which probes /api/show
    # for the model's trained context (best-effort); then the native attempt
    # falls back to /v1 for a NON-context rejection ("template does not
    # support tools" — not an overflow, so no shrink-retry).
    assert calls == ["/api/show", "/api/chat", "/v1/chat/completions"], "the /api/show probe precedes, /v1 stays the fallback"
@pytest.mark.asyncio
async def test_b10_native_tools_is_opt_in() -> None:
    """v2.0.9 compat (review 0.1): by DEFAULT tools run on the OpenAI-compat
    /v1 path with the 2-call 400-retry contract; the native tools path is
    opt-in per call (native_tools=True) or via CORPUSMIND_OLLAMA_NATIVE_TOOLS=1."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        body = json.loads(request.content.decode())
        if "tools" in body:
            return httpx.Response(400, json={"error": "model does not support tools"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Tools were unavailable, but here is my answer."}}]})

    p = OllamaProvider(_settings())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        resp = await p.chat([Message(role="user", content="hi")],
                            tools=[{"type": "function", "function": {"name": "ping", "parameters": {}}}])
    finally:
        p._client = orig
        await orig.aclose()
    assert resp.content == "Tools were unavailable, but here is my answer."
    # v2.0.14-rc4: the /api/show context probe precedes the two /v1 calls.
    assert calls == ["/api/show", "/v1/chat/completions", "/v1/chat/completions"], "no native attempt by default"


@pytest.mark.asyncio
async def test_b12_read_timeout_not_retried_when_disabled() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        raise httpx.ReadTimeout("slow model", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(httpx.ReadTimeout):
            await post_with_resilience(c, "http://t.local/api/chat", json={}, label="t", retry_read_timeout=False)
    assert attempts["n"] == 1, "local chat read timeout must NOT be retried"

    # default behaviour unchanged: transient transport errors retry 3x
    attempts2 = {"n": 0}

    def handler2(request: httpx.Request) -> httpx.Response:
        attempts2["n"] += 1
        if attempts2["n"] < 3:
            raise httpx.ConnectError("blip", request=request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler2)) as c:
        r = await post_with_resilience(c, "http://t.local/api/chat", json={}, label="t", sleep=lambda s: _noop())
    assert r.status_code == 200 and attempts2["n"] == 3


async def _noop() -> None:  # instant sleep stub
    return None


@pytest.mark.asyncio
async def test_b12_ollama_chat_read_timeout_single_long_attempt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("still generating", request=request)

    p = OllamaProvider(_settings())
    orig = _swap(p, httpx.MockTransport(handler))
    try:
        with pytest.raises(ModelProviderError) as ei:
            await p.chat([Message(role="user", content="hi")])
    finally:
        p._client = orig
        await orig.aclose()
    assert "read timeout" in str(ei.value)
    assert "CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S" in str(ei.value)


def test_b13_lmstudio_message_order() -> None:
    p = LMStudioProvider(_settings())
    wire = p._wire_messages([
        Message(role="system", content="sys"),
        Message(role="user", content="first"),
        Message(role="user", content="second"),
        Message(role="system", content="trailing note"),
    ])
    # No consecutive users AND no trailing system: the user run merges,
    # and the trailing system content folds into that user message.
    assert [m.role for m in wire] == ["system", "user"]
    assert wire[1].content == "first\n\nsecond\n\ntrailing note"
    assert wire[1].content.startswith("first")


def test_b11_import_capability_warnings() -> None:
    from api.system import _import_capability_warnings

    none = _import_capability_warnings([])
    assert none and "template" in none[0]
    completion_only = _import_capability_warnings(["completion"])
    assert any("tool" in w.lower() for w in completion_only)
    full = _import_capability_warnings(["completion", "tools"])
    assert full == []
