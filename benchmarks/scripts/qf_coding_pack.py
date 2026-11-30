#!/usr/bin/env python3
"""qf_coding_pack.py - build blinded human-coding packets (QF plan v1 addendum 1).

Reads committed merged QF run artifacts and produces, in --out-dir:
  packets.jsonl           coder-facing blinded packets (P-001.., shuffled, fixed seed)
  coder_sheet_C1.csv      blank coding sheet (packet_id,d1,d2,comment)   [C2 identical]
  pack_manifest.json      publishable summary (item ids, per-arm exclusion counts)
  coding_key_SECRET.json  packet -> (arm, item) mapping; commit ONLY after both
                          coder sheets are committed (addendum 1 section G)

Packet content is exactly what addendum 1 section C specifies: framework card
verbatim, item task + evidence pack, gold key, and the repaired answer text the
committed scorer consumed (eval.score_qf.repair). No identity field travels
with a packet: the arm mapping is kept only in the secret key file.

Usage:
  python3 qf_coding_pack.py --repo /home/user/CorpusMind \
      --res benchmarks/results/user-wsl2-qwen2.5-7b-qf-16384 \
      --res benchmarks/results/user-wsl2-llama3.1-8b-qf-16384 \
      --res benchmarks/results/user-wsl2-granite3.3-8b-qf-16384 \
      --res benchmarks/results/user-wsl2-granite4-tiny-h-qf-16384 \
      --res benchmarks/results/user-wsl2-gemma4-e4b-qf-16384 \
      --out-dir bench-state/qf_coding [--rep 2] [--seed 20261130]

Stdlib only. Never writes to the results folders. Importing the committed
eval.qf_common / eval.score_qf guarantees packets cannot drift from the bank.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path


def die(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def render_response(repaired: dict | None, raw: str) -> tuple[str, bool]:
    """Readable rendering of the answer exactly as the scorer consumed it."""
    if repaired is None:
        return ("(response did NOT parse under the scoring repair convention)\n"
                f"RAW ANSWER:\n{raw.strip()}"), False
    lines: list[str] = []
    for i, c in enumerate(repaired.get("claims", []), 1):
        ids = ", ".join(c.get("evidence_ids", [])) or "(no evidence cited)"
        lines.append(f"claim {i} [{c.get('category')}] {c.get('claim')}")
        lines.append(f"    evidence: {ids} | confidence: {c.get('confidence')}")
    notes = repaired.get("notes")
    if notes:
        lines.append(f"notes: {notes}")
    return "\n".join(lines), True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True, help="CorpusMind checkout root")
    ap.add_argument("--res", required=True, action="append", help="results folder (repeat per arm)")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--rep", type=int, default=2, help="repetition to code (default 2, addendum 1 A)")
    ap.add_argument("--seed", type=int, default=20261130, help="shuffle seed (addendum 1 C)")
    args = ap.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    engine = repo / "engine"
    if not (engine / "eval" / "qf_common.py").is_file():
        die(f"no engine/eval/qf_common.py under {repo}")
    sys.path.insert(0, str(engine))
    from eval.qf_common import load_bank, load_cards  # noqa: E402  (committed loader)
    from eval.score_qf import repair  # noqa: E402  (committed repair convention)

    open_items = sorted((q for q in load_bank()
                         if q.get("item_type") == "open_adherence"),
                        key=lambda q: q["id"])
    if len(open_items) != 16:
        die(f"expected 16 open_adherence items in the bank, found {len(open_items)} "
            "(bank drift? re-check the sha256 manifest in plan v1 section 3)")
    cards = load_cards()

    packets: list[dict] = []
    manifest_arms: dict[str, dict] = {}
    for res_str in args.res:
        res = Path(res_str)
        if not res.is_dir():
            die(f"results folder not found: {res}")
        merged = sorted(res.glob(f"merged/*_r{args.rep}_merged.json"))
        if len(merged) != 1:
            die(f"{res}: expected exactly 1 merged/*_r{args.rep}_merged.json, found {len(merged)}")
        doc = json.loads(merged[0].read_text(encoding="utf-8"))
        arm = doc.get("meta", {}).get("model")
        if not arm:
            die(f"{merged[0]}: meta.model missing")
        by_id = {e.get("id"): e for e in doc.get("results", [])}
        included = 0
        excluded_ids: list[str] = []
        for q in open_items:
            rec = by_id.get(q["id"])
            if rec is None:
                excluded_ids.append(q["id"])
                continue
            raw = rec.get("answer") or ""
            if rec.get("error") or not raw.strip():
                excluded_ids.append(q["id"])
                continue
            rendered, ok = render_response(repair(raw), raw)
            card = cards.get(q["framework"])
            if not card:
                die(f"no card for framework {q['framework']!r} (item {q['id']})")
            packets.append({
                "packet_id": None,          # assigned after shuffling
                "arm": arm,                 # stripped from public packets at write time
                "item_id": q["id"],
                "framework_full_name": card["full_name"],
                "card": card,
                "task": q["task"],
                "evidence_pack": q["evidence_pack"],
                "gold_key": q.get("key", {}),
                "response": rendered,
                "repair_ok": ok,
            })
            included += 1
        manifest_arms[str(arm)] = {
            "results_dir": str(res),
            "merged_file": merged[0].name,
            "included": included,
            "excluded": len(excluded_ids),
            "excluded_item_ids": excluded_ids,
        }
        print(f"  {arm}: included {included}/16, excluded {len(excluded_ids)} "
              f"({', '.join(excluded_ids) if excluded_ids else 'none'})")

    if not packets:
        die("no codable responses found (all arms excluded?)")

    rng = random.Random(args.seed)
    rng.shuffle(packets)
    for i, p in enumerate(packets, 1):
        p["packet_id"] = f"P-{i:03d}"

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    with (out / "packets.jsonl").open("w", encoding="utf-8") as fh:
        for p in packets:
            public = {k: v for k, v in p.items() if k != "arm"}
            fh.write(json.dumps(public, ensure_ascii=False) + "\n")

    for coder in ("C1", "C2"):
        with (out / f"coder_sheet_{coder}.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["packet_id", "d1", "d2", "comment"])
            for p in packets:
                w.writerow([p["packet_id"], "", "", ""])

    manifest = {
        "purpose": "QF plan v1 addendum 1 human-coding layer (publishable; no packet->arm mapping here)",
        "generated_utc": utc(),
        "rep": args.rep,
        "seed": args.seed,
        "n_packets": len(packets),
        "open_adherence_item_ids": [q["id"] for q in open_items],
        "arms": manifest_arms,
    }
    (out / "pack_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    key = {
        "purpose": "SECRET until both coder sheets are committed (addendum 1 sections C and G)",
        "generated_utc": utc(),
        "rep": args.rep,
        "seed": args.seed,
        "packets": [{"packet_id": p["packet_id"], "arm": p["arm"],
                     "item_id": p["item_id"], "repair_ok": p["repair_ok"]}
                    for p in packets],
    }
    (out / "coding_key_SECRET.json").write_text(json.dumps(key, indent=1), encoding="utf-8")

    print(f"packets: {len(packets)} (seed {args.seed}, rep {args.rep})")
    print(f"written to {out}: packets.jsonl, coder_sheet_C1.csv, coder_sheet_C2.csv, "
          "pack_manifest.json, coding_key_SECRET.json")


if __name__ == "__main__":
    main()
