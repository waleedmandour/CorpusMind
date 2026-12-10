"""v2.0.7 — the curated Ollama catalogue swaps Qwen 2.5 for IBM Granite 4.2.

Field request: "consider adding IBM Granite models (Granite 4.2 3b) and
delete Qwen 2.5 ones". The three qwen2.5 cards (3b, 7b, coder-3b) leave the
catalogue; granite4.2:3b takes over the multilingual 3B slot (recommended).
Card metadata verified against ollama.com/library/granite4.2 (+ /tags) and
IBM's Granite 4.2 announcement on 2026-12-10; the engine sends think:false
to every Ollama model, so Granite's built-in thinking mode stays off and no
<think> text can leak into assistant answers.

Qwen3 handling in ai/providers.py (think-stripping, VL detection) and the
Lens companion's vision catalogues are provider capability concerns, NOT
catalogue cards — deliberately untouched, as are the r8 LM Studio fixtures.
"""
from __future__ import annotations

from api.system import RECOMMENDED_OLLAMA_MODELS


def _names() -> set[str]:
    return {m["name"] for m in RECOMMENDED_OLLAMA_MODELS}


def test_qwen25_cards_are_gone() -> None:
    names = _names()
    assert not any("qwen2.5" in n for n in names), sorted(names)


def test_granite42_3b_card_present_and_verified() -> None:
    card = next(m for m in RECOMMENDED_OLLAMA_MODELS if m["name"] == "granite4.2:3b")
    assert card["size"] == "2.2 GB"
    assert card["size_bytes"] == 2200000000
    assert card["params"] == "3B"
    assert card["ram"] == "4 GB"
    assert card["task"] == "text"
    # Takes over the multilingual 3B slot the qwen2.5:3b card held.
    assert card["recommended"] is True
    # Granite 4.x multilingual coverage includes Arabic (IBM model card).
    assert "ar" in card["languages"]
    assert card["url"] == "https://ollama.com/library/granite4.2:3b"
    # The thinking-mode disclosure is part of the card: users must be able
    # to see how the engine runs the model.
    assert "think:false" in card["description"]


def test_catalogue_cards_stay_wellformed() -> None:
    required = {
        "name", "size", "size_bytes", "params", "ram",
        "description", "languages", "recommended", "task",
    }
    names = [m["name"] for m in RECOMMENDED_OLLAMA_MODELS]
    assert len(names) == len(set(names)), "duplicate card names"
    for m in RECOMMENDED_OLLAMA_MODELS:
        missing = required - set(m)
        assert not missing, f"{m['name']}: missing {sorted(missing)}"
        assert m["task"] in ("text", "embedding")
        assert m["size_bytes"] > 0


def test_non_qwen_cards_untouched() -> None:
    names = _names()
    for model in (
        "llama3.2:3b", "llama3.2:1b", "phi3.5:3.8b", "gemma2:2b", "mistral:7b",
        "aya:8b", "gemma3:1b", "gemma3:4b", "gemma3:12b",
        "gemma4:12b-it-qat", "gemma4:e2b", "gemma4:e4b", "gemma4:12b",
        "bge-m3", "nomic-embed-text",
    ):
        assert model in names, f"{model} disappeared from the catalogue"
