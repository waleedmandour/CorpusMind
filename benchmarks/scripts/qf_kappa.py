#!/usr/bin/env python3
"""qf_kappa.py - Cohen's kappa + consensus profiles for the QF human-coding layer
(QF plan v1 addendum 1, sections E and F).

Two modes, in the binding order of addendum 1 section G:

  1. Reliability (run BEFORE reading any per-arm result):
       python3 qf_kappa.py --coder1 coder_sheet_C1.csv --coder2 coder_sheet_C2.csv \
           --out kappa_report.json [--md kappa_report.md]
     Prints/reports per dimension: n, % agreement, Cohen's unweighted kappa,
     bootstrap 95% CI (2000 resamples, seed 20261130), the 3x3 confusion table
     and the disagreement packet list.

  2. Profiles (only after adjudication produced consensus.csv):
       python3 qf_kappa.py --coder1 ... --coder2 ... --key coding_key_SECRET.json \
           --consensus consensus.csv --out kappa_report.json [--md kappa_report.md]
     Adds per arm x dimension: n, mean, sd, distribution counts (0/1/2) from the
     consensus sheet. Descriptive only: no p-values, never in the m=5 family.

Coder sheets: header "packet_id,d1,d2" (a trailing comment column is ignored).
Consensus sheet: header "packet_id,d1,d2" = adjudicated final labels.
Stdlib only; never writes to results folders.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from pathlib import Path

DIMS = ("d1", "d2")
LABELS = (0, 1, 2)
BOOT_N = 2000
BOOT_SEED = 20261130


def die(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_sheet(path: Path) -> dict[str, dict[str, int]]:
    if not path.is_file():
        die(f"sheet not found: {path}")
    out: dict[str, dict[str, int]] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows or [c.strip().lower() for c in rows[0][:3]] != ["packet_id", "d1", "d2"]:
        die(f"{path.name}: header must be packet_id,d1,d2(,comment)")
    for ln, row in enumerate(rows[1:], 2):
        if not row or not row[0].strip():
            continue
        pid = row[0].strip()
        vals: dict[str, int] = {}
        for dim, cell in zip(DIMS, row[1:3]):
            cell = (cell or "").strip()
            if cell not in ("0", "1", "2"):
                die(f"{path.name} line {ln}: {dim}={cell!r} must be 0, 1 or 2")
            vals[dim] = int(cell)
        if pid in out:
            die(f"{path.name} line {ln}: duplicate packet_id {pid}")
        out[pid] = vals
    if not out:
        die(f"{path.name}: no coded rows")
    return out


def kappa(a: list[int], b: list[int]) -> tuple[float, float]:
    """Unweighted Cohen's kappa; returns (kappa, observed_agreement)."""
    n = len(a)
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    marg_a = {v: a.count(v) / n for v in LABELS}
    marg_b = {v: b.count(v) / n for v in LABELS}
    pe = sum(marg_a[v] * marg_b[v] for v in LABELS)
    if pe == 1.0:
        return (1.0 if po == 1.0 else 0.0), po
    return (po - pe) / (1.0 - pe), po


def boot_ci(a: list[int], b: list[int]) -> tuple[float, float]:
    rng = random.Random(BOOT_SEED)
    n = len(a)
    vals = []
    for _ in range(BOOT_N):
        idx = [rng.randrange(n) for _ in range(n)]
        k, _ = kappa([a[i] for i in idx], [b[i] for i in idx])
        vals.append(k)
    vals.sort()
    return vals[int(0.025 * BOOT_N)], vals[int(0.975 * BOOT_N) - 1]


def band(k: float) -> str:
    if k < 0.40:
        return "fair-or-worse (addendum 1 E: per-arm profile reported as unreliable coding)"
    if k < 0.60:
        return "moderate"
    if k < 0.80:
        return "substantial"
    return "almost perfect"


def reliability(c1: dict[str, dict[str, int]], c2: dict[str, dict[str, int]]) -> dict:
    if set(c1) != set(c2):
        only1 = sorted(set(c1) - set(c2))
        only2 = sorted(set(c2) - set(c1))
        die(f"packet sets differ: only in C1 {only1[:5]}...; only in C2 {only2[:5]}... "
            "(both coders must code the identical packet set)")
    report: dict = {"n_packets": len(c1), "dimensions": {}}
    pids = sorted(c1)
    for dim in DIMS:
        a = [c1[p][dim] for p in pids]
        b = [c2[p][dim] for p in pids]
        k, po = kappa(a, b)
        lo, hi = boot_ci(a, b)
        conf = {f"{x}-{y}": sum(1 for x2, y2 in zip(a, b) if x2 == x and y2 == y)
                for x in LABELS for y in LABELS}
        dis = [p for p in pids if c1[p][dim] != c2[p][dim]]
        report["dimensions"][dim] = {
            "n": len(pids), "pct_agreement": round(100 * po, 1),
            "kappa": round(k, 4), "kappa_ci95": [round(lo, 4), round(hi, 4)],
            "interpretation_band": band(k), "confusion_c1row_c2col": conf,
            "n_disagreements": len(dis), "disagreement_packet_ids": dis,
        }
    report["changed_labels_note"] = (
        "adjudication (if any) happens AFTER this report is committed; "
        "raw coder sheets are never rewritten (addendum 1 E)")
    return report


def profiles(key: dict, consensus: dict[str, dict[str, int]]) -> dict:
    by_arm: dict[str, list[tuple[str, dict[str, int]]]] = {}
    for entry in key["packets"]:
        pid = entry["packet_id"]
        if pid not in consensus:
            die(f"consensus.csv missing packet {pid}")
        by_arm.setdefault(entry["arm"], []).append((pid, consensus[pid]))
    out: dict = {"per_arm": {}}
    for arm, rows in sorted(by_arm.items()):
        out["per_arm"][arm] = {"n": len(rows), "dimensions": {}}
        for dim in DIMS:
            vals = [v[dim] for _, v in rows]
            n = len(vals)
            mean = sum(vals) / n
            sd = math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1)) if n > 1 else 0.0
            out["per_arm"][arm]["dimensions"][dim] = {
                "n": n, "mean": round(mean, 3), "sd": round(sd, 3),
                "count_0": vals.count(0), "count_1": vals.count(1), "count_2": vals.count(2),
            }
    out["claim_form"] = ("descriptive only; no p-values; never enters the plan v1 "
                         "confirmatory family (m=5); see addendum 1 section F")
    return out


def write_md(path: Path, rep: dict, prof: dict | None) -> None:
    lines = ["# QF human-coding layer - kappa report (addendum 1)", ""]
    d = rep["dimensions"]
    lines += ["| dimension | n | agreement % | kappa | 95% CI | band | disagreements |",
              "|---|---|---|---|---|---|---|"]
    for dim in DIMS:
        x = d[dim]
        ci = x["kappa_ci95"]
        lines.append(f"| {dim} | {x['n']} | {x['pct_agreement']} | {x['kappa']} "
                     f"| [{ci[0]}, {ci[1]}] | {x['interpretation_band'].split(' (')[0]} "
                     f"| {x['n_disagreements']} |")
    lines.append("")
    for dim in DIMS:
        lines.append(f"## {dim} confusion table (rows = C1, cols = C2)")
        lines.append("")
        lines.append("| C1\\C2 | 0 | 1 | 2 |")
        lines.append("|---|---|---|---|")
        for x0 in LABELS:
            cells = [str(d[dim]["confusion_c1row_c2col"][f"{x0}-{y0}"]) for y0 in LABELS]
            lines.append(f"| {x0} | " + " | ".join(cells) + " |")
        lines.append("")
    if prof:
        lines += ["## Per-arm profiles (consensus sheet; descriptive only)", ""]
        lines += ["| arm | n | D1 mean (sd) | D1 0/1/2 | D2 mean (sd) | D2 0/1/2 |",
                  "|---|---|---|---|---|---|"]
        for arm, node in prof["per_arm"].items():
            a = node["dimensions"]["d1"]
            b = node["dimensions"]["d2"]
            lines.append(f"| {arm} | {node['n']} | {a['mean']} ({a['sd']}) "
                         f"| {a['count_0']}/{a['count_1']}/{a['count_2']} "
                         f"| {b['mean']} ({b['sd']}) | {b['count_0']}/{b['count_1']}/{b['count_2']} |")
        lines.append("")
        lines.append(prof["claim_form"])
        lines.append("")
    lines.append("_Blinding disclosure: packets were stripped of identity fields and "
                 "shuffled (fixed seed); models may still be stylistically guessable "
                 "(addendum 1 section C)._")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--coder1", required=True)
    ap.add_argument("--coder2", required=True)
    ap.add_argument("--key", help="coding_key_SECRET.json (enables profile mode)")
    ap.add_argument("--consensus", help="consensus.csv (adjudicated final labels)")
    ap.add_argument("--out", required=True, help="kappa_report.json")
    ap.add_argument("--md", help="optional kappa_report.md")
    args = ap.parse_args()

    c1 = read_sheet(Path(args.coder1))
    c2 = read_sheet(Path(args.coder2))
    rep = reliability(c1, c2)
    prof = None
    if args.key:
        if not args.consensus:
            die("--key given: adjudication first, then pass --consensus consensus.csv "
                "(addendum 1 section G: agreement is read before profiles)")
        key = json.loads(Path(args.key).read_text(encoding="utf-8"))
        cons = read_sheet(Path(args.consensus))
        prof = profiles(key, cons)
    Path(args.out).write_text(json.dumps({"reliability": rep, "profiles": prof},
                                         indent=1), encoding="utf-8")
    if args.md:
        write_md(Path(args.md), rep, prof)
    print(f"packets: {rep['n_packets']}")
    for dim in DIMS:
        x = rep["dimensions"][dim]
        print(f"  {dim}: agreement {x['pct_agreement']}%  kappa {x['kappa']} "
              f"CI {x['kappa_ci95']}  ({x['interpretation_band']})  "
              f"disagreements {x['n_disagreements']}")
    if prof:
        print("  per-arm profiles written (descriptive only)")
    print(f"report: {args.out}" + (f" + {args.md}" if args.md else ""))


if __name__ == "__main__":
    main()
