"""v2.0.8 defects B1 + B2 — node resolution and the tools gate.

B1 (field report: 'Give me insights on the collocations of government'
computed collocations for node "insights"): _salient_terms picked the
question scaffolding ("insights", "Interpret", "Run") as the node because
the stopword strip kept content-ish words from the prompt, not the target.
The resolution order is now: node from the UI → quoted term →
"collocates/collocations of X" (English AND Arabic forms) → ask the user.
Never guess.

B2 (field report: "Please show me the collocations of X" ran WITHOUT
tools): _user_message_needs_tools checked the tool-free patterns
("please", "explain", "what does", "ok", "help me") FIRST, so any polite
analysis request was routed to the tool-less path and answered
ungrounded. Analysis keywords (including متلازمات / تلازمات "collocations"
and تكرار "repetition/frequency") must be checked BEFORE the tool-free
patterns.

These tests are pure-function tests (no DB, no provider) plus scripted-
provider end-to-end tests for B3+ (in-memory DB, no real model).
"""
from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ai.providers import ChatResponse as ProviderChatResponse
from ai.providers import ModelProvider

if TYPE_CHECKING:
    from stats.service import CollocationResult

from ai.assistant import (
    _plan_auto_tools,
    _resolve_collocation_node,
    _user_message_needs_tools,
)


def _swap_execute_tool(mod: Any, fake: Any) -> Any:
    """Swap ai.assistant's module-level execute_tool hook for a fake and
    return the original (the tests patch the hook, not the call sites)."""
    orig = mod.execute_tool
    mod.execute_tool = fake
    return orig


# --------------------------------------------------------------------------- #
# B1 — node resolution order
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "message,expected",
    [
        # The field report verbatim: "insights" must never win.
        ("Give me insights on the collocations of government", "government"),
        ("Interpret the collocations of government", "government"),
        # Plain collocates-of phrasing
        ("collocates of government", "government"),
        ("What are the collocations of 'climate change'?", "climate change"),
        ("Run the collocates of \"human rights\"", "human rights"),
    ],
)
def test_node_resolution_en(message: str, expected: str) -> None:
    assert _resolve_collocation_node(message) == expected


@pytest.mark.parametrize(
    "message,expected",
    [
        ("ما هي متلازمات كلمة الحكومة؟", "الحكومة"),
        ("أعطني متلازمات كلمة الحكومة", "الحكومة"),
        ("متلازمات الحكومة", "الحكومة"),
        ("التلازمات الدلالية لكلمة سيادة", "سيادة"),
        ("ما هي تلازمات كلمة \"التنمية\"؟", "التنمية"),
    ],
)
def test_node_resolution_ar(message: str, expected: str) -> None:
    assert _resolve_collocation_node(message) == expected


def test_ui_node_fills_when_the_message_names_nothing() -> None:
    """v2.0.11: a TYPED word beats the on-screen word — the panel's node
    only fills the gap when the message names nothing (was: UI rank 1)."""
    assert _resolve_collocation_node(
        "collocates please", ui_node="policy"
    ) == "policy"
    assert _resolve_collocation_node(
        "collocations of government", ui_node="policy"
    ) == "government"


def test_quoted_term_wins_over_pattern() -> None:
    assert _resolve_collocation_node(
        "collocations of government, focus on \"policy\""
    ) == "policy"


def test_unresolvable_node_returns_none() -> None:
    """'Otherwise ask the user. Never guess.' — no node, no quoted term,
    no collocations-of pattern → None (and no auto collocation plan)."""
    assert _resolve_collocation_node("Give me insights on the collocations") is None
    assert _resolve_collocation_node("hello") is None


def test_auto_plan_uses_resolved_node_not_scaffolding() -> None:
    """_plan_auto_tools (the deterministic fallback) must run
    compute_collocations with the RESOLVED node — never "insights"/"Run"."""
    plans = _plan_auto_tools("Give me insights on the collocations of government")
    coll = [p for p in plans if p[0] == "compute_collocations"]
    assert coll, "collocation intent must plan compute_collocations"
    assert coll[0][1]["node"] == "government"


def test_auto_plan_skips_collocation_without_node() -> None:
    """No resolvable node → the plan must NOT guess a compute_collocations
    call (the model is instead told to ask the user — see answer())."""
    plans = _plan_auto_tools("Give me insights on the collocations")
    assert all(name != "compute_collocations" for name, _ in plans)


def test_salient_terms_no_longer_returns_scaffolding() -> None:
    """Root-cause guard: the old stopword strip kept 'insights'/'Interpret'
    from 'Give me insights on the collocations of government'."""
    from ai.assistant import _salient_terms

    terms = _salient_terms("Give me insights on the collocations of government")
    assert "insights" not in [t.lower() for t in terms]


# --------------------------------------------------------------------------- #
# B2 — analysis keywords before the tool-free patterns
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "message",
    [
        "Please show me the collocations of government",
        "Please give me insights on the collocations of government",
        "Explain the collocations of government",
        "What does the collocates list of government look like?",
        "ok then show me the frequency of desarrollo",
        "help me find the collocates of سيادة",
        # Arabic analysis keywords
        "من فضلك ما هي متلازمات كلمة الحكومة",
        "اشرح لي متلازمات كلمة سيادة",
        "ما هو تكرار كلمة الحكومة",
    ],
)
def test_polite_analysis_requests_still_need_tools(message: str) -> None:
    assert _user_message_needs_tools(message) is True, (
        "analysis keywords must be checked BEFORE the tool-free patterns "
        "(please/explain/what does/ok/help me)"
    )


@pytest.mark.parametrize(
    "message",
    [
        "hello",
        "thanks, that helped",
        "what can you do?",
        "explain what log-likelihood means",
        "who are you",
        "مرحبا",
        "شكرا لك",
    ],
)
def test_conversational_turns_stay_tool_free(message: str) -> None:
    assert _user_message_needs_tools(message) is False


# --------------------------------------------------------------------------- #
# B3 — tool-call argument sanitization
# --------------------------------------------------------------------------- #


def test_sanitize_overwrites_corpus_id_and_target_corpus_id() -> None:
    """'Always overwrite corpus_id/target_corpus_id with the active corpus' —
    the model's own guess (or a stale id from memory) must never win."""
    from ai.assistant import _sanitize_tool_args

    args, err = _sanitize_tool_args(
        "compute_collocations",
        {"corpus_id": "WRONG", "node": "government"},
        active_corpus_id="cid-1",
    )
    assert err is None
    assert args["corpus_id"] == "cid-1"

    args, err = _sanitize_tool_args(
        "compute_keyness",
        {"target_corpus_id": "WRONG", "reference_corpus_id": "ref-keep"},
        active_corpus_id="cid-1",
    )
    assert err is None
    assert args["target_corpus_id"] == "cid-1"
    assert args["reference_corpus_id"] == "ref-keep"  # not the active corpus


def test_sanitize_drops_unknown_args_and_coerces_numeric_strings() -> None:
    from ai.assistant import _sanitize_tool_args

    args, err = _sanitize_tool_args(
        "compute_collocations",
        {"node": "government", "window": "5", "min_freq": 3, "hack_extra": "{}"},
        active_corpus_id="cid-1",
    )
    assert err is None
    assert args == {"corpus_id": "cid-1", "node": "government", "window": 5, "min_freq": 3}

    args, _ = _sanitize_tool_args("search_concordance", {"limit": "10"}, "cid-1")
    assert args == {"corpus_id": "cid-1", "limit": 10}


def test_sanitize_missing_node_gives_readable_error() -> None:
    from ai.assistant import _sanitize_tool_args

    args, err = _sanitize_tool_args("compute_collocations", {}, "cid-1")
    assert args == {"corpus_id": "cid-1"}
    assert err and "node" in err.lower(), (
        "the error must tell the user (and the model) that a node word is needed"
    )


@pytest.mark.asyncio
async def test_tool_call_args_sanitized_end_to_end() -> None:
    """A scripted provider emits compute_collocations with a wrong corpus_id,
    window='5' and an unknown argument — the engine must force the active
    corpus id, coerce the numeric string and drop the unknown key before
    execute_tool runs."""
    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v208b3")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    recorded: list[dict[str, object]] = []

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        recorded.append({"name": name, "args": dict(args)})
        return {"node": args.get("node"), "window": args.get("window"),
                "measures": [], "top_collocates": [{"collocate": "policy", "O": 4}]}

    class _ToolCallProvider:
        name = "ollama"

        def __init__(self) -> None:
            self.calls: list[list[str]] = []
            self._n = 0

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return True

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            self.calls.append([m.role for m in messages])
            self._n += 1
            if self._n == 1:
                return ProviderChatResponse(
                    content="", model="fake-chat-model", provider=self.name,
                    raw={"choices": [{"message": {"tool_calls": [{
                        "function": {
                            "name": "compute_collocations",
                            "arguments": json.dumps({
                                "corpus_id": "WRONG", "node": "government",
                                "window": "5", "hack_extra": "x",
                            }),
                        },
                    }]}}]},
                )
            return ProviderChatResponse(
                content="GROUNDED ANSWER", model="fake-chat-model",
                provider=self.name, raw={},
            )

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="fake-chat-model")
            s.add(convo)
            await s.commit()
            convo_id = convo.id

        import ai.assistant as assistant_mod
        provider = _ToolCallProvider()
        asst = assistant_mod.Assistant(cast(ModelProvider, provider), model="fake-chat-model", corpus_id="cid-real")
        orig_exec = _swap_execute_tool(assistant_mod, _fake_execute_tool)
        try:
            turn = await asst.answer(convo_id, "collocations of government")
        finally:
            _swap_execute_tool(assistant_mod, orig_exec)

        # the first recorded call is the corpus snapshot; find the tool call
        coll_calls = [r for r in recorded if r["name"] == "compute_collocations"]
        assert len(coll_calls) == 1
        args = coll_calls[0]["args"]
        assert isinstance(args, dict)
        assert args["corpus_id"] == "cid-real", "active corpus must overwrite the model's id"
        assert args["window"] == 5 and isinstance(args["window"], int)
        assert "hack_extra" not in args
        assert turn.grounded is False or turn.grounded is True  # B6 pins this
    await dispose_db()


# --------------------------------------------------------------------------- #
# B4 — panel settings reach compute_collocations (numbers match the panel)
# --------------------------------------------------------------------------- #


def test_collocation_tool_schema_has_panel_params() -> None:
    from ai.tools import TOOL_SCHEMAS

    spec = next(s for s in TOOL_SCHEMAS if s["function"]["name"] == "compute_collocations")
    props = spec["function"]["parameters"]["properties"]
    for key in ("level", "span_left", "span_right", "pos_exclude", "stopword_list_id", "normalize_arabic"):
        assert key in props, f"compute_collocations schema must expose {key}"


def test_collocation_tool_defaults_to_word_level() -> None:
    """v2.0.10 item 1.0: the assistant tool default is back to "word" (the
    v2.0.9 contract) — the B4 "lemma" default ran every assistant collocation
    call at lemma level and the gold re-freeze recorded those outputs. The
    panel still sends level explicitly, so panel numbers keep matching."""
    from ai.tools import TOOL_SCHEMAS

    spec = next(s for s in TOOL_SCHEMAS if s["function"]["name"] == "compute_collocations")
    assert spec["function"]["parameters"]["properties"]["level"]["default"] == "word"


@pytest.mark.asyncio
async def test_auto_ground_collocation_uses_panel_params() -> None:
    """Assistant(analysis_params=...) — the engine-run collocation must carry
    the panel's level/window/span/min_freq/stopwords/POS/normalization."""
    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v208b4")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    recorded: list[dict[str, object]] = []

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        recorded.append({"name": name, "args": dict(args)})
        return {"node": args.get("node"), "window": args.get("window"),
                "measures": [], "top_collocates": [{"collocate": "policy", "O": 4}]}

    class _NoToolCallProvider:
        name = "ollama"

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return True

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            return ProviderChatResponse(
                content="ANSWER", model="fake-chat-model", provider=self.name, raw={},
            )

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="fake-chat-model")
            s.add(convo)
            await s.commit()
            convo_id = convo.id

        import ai.assistant as assistant_mod
        panel = {
            "level": "lemma", "window": 3, "span_left": 2, "span_right": 4,
            "min_freq": 5, "stopword_list_id": None, "pos_exclude": ["DET"],
            "normalize_arabic": True,
        }
        asst = assistant_mod.Assistant(
            cast(ModelProvider, _NoToolCallProvider()), model="fake-chat-model", corpus_id="cid-1",
            node="government", analysis_params=panel,
        )
        orig_exec = _swap_execute_tool(assistant_mod, _fake_execute_tool)
        try:
            await asst.answer(convo_id, "collocations of government")
        finally:
            _swap_execute_tool(assistant_mod, orig_exec)

        coll = [r for r in recorded if r["name"] == "compute_collocations"]
        assert coll, "the engine must run compute_collocations for the request"
        args = coll[0]["args"]
        assert isinstance(args, dict)
        assert args["node"] == "government"
        assert args["level"] == "lemma"
        assert args["window"] == 3 and args["min_freq"] == 5
        assert args["span_left"] == 2 and args["span_right"] == 4
        assert args["pos_exclude"] == ["DET"]
        assert args["normalize_arabic"] is True
    await dispose_db()


def test_tool_wrapper_resolves_stopword_list_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """stopword_list_id ('builtin:en') must resolve to a real stopword set
    inside the tool wrapper, mirroring what the panel does."""
    import asyncio

    import ai.tools as tools_mod

    captured: dict[str, object] = {}

    async def _fake_cc(session: object, cid: str, node: str, **kw: Any) -> CollocationResult:
        captured.update(kw)
        from stats.service import CollocationResult

        return CollocationResult(
            node=node, window=kw.get("window", 5), span_left=kw.get("span_left") or 5,
            span_right=kw.get("span_right") or 5, min_freq=kw.get("min_freq", 3),
            measures=list(kw.get("measures") or []), rows=[], warnings=[],
        )

    monkeypatch.setattr(tools_mod, "compute_collocations", _fake_cc)
    r = asyncio.run(tools_mod._compute_collocations(
        cast(AsyncSession, None),  # no DB: builtin stopword set needs none
        corpus_id="c", node="x", window=5, min_freq=2,
        stopword_list_id="builtin:en",
    ))
    assert r["window"] == 5
    assert captured["level"] == "word", "tool default must be word (v2.0.9 contract, item 1.0)"
    stopword_set = captured["stopword_set"]
    assert stopword_set and "the" in cast("set[str]", stopword_set)


# --------------------------------------------------------------------------- #
# B5 — summarizer handles the real tool result shapes
# --------------------------------------------------------------------------- #


def test_summarize_reads_top_collocates_valid_json() -> None:
    """The collocation tool returns top_collocates (NOT rows) — the old
    summarizer missed it and the default branch cut the JSON mid-way."""
    import json as _json

    from ai.assistant import _summarize_tool_result

    rows = [{"collocate": f"w{i}", "O": 5, "MI": 3.123456789, "log_likelihood": 42.987654321}
            for i in range(30)]
    out = _summarize_tool_result("compute_collocations", {
        "node": "government", "window": 5, "min_freq": 3,
        "measures": ["MI", "log_likelihood"], "top_collocates": rows,
    })
    parsed = _json.loads(out)  # must be VALID json (no mid-string cut)
    assert parsed["node"] == "government"
    assert len(parsed["top_collocates"]) == 20
    assert parsed["showing"].startswith("Top 20 of 30")
    # floats are rounded, not full precision noise
    assert parsed["top_collocates"][0]["MI"] == 3.1235
    assert parsed["top_collocates"][0]["log_likelihood"] == 42.9877


def test_summarize_empty_collocates_says_why() -> None:
    import json as _json

    from ai.assistant import _summarize_tool_result

    out = _summarize_tool_result("compute_collocations", {
        "node": "zzz-nonexistent", "window": 5, "min_freq": 3, "measures": [], "top_collocates": [],
    })
    parsed = _json.loads(out)
    assert parsed["top_collocates"] == []
    assert "zzz-nonexistent" in parsed["note"] and "min_freq" in parsed["note"]


def test_summarize_reads_top_items_and_never_cuts_json() -> None:
    import json as _json

    from ai.assistant import _summarize_tool_result

    # get_frequency returns top_items — the old code fell to the default
    # branch and could cut mid-string.
    out = _summarize_tool_result("get_frequency", {
        "unit": "word", "total_tokens": 99, "total_types": 30, "sttr": 0.91234,
        "top_items": [{"item": f"w{i:02d}", "freq": 100 - i} for i in range(30)],
    })
    parsed = _json.loads(out)
    assert len(parsed["top_items"]) == 20 and parsed["top_items"][0]["item"] == "w00"

    huge = {"blob": ["x" * 200] * 200}  # > 4000 chars, no known keys
    out2 = _summarize_tool_result("ping", huge)
    _json.loads(out2)  # default truncation must stay VALID json


# --------------------------------------------------------------------------- #
# B6 — grounded only when a tool succeeded AND returned data
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result,expect_grounded",
    [
        ({"node": "gov", "window": 5, "measures": [], "top_collocates": [{"collocate": "x", "O": 3}]}, True),
        ({"node": "gov", "window": 5, "measures": [], "top_collocates": []}, False),
        (RuntimeError("tool exploded"), False),
    ],
)
async def test_grounded_requires_success_and_data(
        result: dict[str, object] | RuntimeError, expect_grounded: bool) -> None:
    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v208b6")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        if isinstance(result, Exception):
            raise result
        return result

    class _ToolCallProvider:
        name = "ollama"
        _n = 0

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return True

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            self._n += 1
            if self._n == 1:
                return ProviderChatResponse(
                    content="", model="m", provider=self.name,
                    raw={"choices": [{"message": {"tool_calls": [{
                        "function": {"name": "compute_collocations",
                                     "arguments": json.dumps({"node": "gov"})}}]}}]},
                )
            return ProviderChatResponse(content="ANSWER", model="m", provider=self.name, raw={})

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="m")
            s.add(convo)
            await s.commit()
            convo_id = convo.id
        import ai.assistant as assistant_mod
        asst = assistant_mod.Assistant(cast(ModelProvider, _ToolCallProvider()), model="m", corpus_id="cid-1")
        orig = _swap_execute_tool(assistant_mod, _fake_execute_tool)
        try:
            turn = await asst.answer(convo_id, "collocates of gov")
        finally:
            _swap_execute_tool(assistant_mod, orig)
        assert turn.grounded is expect_grounded
    await dispose_db()


# --------------------------------------------------------------------------- #
# B7 — engine runs the tool; user-message role for non-tool models
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_no_tool_support_results_arrive_as_user_message() -> None:
    """supports_tools=False → the engine runs the collocation itself and the
    results reach the model as a USER message, never role='tool'."""
    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v208b7")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    seen_roles: list[list[str]] = []
    ran_tools: list[str] = []

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        ran_tools.append(name)
        return {"node": args.get("node"), "window": 5, "measures": [],
                "top_collocates": [{"collocate": "policy", "O": 7}]}

    class _NoToolCapProvider:
        name = "ollama"
        _n = 0

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return False

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            seen_roles.append([m.role for m in messages])
            return ProviderChatResponse(content="ANSWER", model="m", provider=self.name, raw={})

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="m")
            s.add(convo)
            await s.commit()
            convo_id = convo.id
        import ai.assistant as assistant_mod
        asst = assistant_mod.Assistant(cast(ModelProvider, _NoToolCapProvider()), model="m", corpus_id="cid-1")
        orig = _swap_execute_tool(assistant_mod, _fake_execute_tool)
        try:
            turn = await asst.answer(convo_id, "collocations of government")
        finally:
            _swap_execute_tool(assistant_mod, orig)
        assert "compute_collocations" in ran_tools, "the ENGINE must run the tool"
        assert turn.grounded is True
        for roles in seen_roles:
            assert "tool" not in roles, "role='tool' must never reach a non-tool model"
        final_roles = seen_roles[-1]
        assert "user" in final_roles
    await dispose_db()
