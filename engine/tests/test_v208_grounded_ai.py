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

These tests are pure-function tests (no DB, no provider).
"""
from __future__ import annotations

import pytest

from ai.assistant import (
    _plan_auto_tools,
    _resolve_collocation_node,
    _user_message_needs_tools,
)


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


def test_ui_node_wins_over_everything() -> None:
    """The node from the UI (the analysis panel) is rank 1."""
    assert _resolve_collocation_node(
        "collocations of government", ui_node="policy"
    ) == "policy"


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
