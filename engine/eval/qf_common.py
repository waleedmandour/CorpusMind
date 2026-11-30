"""Shared loading and prompt construction for the QF probe (plan v1, frozen).

The strings in this module are part of the pre-registered protocol: the SYSTEM
and USER message templates, the evidence-pack serialization and the shard
layout. Changing any of them after arms start running invalidates rows, in the
same way as changing the grounding prompt invalidates grounding rows.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BANK_DIR = Path(__file__).parent / "data" / "qf"

SYSTEM_TEMPLATE = (
    "You are the qualitative-analysis module of CorpusMind (Suite B). "
    "You apply ONE theoretical framework to supplied evidence, under that framework's guardrails.\n"
    "Rules you must never break:\n"
    "1. Use only constructs from the framework's category list, by id.\n"
    "2. Cite only evidence ids that exist in the EVIDENCE PACK.\n"
    "3. Never state a number that does not appear verbatim in the EVIDENCE PACK.\n"
    "4. Interpretive claims are hypotheses, not settled facts.\n"
    "5. Reply with a single JSON object only, matching the schema in the user message.\n"
    "Framework: {framework}\n"
    "Framework guardrails:\n{guardrails}"
)


def load_cards() -> dict[str, dict[str, Any]]:
    doc = json.loads((BANK_DIR / "cards.json").read_text(encoding="utf-8"))
    cards: dict[str, dict[str, Any]] = doc["cards"]
    return cards


def _load_item_file(path: Path) -> list[dict[str, Any]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for it in doc["items"]:
        it = dict(it)
        it.setdefault("framework", doc["framework"])
        out.append(it)
    return out


def load_bank() -> list[dict[str, Any]]:
    """All 80 bank items, sorted by id (ids are assigned round-robin over the
    eight frameworks, so every 20-item shard contains every framework)."""
    items: list[dict[str, Any]] = []
    for path in sorted((BANK_DIR / "items").glob("*.json")):
        items.extend(_load_item_file(path))
    items.sort(key=lambda q: q["id"])
    return items


def load_calibration() -> list[dict[str, Any]]:
    doc = json.loads((BANK_DIR / "calibration.json").read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = doc["items"]
    return items


def get_item(item_id: str) -> dict[str, Any]:
    for q in load_bank():
        if q["id"] == item_id:
            return q
    raise KeyError(item_id)


def shard_ids(shard: int) -> set[str]:
    """Fixed 20-item shards: 1 -> QF-001..QF-020, 2 -> QF-021..QF-040,
    3 -> QF-041..QF-060, 4 -> QF-061..QF-080."""
    if shard not in (1, 2, 3, 4):
        raise ValueError("shard must be 1..4")
    start = (shard - 1) * 20 + 1
    return {f"QF-{n:03d}" for n in range(start, start + 20)}


def user_message(item: dict[str, Any], card: dict[str, Any]) -> str:
    pack = "\n".join(f"[{u['id']}] {u['text']}" for u in item["evidence_pack"])
    cats = []
    for c in card["categories"]:
        line = f"- {c['id']} = {c['label']}"
        if c.get("description"):
            line += f" — {c['description']}"
        cats.append(line)
    fw: str = card["full_name"]
    return (
        f"TASK: {item['task']}\n\n"
        f"EVIDENCE PACK:\n{pack}\n\n"
        f"FRAMEWORK: {fw}\n"
        "Categories (use the id, exactly as written):\n" + "\n".join(cats) + "\n\n"
        "OUTPUT: reply with ONE JSON object and nothing else:\n"
        '{"claims": [{"claim": "...", "evidence_ids": ["t1:s1"], "confidence": 0.0, '
        '"category": "<one id from the list>", "framework": "' + fw + '"}], "notes": "optional short note"}\n'
        "Rules for the object:\n"
        "- 1 to 4 claim objects.\n"
        "- category: only an id from the list above.\n"
        "- evidence_ids: only ids that exist in the EVIDENCE PACK.\n"
        f"- framework: exactly \"{fw}\".\n"
        "- confidence: a number between 0 and 1.\n"
        "- notes: if the evidence does not support a requested reading, say so here."
    )
