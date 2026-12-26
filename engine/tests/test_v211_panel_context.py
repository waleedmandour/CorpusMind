"""v2.0.10 (Part 3) — panel context: analysis panels publish a transient
context (feature + corpus + submitted settings); the assistant fills MISSING
tool arguments from the matching panel per TOOL_CONTRACTS.panel_*.

Contract being tested (Part 3 of the follow-up prompt):
- every panel-backed tool declares panel_feature + panel_params, and every
  panel param is a real argument of the tool wrapper (a renamed argument
  must fail here, not silently at runtime);
- the message's own values ALWAYS win — the panel only fills gaps;
- a context for a different panel feature is ignored;
- the legacy B1/B4 payload (node + collocation settings) keeps working.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from ai.assistant import Assistant
from ai.tool_contracts import TOOL_CONTRACTS
from ai.tools import TOOL_IMPLS

# ---------------------------------------------------------------- #
# Registry consistency
# ---------------------------------------------------------------- #

@pytest.mark.parametrize("tool", [
    "search_concordance", "compute_collocations", "get_dispersion",
    "get_frequency", "get_ngrams", "compute_keyness", "discourse_analysis",
])
def test_panel_tool_declares_feature_and_params(tool: str) -> None:
    contract = TOOL_CONTRACTS[tool]
    assert contract.panel_feature, f"{tool} must declare a panel feature"
    assert contract.panel_params, f"{tool} must declare panel params"
    wrapper = TOOL_IMPLS[tool]
    varnames = set(inspect.signature(wrapper).parameters)
    missing = [p for p in contract.panel_params if p not in varnames]
    assert not missing, f"{tool}: panel params {missing} are not wrapper arguments"


def test_panel_features_are_unique() -> None:
    feats = [c.panel_feature for c in TOOL_CONTRACTS.values() if c.panel_feature]
    assert len(feats) == len(set(feats)), "two tools claim the same panel feature"


# ---------------------------------------------------------------- #
# Argument filling
# ---------------------------------------------------------------- #

def _assistant(panel_context: dict[str, Any] | None = None, **kw: Any) -> Assistant:
    return Assistant(object(), corpus_id="c1", panel_context=panel_context, **kw)


def test_panel_context_fills_missing_args() -> None:
    a = _assistant({"feature": "dispersion", "corpus_id": "c1",
                    "params": {"term": "government", "level": "lemma"}})
    merged = a._apply_panel_context("get_dispersion", {})
    assert merged == {"term": "government", "level": "lemma"}


def test_message_typed_value_wins() -> None:
    a = _assistant({"feature": "dispersion", "corpus_id": "c1",
                    "params": {"term": "government", "level": "lemma"}})
    merged = a._apply_panel_context("get_dispersion", {"term": "climate"})
    assert merged["term"] == "climate", "the message's term must win"
    assert merged["level"] == "lemma", "the panel still fills what the message left out"


def test_none_message_value_is_filled_by_panel() -> None:
    a = _assistant({"feature": "concordance", "corpus_id": "c1",
                    "params": {"query": "freedom"}})
    merged = a._apply_panel_context("search_concordance", {"query": None})
    assert merged["query"] == "freedom"


def test_wrong_panel_feature_is_ignored() -> None:
    a = _assistant({"feature": "collocations", "corpus_id": "c1",
                    "params": {"node": "government"}})
    merged = a._apply_panel_context("get_dispersion", {})
    assert merged == {}, "a collocations context must not fill a dispersion term"


def test_tool_without_panel_feature_is_untouched() -> None:
    a = _assistant({"feature": "dispersion", "corpus_id": "c1",
                    "params": {"term": "government"}})
    merged = a._apply_panel_context("ping", {})
    assert merged == {}


def test_no_panel_context_leaves_args_alone() -> None:
    a = _assistant(None)
    merged = a._apply_panel_context("get_dispersion", {"term": "climate"})
    assert merged == {"term": "climate"}


def test_keyness_reference_from_panel() -> None:
    """keyness takes reference_corpus_id from the panel (the reference
    selector) when the model did not name one — and still asks when the
    panel has none."""
    a = _assistant({"feature": "keyness", "corpus_id": "c1",
                    "params": {"reference_corpus_id": "c2"}})
    merged = a._apply_panel_context("compute_keyness", {"target_corpus_id": "c1"})
    assert merged == {"target_corpus_id": "c1", "reference_corpus_id": "c2"}

    empty = _assistant({"feature": "keyness", "corpus_id": "c1", "params": {}})
    assert empty._apply_panel_context("compute_keyness", {"target_corpus_id": "c1"}) == {
        "target_corpus_id": "c1"}


# ---------------------------------------------------------------- #
# Legacy B1/B4 payload still works
# ---------------------------------------------------------------- #

def test_legacy_node_and_settings_behave_as_collocations_panel() -> None:
    a = _assistant(None, node="government", analysis_params={"level": "word"})
    merged = a._apply_panel_context("compute_collocations", {})
    assert merged["node"] == "government"
    assert merged["level"] == "word"


def test_legacy_panel_settings_win_over_model_guess_b4() -> None:
    """The documented B4 behaviour is unchanged: collocation panel settings
    WIN over the model's guesses (settings, not the node)."""
    a = _assistant(None, node="government",
                   analysis_params={"level": "word", "window": 3})
    merged = a._apply_panel_context("compute_collocations",
                                    {"node": "climate", "level": "lemma"})
    assert merged["node"] == "climate", "an explicit model node is not overridden"
    assert merged["level"] == "word", "panel settings still win (B4)"


# ---------------------------------------------------------------- #
# API surface
# ---------------------------------------------------------------- #

def test_chat_request_accepts_panel_context() -> None:
    from api.ai import ChatRequest

    req = ChatRequest(
        message="what is the dispersion of this word?",
        panel_context={"feature": "dispersion", "corpus_id": "c1",
                       "params": {"term": "government"}},
    )
    assert req.panel_context is not None
    assert req.panel_context["feature"] == "dispersion"

    legacy = ChatRequest(message="x")
    assert legacy.panel_context is None
