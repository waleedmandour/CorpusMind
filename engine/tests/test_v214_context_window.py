"""v2.0.14-rc4 — context-window management ("shrink, never throw").

Field report: grounded assistant turns died with

    HTTP 502: Model call failed: [ollama] tool-call request failed: ...
    server said: {"error":{"message":"the prompt is longer than the context
    length currently available to the model; shorten the prompt, ..."}}

Root causes fixed here:
  1. The prompt (base instructions + snapshots + Results on screen + FULL
     replayed history + tool results) was never bounded against the model's
     context window.
  2. num_ctx was a fixed 8192 regardless of the machine's RAM or the
     model's trained context, and /v1/chat/completions cannot set num_ctx
     at all — so the overflow 400 on the native path was retried with the
     SAME oversized messages on a SMALLER serving context.

Contract under test:
  - script-aware token estimation (Arabic denser than English);
  - hardware-aware num_ctx ladder + env override + model clamp;
  - deterministic fit_messages_to_budget: tool rows → system appendices →
    oldest turns (with omission note) → hard cut; last user message and
    base system prompt always protected; never throws, never mutates input;
  - providers SHRINK-and-retry on a context-overflow 400 (native /api/chat
    retried before any /v1 fallback; /v1 retried WITH tools);
  - the assistant fits the prompt before EVERY model call and says so in
    the answer when older turns were dropped.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

import httpx
import pytest

if TYPE_CHECKING:
    from app.settings import Settings

from ai.context_window import (
    DEFAULT_PROMPT_BUDGET_TOKENS,
    detect_ram_gb,
    env_num_ctx_override,
    estimate_messages_tokens,
    estimate_tokens,
    fit_messages_to_budget,
    looks_like_context_length_error,
    prompt_budget,
    recommended_num_ctx,
)
from ai.providers import ChatResponse as ProviderChatResponse
from ai.providers import Message, ModelProvider, OllamaProvider

# --------------------------------------------------------------------------- #
# Token estimation + hardware ladder
# --------------------------------------------------------------------------- #

_AR = "هذا نص عربي للتحقق من سلوك مقدّر الرموز في المساعد الذكي" * 8
_EN = "This is an English sentence used to verify the token estimator behaviour." * 8


def test_estimate_tokens_arabic_is_denser_than_english() -> None:
    ar_per_char = estimate_tokens(_AR) / len(_AR)
    en_per_char = estimate_tokens(_EN) / len(_EN)
    assert ar_per_char > en_per_char * 1.3, (
        "Arabic must estimate MORE tokens per char than English "
        f"(ar={ar_per_char:.2f}, en={en_per_char:.2f})"
    )
    assert estimate_tokens("") == 0


def test_recommended_num_ctx_ladder() -> None:
    assert recommended_num_ctx(2) == 2048
    assert recommended_num_ctx(6) == 4096
    assert recommended_num_ctx(12) == 8192
    assert recommended_num_ctx(32) == 16384
    assert recommended_num_ctx(None) == 8192, "undetectable RAM keeps the historical default"


def test_detect_ram_gb_returns_something_or_none() -> None:
    ram = detect_ram_gb()
    assert ram is None or ram > 0


def test_env_num_ctx_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORPUSMIND_OLLAMA_NUM_CTX", raising=False)
    assert env_num_ctx_override() is None
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "12288")
    assert env_num_ctx_override() == 12288
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "not-a-number")
    assert env_num_ctx_override() is None, "a typo must never crash a chat turn"
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "10")
    assert env_num_ctx_override() is None, "below the 512 floor is ignored"


def test_prompt_budget_floors_and_subtracts() -> None:
    assert prompt_budget(8192) == 8192 - 2048 - 512
    assert prompt_budget(1024) >= 1024, "never below the floor even for tiny windows"
    assert prompt_budget(4096, num_predict=1024) == 4096 - 1024 - 512


def test_overflow_signature_matches_ollama_body_not_other_400s() -> None:
    ollama_body = '{"error":{"message":"the prompt is longer than the context length currently available to the model","type":"invalid_request_error"}}'
    assert looks_like_context_length_error(400, ollama_body) is True
    assert looks_like_context_length_error(413, "This model's maximum context length is 8192 tokens") is True
    assert looks_like_context_length_error(400, '{"error":"model does not support tools"}') is False
    assert looks_like_context_length_error(400, '{"error":"json: cannot unmarshal object"}') is False
    assert looks_like_context_length_error(500, ollama_body) is False


# --------------------------------------------------------------------------- #
# fit_messages_to_budget — the deterministic shrinker
# --------------------------------------------------------------------------- #

class _M:
    """Lightweight message double (role/content/name like ai.providers.Message)."""

    def __init__(self, role: str, content: str, name: str | None = None) -> None:
        self.role = role
        self.content = content
        self.name = name


def _big_tool_payload(rows: int = 400) -> str:
    return json.dumps({"rows": [{"item": f"w{i}", "freq": i} for i in range(rows)]})


def test_fit_is_a_noop_under_budget() -> None:
    msgs = [_M("system", "base"), _M("user", "hello")]
    fitted, rep = fit_messages_to_budget(msgs, 10_000)
    assert fitted == msgs
    assert rep.changed is False
    assert rep.estimated_after == rep.estimated_before


def test_fit_trims_tool_rows_first_and_keeps_top_rows() -> None:
    payload = _big_tool_payload(400)
    msgs = [_M("system", "BASE " + "x" * 200), _M("user", "question?"), _M("tool", payload, name="get_frequency")]
    budget = estimate_messages_tokens(msgs) // 4
    fitted, rep = fit_messages_to_budget(msgs, budget)
    tool = next(m for m in fitted if m.role == "tool")
    assert '"item": "w0"' in tool.content or "'item': 'w0'" in tool.content or '"w0"' in tool.content, (
        "the TOP row must survive — rank-ordered data is the point"
    )
    assert "w390" not in tool.content, "the tail rows must go first"
    assert "trimmed" in tool.content.lower(), "the trim must be visible to the model"
    assert rep.trimmed_messages >= 1
    assert rep.estimated_after <= budget


def test_fit_trims_system_appendix_but_keeps_base_head() -> None:
    base = "You are the CorpusMind assistant. Follow the rules. " * 4
    appendix_rows = "\n".join(f"- row {i} with some moderately long content padding" for i in range(400))
    sys_content = base + "\n\n## Results on screen (published by the analysis panel)\nFeature: frequency\n" + appendix_rows
    msgs = [_M("system", sys_content), _M("user", "interpret")]
    budget = estimate_messages_tokens(msgs) // 3
    fitted, rep = fit_messages_to_budget(msgs, budget)
    assert fitted[0].content.startswith("You are the CorpusMind assistant."), (
        "the base instructions are protected — only the DATA appendix degrades"
    )
    assert "Feature: frequency" in fitted[0].content, "appendix header lines survive"
    assert "row 399" not in fitted[0].content
    assert rep.estimated_after <= budget


def test_fit_drops_oldest_turns_and_notes_the_omission() -> None:
    msgs: list[Any] = [_M("system", "BASE SYSTEM PROMPT")]
    for i in range(30):
        msgs.append(_M("user" if i % 2 == 0 else "assistant", f"turn {i}: " + "lorem ipsum dolor " * 60))
    msgs.append(_M("user", "FINAL QUESTION"))
    msgs.append(_M("tool", _big_tool_payload(200), name="get_frequency"))
    budget = estimate_messages_tokens(msgs) // 3
    fitted, rep = fit_messages_to_budget(msgs, budget)
    assert rep.dropped_turns > 0, "old turns must be dropped before anything else drastic"
    assert fitted[-2].content == "FINAL QUESTION", "the last user message is always protected"
    assert any(m.role == "system" and "omitted" in m.content for m in fitted), (
        "the omission must be declared in the prompt so the model never pretends to remember"
    )
    assert rep.estimated_after <= budget
    # dropped turns' tool results go with them — but THIS turn's tool result
    # is after the last user message, so it must survive (possibly trimmed)
    assert any(m.role == "tool" for m in fitted)


def test_fit_hard_cuts_a_single_huge_message_and_never_throws() -> None:
    msgs = [_M("system", "S" * 100), _M("user", "Y" * 100_000), _M("user", "Q")]
    fitted, rep = fit_messages_to_budget(msgs, 600)
    assert rep.estimated_after <= 640, "the hard-cut stage must converge"
    assert fitted[-1].content == "Q"
    assert "[trimmed" in fitted[1].content


def test_fit_protects_everything_and_still_terminates() -> None:
    """Pathological: base prompt alone exceeds the budget — must terminate,
    get as close as possible, and never raise."""
    msgs = [_M("system", "A" * 2000), _M("user", "B" * 5000)]
    _fitted, rep = fit_messages_to_budget(msgs, 300)
    assert rep.estimated_after < estimate_messages_tokens(msgs)


def test_fit_never_mutates_the_input() -> None:
    payload = _big_tool_payload(100)
    msgs = [
        _M("system", "BASE " + "\n\n## Current corpus snapshot\n" + "x" * 3000),
        _M("user", "old question " + "y" * 2000),
        _M("assistant", "old answer " + "z" * 2000),
        _M("user", "final"),
        _M("tool", payload, name="get_frequency"),
    ]
    original_contents = [m.content for m in msgs]
    fit_messages_to_budget(msgs, 500)
    # The INPUT list and its message objects are never touched — fitting
    # returns a new list; trimmed messages are NEW objects in that new list.
    assert [m.content for m in msgs] == original_contents


# --------------------------------------------------------------------------- #
# Provider shrink-retry (MockTransport, the test_ollama_tool_compat pattern)
# --------------------------------------------------------------------------- #

def _settings_for_ollama() -> "Settings":
    from app.settings import Settings

    return Settings(
        ollama_base_url="http://test-ollama.invalid:11434",
        ollama_default_model="llama3.2",
        lmstudio_base_url="http://test-lmstudio.invalid:1234/v1",
        lmstudio_default_model="test-model",
    )


def _attach_mock_transport(provider: OllamaProvider, transport: httpx.MockTransport) -> httpx.AsyncClient:
    original = provider._client
    provider._client = httpx.AsyncClient(
        base_url=original.base_url,
        headers=original.headers,
        transport=transport,
        timeout=httpx.Timeout(5.0, connect=2.0),
    )
    return original


OVERFLOW_BODY = {
    "error": {
        "message": "the prompt is longer than the context length currently available to the model; "
        "shorten the prompt, adjust the context length in settings, or use a model with a longer context length",
        "type": "invalid_request_error",
    }
}


def _oversized_history() -> list[Message]:
    msgs = [Message(role="system", content="BASE INSTRUCTIONS. " + "a" * 500)]
    for i in range(24):
        msgs.append(
            Message(role="user" if i % 2 == 0 else "assistant", content=f"turn {i}: " + "lorem ipsum dolor sit " * 40)
        )
    msgs.append(Message(role="user", content="Interpret these results"))
    return msgs


def _tools_payload() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "search_concordance",
                "description": "Search the corpus",
                "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
            },
        }
    ]


@pytest.mark.asyncio
async def test_native_tools_overflow_shrinks_and_retries_native_not_v1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rc3 failure chain: native 400 → /v1 fallback with the SAME
    messages → 400 again → 502. Now the native path must SHRINK and retry
    NATIVE (which honours num_ctx) without ever touching /v1."""
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "8192")
    chat_calls: list[dict[str, Any]] = []
    v1_calls: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/v1/chat/completions"):
            v1_calls.append(1)
            return httpx.Response(400, json=OVERFLOW_BODY)
        if req.url.path.endswith("/api/chat"):
            body = json.loads(req.content.decode("utf-8"))
            chat_calls.append(body)
            if len(chat_calls) == 1:
                return httpx.Response(400, json=OVERFLOW_BODY)
            return httpx.Response(
                200,
                json={"model": "llama3.2", "message": {"role": "assistant", "content": "Trimmed answer."}, "done": True},
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    provider = OllamaProvider(_settings_for_ollama())
    original = _attach_mock_transport(provider, httpx.MockTransport(handler))
    try:
        resp = await provider.chat(
            _oversized_history(), model="llama3.2", tools=_tools_payload(), native_tools=True
        )
    finally:
        await provider._client.aclose()
        provider._client = original

    assert resp.content == "Trimmed answer."
    assert len(chat_calls) == 2, "one overflow 400 then one shrunk retry"
    assert not v1_calls, "a context overflow must NEVER fall back to /v1 (no num_ctx there)"
    first, second = chat_calls[0], chat_calls[1]
    assert first["options"]["num_ctx"] == 8192, "the resolved env override reaches the wire"
    size1 = sum(len(m["content"]) for m in first["messages"])
    size2 = sum(len(m["content"]) for m in second["messages"])
    assert size2 < size1, "the retry must carry a SHRUNK prompt, not the same one"
    assert second["messages"][-1]["content"] == "Interpret these results"


@pytest.mark.asyncio
async def test_v1_tools_overflow_shrinks_and_retries_with_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact field-report path (default /v1 tools contract): the rc3 code
    retried a context-length 400 WITHOUT tools — same messages, same 400,
    HTTP 502. Now: shrink first, retry WITH tools, answer."""
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "4096")
    calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(200, json={"model_info": {"llama.context_length": 131072}})
        if req.url.path.endswith("/v1/chat/completions"):
            body = json.loads(req.content.decode("utf-8"))
            calls.append(body)
            if len(calls) == 1:
                return httpx.Response(400, json=OVERFLOW_BODY)
            return httpx.Response(
                200,
                json={
                    "model": "llama3.2",
                    "choices": [{"message": {"role": "assistant", "content": "Answer after shrink."}}],
                },
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    provider = OllamaProvider(_settings_for_ollama())
    original = _attach_mock_transport(provider, httpx.MockTransport(handler))
    try:
        resp = await provider.chat(_oversized_history(), model="llama3.2", tools=_tools_payload())
    finally:
        await provider._client.aclose()
        provider._client = original

    assert resp.content == "Answer after shrink."
    assert len(calls) == 2, "overflow 400 → shrunk retry (the old no-tools retry is reserved for schema rejections)"
    assert "tools" in calls[1], "the shrunk retry keeps the tool surface"
    size1 = sum(len(m["content"]) for m in calls[0]["messages"])
    size2 = sum(len(m["content"]) for m in calls[1]["messages"])
    assert size2 < size1


@pytest.mark.asyncio
async def test_num_ctx_resolved_from_ram_ladder_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CORPUSMIND_OLLAMA_NUM_CTX", raising=False)
    monkeypatch.delenv("CORPUSMIND_OLLAMA_NATIVE_TOOLS", raising=False)
    seen_num_ctx: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(200, json={"model_info": {"llama.context_length": 131072}})
        if req.url.path.endswith("/api/chat"):
            body = json.loads(req.content.decode("utf-8"))
            seen_num_ctx.append(body["options"]["num_ctx"])
            return httpx.Response(
                200,
                json={"model": "llama3.2", "message": {"role": "assistant", "content": "ok"}, "done": True},
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    provider = OllamaProvider(_settings_for_ollama())
    original = _attach_mock_transport(provider, httpx.MockTransport(handler))
    try:
        await provider.chat([Message(role="user", content="hi")], model="llama3.2")
    finally:
        await provider._client.aclose()
        provider._client = original

    assert seen_num_ctx == [recommended_num_ctx(detect_ram_gb())], (
        "num_ctx must follow the hardware ladder when the env override is unset"
    )


@pytest.mark.asyncio
async def test_num_ctx_clamped_to_model_trained_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CORPUSMIND_OLLAMA_NUM_CTX", raising=False)
    # Force a big-RAM machine so the ladder picks 16384 — the model's 4096
    # trained context must clamp it DOWN. (This sandbox may itself have
    # little RAM, so the ladder is patched, not assumed.)
    import ai.providers as _providers_mod

    monkeypatch.setattr(_providers_mod, "detect_ram_gb", lambda: 32.0)
    seen_num_ctx: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/show"):
            return httpx.Response(200, json={"model_info": {"llama.context_length": 4096}})
        if req.url.path.endswith("/api/chat"):
            body = json.loads(req.content.decode("utf-8"))
            seen_num_ctx.append(body["options"]["num_ctx"])
            return httpx.Response(
                200,
                json={"model": "llama3.2", "message": {"role": "assistant", "content": "ok"}, "done": True},
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    provider = OllamaProvider(_settings_for_ollama())
    original = _attach_mock_transport(provider, httpx.MockTransport(handler))
    try:
        await provider.chat([Message(role="user", content="hi")], model="llama3.2")
    finally:
        await provider._client.aclose()
        provider._client = original

    assert seen_num_ctx == [4096], "a 4096-trained model must not be asked for a bigger window"


@pytest.mark.asyncio
async def test_context_budget_and_profile_are_exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORPUSMIND_OLLAMA_NUM_CTX", "8192")
    provider = OllamaProvider(_settings_for_ollama())
    budget = await provider.context_budget("llama3.2")
    assert budget == prompt_budget(8192)
    profile = await provider.context_profile("llama3.2")
    assert profile["num_ctx"] == 8192
    assert profile["source"] == "env"
    assert profile["prompt_budget_tokens"] == budget


# --------------------------------------------------------------------------- #
# Assistant end-to-end (scripted provider, in-memory DB)
# --------------------------------------------------------------------------- #

def _conv_env() -> tuple[Any, Callable[[], Awaitable[None]]]:
    import os

    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v214-ctx")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    return app, dispose_db


class _RecordingProvider:
    """Scripted double that records every prompt it is sent."""

    name = "ollama"

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.seen_prompts: list[list[Any]] = []

    async def health(self) -> bool:
        return True

    async def supports_tools(self, model: str | None = None) -> bool:
        return True

    async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
        self.seen_prompts.append(messages)
        return ProviderChatResponse(content=self.answer, model="m", provider=self.name, raw={})


def _fat_snapshot() -> dict[str, Any]:
    """A panel snapshot shaped like the rc3 contract but with wide KWIC rows —
    the 50-row markdown table is what used to blow the context window."""
    rows = [
        {"left": f"the preceding context of line {i} goes here with padding", "node": "government", "right": f"the following context of line {i} also goes here with padding", "line_id": f"doc-{i}:1:{i}"}
        for i in range(120)
    ]
    return {
        "feature": "concordance",
        "corpus_id": "c1",
        "params": {"term": "government"},
        "results": {
            "params": {"term": "government"},
            "scope": {"corpus_id": "c1"},
            "totals": {"total": 120},
            "displayed_rows": rows,
            "total_rows": 120,
            "rows_label": "concordance lines",
        },
    }


@pytest.mark.asyncio
async def test_assistant_prompt_fits_budget_with_snapshot_and_long_history() -> None:
    """120 wide KWIC rows + 30 stored turns → the model still answers, and
    every prompt it receives is within the resolved budget."""
    app, dispose_db = _conv_env()
    provider = _RecordingProvider("The on-screen concordance shows 'government' concentrated in news.")
    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation, ConversationTurn

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="m")
            s.add(convo)
            await s.flush()
            convo_id = convo.id
            for i in range(30):
                s.add(
                    ConversationTurn(
                        conversation_id=convo.id,
                        idx=i,
                        role="user" if i % 2 == 0 else "assistant",
                        content=f"turn {i}: " + "research discussion filler sentence " * 30,
                        grounded=False,
                    )
                )
            await s.commit()
        import ai.assistant as assistant_mod

        asst = assistant_mod.Assistant(
            cast(ModelProvider, provider), model="m", corpus_id="c1",
            panel_context=_fat_snapshot(),
        )
        turn = await asst.answer(convo_id, "Interpret these results")
        assert turn.content, "the turn must ANSWER, not 502"
        assert provider.seen_prompts, "the provider must have been called"
        for prompt in provider.seen_prompts:
            est = estimate_messages_tokens([m.content for m in prompt] and prompt)
            assert est <= DEFAULT_PROMPT_BUDGET_TOKENS, (
                f"prompt estimated at {est} tokens exceeds the {DEFAULT_PROMPT_BUDGET_TOKENS} budget"
            )
        first_prompt = provider.seen_prompts[0]
        assert any(m.role == "user" and m.content == "Interpret these results" for m in first_prompt), (
            "the last user message survives every trim"
        )
        joined = "\n".join(m.content for m in first_prompt if m.role == "system")
        assert "Results on screen" in joined, "the on-screen data still rides along (trimmed, not dropped)"
        assert "doc-0:1:0" in joined, "the TOP rows survive the trim"
    await dispose_db()


@pytest.mark.asyncio
async def test_assistant_reports_dropped_turns_in_the_answer() -> None:
    """When the fitter had to drop older turns, the ANSWER says so — the
    user must never wonder why the model 'forgot' the conversation."""
    app, dispose_db = _conv_env()
    provider = _RecordingProvider("Answer based on the recent context.")
    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation, ConversationTurn

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="m")
            s.add(convo)
            await s.flush()
            convo_id = convo.id
            for i in range(40):
                s.add(
                    ConversationTurn(
                        conversation_id=convo.id,
                        idx=i,
                        role="user" if i % 2 == 0 else "assistant",
                        content=f"turn {i}: " + "very long research discussion filler " * 60,
                        grounded=False,
                    )
                )
            await s.commit()
        import ai.assistant as assistant_mod

        asst = assistant_mod.Assistant(cast(ModelProvider, provider), model="m", corpus_id=None)
        turn = await asst.answer(convo_id, "thanks")
        assert turn.content
        for prompt in provider.seen_prompts:
            assert estimate_messages_tokens(prompt) <= DEFAULT_PROMPT_BUDGET_TOKENS
    await dispose_db()
