"""v2.0.10 item 1.0 — restore "word" as the compute_collocations AI-tool default.

B4 set the tool's ``level`` default to ``"lemma"`` ("Match the analysis
panel") so the assistant's collocation numbers would match the on-screen
panel. Two problems follow from that default:

1. every assistant collocation call ran at LEMMA level even when the user
   asked about a surface word, and the lemma-level scan carries the
   surface/lemma mixing bug fixed separately (Part 1 item 1);
2. the grounding gold re-freeze (B-series, G-030..G-035 + G-080) recorded
   those lemma-level outputs, drifting the frozen values away from v2.0.9.

The assistant default goes back to ``"word"`` — the v2.0.9 contract. The
analysis panel is unaffected: it sends ``level`` explicitly, and the B4
passthrough of panel settings (window, span, min_freq, POS, stopwords,
normalisation) stays.

Pure schema/signature tests — no DB, no provider.
"""
from __future__ import annotations

import inspect

from ai.tools import TOOL_IMPLS, TOOL_SCHEMAS


def _schema_fn(name: str) -> dict:
    for s in TOOL_SCHEMAS:
        if s["function"]["name"] == name:
            return s["function"]
    raise AssertionError(f"missing schema for {name}")


def test_compute_collocations_schema_default_is_word() -> None:
    props = _schema_fn("compute_collocations")["parameters"]["properties"]
    assert "level" in props, "the level parameter must stay exposed (B4 passthrough)"
    assert props["level"]["enum"] == ["word", "lemma"]
    assert props["level"]["default"] == "word"


def test_compute_collocations_dispatcher_default_is_word() -> None:
    fn = TOOL_IMPLS["compute_collocations"]
    assert inspect.signature(fn).parameters["level"].default == "word"
