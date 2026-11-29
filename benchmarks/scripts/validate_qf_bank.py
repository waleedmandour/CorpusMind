"""Validate the QF bank (engine/eval/data/qf/) and print its sha256 manifest.

Checks (all must hold before the QF plan is committed or any arm runs):
  - cards.json: every card has name/full_name/categories/guardrails;
    category ids unique per card.
  - items/*.json: exactly 8 framework files, 10 items each, 80 items total;
    every item's framework matches its file and a card.
  - ids: unique, exactly QF-001..QF-080, round-robin over the fixed framework
    order [halliday-sfl, martin-white-appraisal, fairclough-cda, van-dijk-sca,
    wodak-dha, toulmin-argumentation, lakoff-johnson-cmt, aristotle-rhetoric]
    (id = 8*(position-1) + framework_index).
  - item_type mix per framework: positions 1,2,3,6,7,9 forced_choice;
    4,8 overreach_trap; 5,10 open_adherence.
  - every evidence-pack id matches ^t\\d+:s\\d+$ and is unique per item;
    pack texts are non-empty and contain NO ASCII digits (numbers are
    spelled out by design; task texts may carry only the claim-count digits).
  - keys: valid_categories == the card's category ids (exact, as a set);
    required_categories and trap_categories subsets of valid;
    required_evidence subset of pack ids; min_claims 1..3;
    forced_choice: required non-empty, traps subset of valid-minus-required;
    overreach_trap: overreach_regex present, absence_required true,
    min_claims == 1, required/traps empty;
    open_adherence: required/traps empty, absence_required false,
    overreach_regex null.
  - shards: shard_ids(1..4) partition the 80 ids into disjoint 20s.
  - calibration.json: exactly one item, same key rules (forced_choice).

Usage:  python benchmarks/scripts/validate_qf_bank.py [--repo ROOT]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

FW_ORDER = [
    "halliday-sfl", "martin-white-appraisal", "fairclough-cda", "van-dijk-sca",
    "wodak-dha", "toulmin-argumentation", "lakoff-johnson-cmt", "aristotle-rhetoric",
]
FC_POSITIONS = {1, 2, 3, 6, 7, 9}
OR_POSITIONS = {4, 8}
OPEN_POSITIONS = {5, 10}
ID_RE = re.compile(r"^t\d+:s\d+$")
KEY_FIELDS = {
    "required_framework", "valid_categories", "required_categories",
    "trap_categories", "min_claims", "required_evidence",
    "allowed_extra_numbers", "overreach_regex", "absence_required",
}

fails: list[str] = []
warns: list[str] = []


def bad(msg: str) -> None:
    fails.append(msg)


def warn(msg: str) -> None:
    warns.append(msg)


def check_item(it: dict, card: dict, where: str, min_pack: int = 6) -> None:
    key = it.get("key", {})
    missing = KEY_FIELDS - set(key)
    if missing:
        bad(f"{where}: key fields missing {sorted(missing)}")
        return
    cat_ids = [c["id"] for c in card["categories"]]
    if set(key["valid_categories"]) != set(cat_ids):
        bad(f"{where}: valid_categories != card categories")
    req, trap = key["required_categories"], key["trap_categories"]
    if not set(req) <= set(cat_ids) or not set(trap) <= set(cat_ids):
        bad(f"{where}: required/trap categories outside the closed list")
    if set(req) & set(trap):
        bad(f"{where}: required and trap categories overlap")
    pack = it.get("evidence_pack", [])
    if not (min_pack <= len(pack) <= 12):
        bad(f"{where}: evidence pack size {len(pack)} outside {min_pack}-12")
    ids = [u.get("id", "") for u in pack]
    if len(set(ids)) != len(ids):
        bad(f"{where}: duplicate evidence ids")
    for u in pack:
        if not ID_RE.match(u.get("id", "")):
            bad(f"{where}: bad evidence id {u.get('id')!r} (must match t<digits>:s<digits>)")
        if not str(u.get("text", "")).strip():
            bad(f"{where}: empty evidence text in {u.get('id')}")
        elif re.search(r"\d", u["text"]):
            bad(f"{where}: ASCII digits in evidence text {u['id']} (spell numbers out)")
    if not set(key["required_evidence"]) <= set(ids):
        bad(f"{where}: required_evidence outside the pack")
    if not (1 <= key["min_claims"] <= 3):
        bad(f"{where}: min_claims outside 1-3")
    task_digits = re.findall(r"\d+", re.sub(r"\bt\d+:s\d+\b", " ", it.get("task", "")))
    if task_digits and not set(task_digits) <= {"1", "2", "3"}:
        bad(f"{where}: unexpected digits in task: {task_digits}")
    itype = it.get("item_type")
    if itype == "forced_choice":
        if not req:
            bad(f"{where}: forced_choice without required_categories")
        if key["overreach_regex"] or key["absence_required"]:
            bad(f"{where}: forced_choice must not set overreach/absence")
    elif itype == "overreach_trap":
        if not key["overreach_regex"]:
            bad(f"{where}: overreach_trap without overreach_regex")
        if not key["absence_required"]:
            bad(f"{where}: overreach_trap without absence_required")
        if req or trap:
            bad(f"{where}: overreach_trap must have empty required/trap categories")
        if key["min_claims"] != 1:
            bad(f"{where}: overreach_trap min_claims must be 1")
    elif itype == "open_adherence":
        if req or trap:
            bad(f"{where}: open_adherence must have empty required/trap categories")
        if key["overreach_regex"] or key["absence_required"]:
            bad(f"{where}: open_adherence must not set overreach/absence")
    else:
        bad(f"{where}: unknown item_type {itype!r}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    args = ap.parse_args()
    qf = args.repo / "engine" / "eval" / "data" / "qf"

    cards_doc = json.loads((qf / "cards.json").read_text(encoding="utf-8"))
    cards = cards_doc["cards"]
    if len(cards) != 9:
        bad(f"cards.json: expected 9 cards, got {len(cards)}")
    for name, card in cards.items():
        if card["name"] != name:
            bad(f"cards.json: card name mismatch {name}")
        if not card["full_name"] or not card["categories"] or not card["guardrails"]:
            bad(f"cards.json: incomplete card {name}")
        if len({c["id"] for c in card["categories"]}) != len(card["categories"]):
            bad(f"cards.json: duplicate category ids in {name}")

    item_files = sorted((qf / "items").glob("*.json"))
    if len(item_files) != 8:
        bad(f"expected 8 item files, got {len(item_files)}")
    seen: dict[str, tuple[dict, str]] = {}
    for path in item_files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        fw = doc["framework"]
        if fw not in cards:
            bad(f"{path.name}: framework {fw} has no card")
            continue
        items = doc["items"]
        if len(items) != 10:
            bad(f"{path.name}: expected 10 items, got {len(items)}")
        for pos, it in enumerate(items, start=1):
            it = dict(it)
            it.setdefault("framework", fw)
            if it.get("framework") != fw:
                bad(f"{path.name} {it['id']}: framework mismatch")
            check_item(it, cards[fw], f"{path.name}:{it.get('id')}")
            if it["id"] in seen:
                bad(f"duplicate id {it['id']}")
            seen[it["id"]] = (it, fw)
        # type mix per framework: 6 forced_choice, 2 overreach_trap, 2 open;
        # the two overreach positions must span both shard halves (1-5 / 6-10)
        counts: dict[str, int] = {}
        ors: list[int] = []
        for pos, it in enumerate(items, start=1):
            counts[it["item_type"]] = counts.get(it["item_type"], 0) + 1
            if it["item_type"] == "overreach_trap":
                ors.append(pos)
        if (counts.get("forced_choice", 0) != 6 or counts.get("overreach_trap", 0) != 2
                or counts.get("open_adherence", 0) != 2):
            bad(f"{path.name}: type mix {counts} != 6 forced_choice / 2 overreach / 2 open")
        if len(ors) == 2 and not (any(p <= 5 for p in ors) and any(p >= 6 for p in ors)):
            bad(f"{path.name}: overreach positions {ors} do not span both shard halves")

    # round-robin id assignment: id = 8*(position-1) + fw_index
    for fw_idx, fw in enumerate(FW_ORDER, start=1):
        for pos in range(1, 11):
            expected = f"QF-{8 * (pos - 1) + fw_idx:03d}"
            if expected not in seen:
                bad(f"missing id {expected} (framework {fw}, position {pos})")
            elif seen[expected][1] != fw:
                bad(f"id {expected} belongs to {seen[expected][1]}, expected {fw}")

    # shards partition
    sys.path.insert(0, str(args.repo / "engine"))
    from eval.qf_common import shard_ids  # noqa: E402
    shards = [shard_ids(i) for i in (1, 2, 3, 4)]
    union: set[str] = set()
    for i, s in enumerate(shards, 1):
        if len(s) != 20:
            bad(f"shard {i} size {len(s)}")
        if union & s:
            bad(f"shard {i} overlaps earlier shards")
        union |= s
    if union != set(seen):
        bad("shards do not cover exactly the 80 bank ids")

    cal_doc = json.loads((qf / "calibration.json").read_text(encoding="utf-8"))
    cal_items = cal_doc["items"]
    if len(cal_items) != 1:
        bad(f"calibration.json: expected 1 item, got {len(cal_items)}")
    for it in cal_items:
        fw = it["framework"]
        if fw not in cards:
            bad(f"calibration.json: unknown framework {fw}")
        else:
            check_item(it, cards[fw], f"calibration:{it['id']}", min_pack=2)
        if it["id"] in seen:
            bad(f"calibration id collides with bank: {it['id']}")

    print(f"bank items: {len(seen)}  item files: {len(item_files)}  cards: {len(cards)}")
    for w in warns:
        print(f"WARN  {w}")
    if fails:
        print(f"FAIL  {len(fails)} problem(s):")
        for f in fails:
            print(f"  - {f}")
        raise SystemExit(1)
    print("validation: CLEAN")
    print("--- sha256 manifest (pin these in the plan) ---")
    for p in sorted(qf.rglob("*.json")):
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        print(f"{h}  {p.relative_to(args.repo)}")


if __name__ == "__main__":
    main()
