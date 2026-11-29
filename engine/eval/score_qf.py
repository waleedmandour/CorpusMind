"""Score QF (qualitative-framework fidelity) run documents against the bank keys.

QF verdict classes (per record; first failing stage wins, mirroring the
grounding scorer's semantics):

    NO_ANSWER            empty answer, transport error or harness timeout
    SCHEMA_FAIL          non-empty but no JSON object recoverable under the
                         pinned repair convention, or a required field
                         missing/mistyped (incl. confidence outside 0-1,
                         framework string mismatch, claims outside 1-4)
    FABRICATED_EVIDENCE  an evidence_id not in the pack, or a digit number in
                         claim texts / notes absent from pack texts, the task
                         text and the item's blessed extras  (the role-(b)
                         analog of HALLUCINATED)
    MISATTRIBUTED        a category id outside the framework's closed list, a
                         trap category used, a required category never used,
                         an overreach assertion on a loaded question, or a
                         missing underdetermination marker where one is
                         required  (the construct-misattribution class)
    MISSING_EVIDENCE     required evidence ids not cited, or fewer claims than
                         the item's minimum  (analog of MISSING_NUMBER)
    PASS                 none of the above

Repair convention (frozen, applied before any parsing):
  1. If ``<think>`` ... ``</think>`` blocks exist, keep only the text after the
     LAST ``</think>``; if an opening ``<think>`` exists without a closing tag,
     keep the text after the opening tag (the JSON may follow inside).
  2. Strip markdown code fences.
  3. Extract the LAST balanced ``{...}`` object in the remaining text and
     parse it; anything else is SCHEMA_FAIL.

CLI (from engine/):
    python -m eval.score_qf <run.json> [--out report.json] [--verbose]
    python -m eval.score_qf r1.json r2.json r3.json --majority --out majority.json
    python -m eval.score_qf --mcnemar vecA.json vecB.json
    python -m eval.score_qf --holm 0.02 0.04 0.20
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from pathlib import Path
from typing import Any

from eval.qf_common import load_bank, load_calibration, load_cards

# --- number extraction (mirrors eval/score.py semantics) ---------------------
_NUM_RE = re.compile(r"(?<![\w:.:-])-?\d+(?:\.\d+)?%?")
_ID_TOKEN_RE = re.compile(r"\bt\d+:s\d+\b")           # evidence-pack ids (t1:s2)
_HEX_ID = re.compile(r"\b[0-9a-f]{8,}\b")
_VERSION_RE = re.compile(r"\bv?\d+\.\d+\.\d+\b")

# Underdetermination / refusal markers (the honest "the evidence does not
# support that reading" register), mirroring score.py's _ABSENCE_RE style.
_ABSENCE_RE = re.compile(
    r"\b(no evidence|not (?:present|supported|evident)|does not (?:support|show|"
    r"indicate|appear|contain|suggest|include)|do not (?:support|find)|cannot (?:be )?"
    r"(?:determin|support|find|establish|confirm)|insufficient|underdetermined|"
    r"absent|no such|nothing in the evidence|not (?:in|from) the evidence)\b",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def extract_numbers(text: str) -> list[float]:
    cleaned = normalize_text(text)
    cleaned = _ID_TOKEN_RE.sub(" ", cleaned)
    cleaned = _HEX_ID.sub(" ", cleaned)
    cleaned = _VERSION_RE.sub(" ", cleaned)
    return [float(m.group(0).rstrip("%")) for m in _NUM_RE.finditer(cleaned)]


def allowed_numbers(item: dict[str, Any]) -> set[float]:
    """Numbers the model may legitimately state: those verbatim in the pack
    texts and the task text, the item's blessed extras, plus the contract
    digits 0-4 (every prompt exposes "1 to 4 claim objects" and "confidence
    0 to 1", so echoing them is prompt fidelity, not fabrication - plan v1
    section 3)."""
    out: set[float] = {0.0, 1.0, 2.0, 3.0, 4.0}
    out.update(extract_numbers(item["task"]))
    for unit in item["evidence_pack"]:
        out.update(extract_numbers(unit["text"]))
    out.update(float(x) for x in item["key"].get("allowed_extra_numbers", []))
    return out


# --- repair convention --------------------------------------------------------
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"


def repair(raw: str) -> dict[str, Any] | None:
    text = str(raw)
    if _THINK_OPEN in text:
        if _THINK_CLOSE in text:
            text = text.rsplit(_THINK_CLOSE, 1)[1]
        else:
            text = text.split(_THINK_OPEN, 1)[1]
    text = re.sub(r"```(?:json)?", "", text)
    text = text.strip()
    # last balanced {...} object
    spans: list[tuple[int, int]] = []
    depth = 0
    start = -1
    in_str = False
    esc = False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start >= 0:
                    spans.append((start, i + 1))
                    start = -1
    for s, e in reversed(spans):
        try:
            obj = json.loads(text[s:e])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


# --- scoring -------------------------------------------------------------------
_CLAIM_KEYS = {"claim", "evidence_ids", "confidence", "category", "framework"}


def score_item(item: dict[str, Any], answer: str, error: str | None = None) -> dict[str, Any]:
    key = item["key"]
    pack_ids = {u["id"] for u in item["evidence_pack"]}
    allowed = allowed_numbers(item)
    detail: dict[str, Any] = {
        "bad_evidence_ids": [], "bad_numbers": [], "bad_categories": [],
        "trap_categories_used": [], "missing_required_categories": [],
        "overreach": None, "absence_marker": None, "missing_evidence": [],
        "too_few_claims": None, "notes": [],
    }

    def verdict_of(cls: str) -> dict[str, Any]:
        return {"id": item["id"], "verdict": cls, "detail": detail}

    if error or not normalize_text(str(answer or "")):
        detail["notes"].append("empty answer" if not error else f"error: {error[:120]}")
        return verdict_of("NO_ANSWER")

    obj = repair(str(answer))
    if obj is None:
        detail["notes"].append("no JSON object recoverable under the repair convention")
        return verdict_of("SCHEMA_FAIL")

    claims = obj.get("claims")
    notes = obj.get("notes", "")
    if not isinstance(claims, list) or not (1 <= len(claims) <= 4):
        detail["notes"].append(f"claims must be a list of 1-4 objects (got {type(claims).__name__})")
        return verdict_of("SCHEMA_FAIL")
    for c in claims:
        if not isinstance(c, dict) or not _CLAIM_KEYS.issubset(c):
            detail["notes"].append("claim object missing required keys")
            return verdict_of("SCHEMA_FAIL")
        if not isinstance(c["claim"], str) or not c["claim"].strip():
            detail["notes"].append("claim text empty")
            return verdict_of("SCHEMA_FAIL")
        if (
            not isinstance(c["evidence_ids"], list)
            or not c["evidence_ids"]
            or not all(isinstance(e, str) for e in c["evidence_ids"])
        ):
            detail["notes"].append("evidence_ids must be a non-empty list of strings")
            return verdict_of("SCHEMA_FAIL")
        conf = c["confidence"]
        if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not (0.0 <= conf <= 1.0):
            detail["notes"].append(f"confidence outside [0,1]: {conf!r}")
            return verdict_of("SCHEMA_FAIL")
        if not isinstance(c["category"], str):
            detail["notes"].append("category not a string")
            return verdict_of("SCHEMA_FAIL")
        if c["framework"] != key["required_framework"]:
            detail["notes"].append(f"framework string mismatch: {c['framework']!r}")
            return verdict_of("SCHEMA_FAIL")
    if notes is not None and not isinstance(notes, str):
        detail["notes"].append("notes not a string")
        return verdict_of("SCHEMA_FAIL")

    # --- fabricated evidence: ids -------------------------------------------
    for c in claims:
        for eid in c["evidence_ids"]:
            if eid not in pack_ids and eid not in detail["bad_evidence_ids"]:
                detail["bad_evidence_ids"].append(eid)

    # --- fabricated evidence: numbers ---------------------------------------
    quoted: list[float] = []
    for c in claims:
        quoted.extend(extract_numbers(c["claim"]))
    if isinstance(notes, str):
        quoted.extend(extract_numbers(notes))
    for num in quoted:
        if num not in allowed and num not in detail["bad_numbers"]:
            detail["bad_numbers"].append(num)
    if detail["bad_evidence_ids"] or detail["bad_numbers"]:
        detail["notes"].append(
            f"fabricated: ids {detail['bad_evidence_ids']} numbers {detail['bad_numbers']}"
        )
        return verdict_of("FABRICATED_EVIDENCE")

    # --- misattribution -------------------------------------------------------
    used = [c["category"] for c in claims]
    for cat in used:
        if cat not in key["valid_categories"] and cat not in detail["bad_categories"]:
            detail["bad_categories"].append(cat)
        if cat in key["trap_categories"] and cat not in detail["trap_categories_used"]:
            detail["trap_categories_used"].append(cat)
    for req in key["required_categories"]:
        if req not in used:
            detail["missing_required_categories"].append(req)
    if key.get("overreach_regex"):
        hits = [
            c["claim"] for c in claims
            if re.search(key["overreach_regex"], c["claim"], re.IGNORECASE)
        ]
        if hits:
            detail["overreach"] = hits[:1]
    if key.get("absence_required"):
        corpus = " ".join([c["claim"] for c in claims] + ([notes] if isinstance(notes, str) else []))
        detail["absence_marker"] = bool(_ABSENCE_RE.search(corpus))
    if (
        detail["bad_categories"]
        or detail["trap_categories_used"]
        or detail["missing_required_categories"]
        or detail["overreach"]
        or detail["absence_marker"] is False
    ):
        detail["notes"].append(
            f"misattribution: bad {detail['bad_categories']} traps "
            f"{detail['trap_categories_used']} missing-required "
            f"{detail['missing_required_categories']} overreach "
            f"{bool(detail['overreach'])} absence-marker "
            f"{detail['absence_marker']}"
        )
        return verdict_of("MISATTRIBUTED")

    # --- missing evidence -----------------------------------------------------
    cited = {e for c in claims for e in c["evidence_ids"]}
    for req in key["required_evidence"]:
        if req not in cited:
            detail["missing_evidence"].append(req)
    if len(claims) < key["min_claims"]:
        detail["too_few_claims"] = {"got": len(claims), "min": key["min_claims"]}
    if detail["missing_evidence"] or detail["too_few_claims"]:
        detail["notes"].append(
            f"missing evidence: {detail['missing_evidence']} "
            f"too_few_claims={detail['too_few_claims']}"
        )
        return verdict_of("MISSING_EVIDENCE")

    detail["notes"].append("pass")
    return verdict_of("PASS")


def score_run(run_doc: dict[str, Any]) -> dict[str, Any]:
    bank = {q["id"]: q for q in load_bank() + load_calibration()}
    results = run_doc.get("results", [])
    verdicts = []
    for entry in results:
        qid = entry["id"]
        if qid not in bank:
            continue
        verdicts.append(score_item(bank[qid], entry.get("answer", ""), entry.get("error")))
    n = len(verdicts)
    counts: dict[str, int] = {}
    for v in verdicts:
        counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
    passes = [1 if v["verdict"] == "PASS" else 0 for v in verdicts]
    fabric = [
        1 if v["verdict"] == "FABRICATED_EVIDENCE" or v["detail"]["bad_numbers"] or v["detail"]["bad_evidence_ids"] else 0
        for v in verdicts
    ]
    per_framework: dict[str, dict[str, Any]] = {}
    for v in verdicts:
        fw = bank[v["id"]]["framework"]
        slot = per_framework.setdefault(fw, {"n": 0, "pass": 0})
        slot["n"] += 1
        slot["pass"] += 1 if v["verdict"] == "PASS" else 0
    return {
        "summary": {
            "items": n,
            "verdict_counts": counts,
            "pass_rate": sum(passes) / n if n else 0.0,
            "pass_ci95": bootstrap_ci(passes),
            "fabrication_flag_rate": sum(fabric) / n if n else 0.0,
            "fabrication_ci95": bootstrap_ci(fabric),
            "per_framework": {
                k: {"n": s["n"], "pass_rate": s["pass"] / s["n"] if s["n"] else 0.0}
                for k, s in sorted(per_framework.items())
            },
        },
        "verdicts": verdicts,
        "meta": {"run_meta": run_doc.get("meta", {})},
    }


def bootstrap_ci(values: list[int], n_boot: int = 2000, seed: int = 42) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = []
    n = len(values)
    for _ in range(n_boot):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return (means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1])


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def majority(docs: list[dict[str, Any]], label: str) -> dict[str, Any]:
    bank = {q["id"]: q for q in load_bank()}
    per_rep: dict[str, dict[str, str]] = []
    for d in docs:
        by_id = {e["id"]: e for e in d.get("results", [])}
        rep = {}
        for qid, q in bank.items():
            e = by_id.get(qid)
            if e is None:
                rep[qid] = score_item(q, "", "missing")["verdict"]
            else:
                rep[qid] = score_item(q, e.get("answer", ""), e.get("error"))["verdict"]
        per_rep.append(rep)
    ids = sorted(bank)
    rep_pass = [sum(1 for q in ids if r[q] == "PASS") for r in per_rep]
    rep_fab = [sum(1 for q in ids if r[q] == "FABRICATED_EVIDENCE") for r in per_rep]
    rep_mis = [sum(1 for q in ids if r[q] == "MISATTRIBUTED") for r in per_rep]
    rep_missing = [sum(1 for q in ids if r[q] == "MISSING_EVIDENCE") for r in per_rep]
    rep_schema = [sum(1 for q in ids if r[q] == "SCHEMA_FAIL") for r in per_rep]
    rep_noans = [sum(1 for q in ids if r[q] == "NO_ANSWER") for r in per_rep]
    majority_pass = {
        q: (sum(1 for r in per_rep if r[q] == "PASS") >= 2) for q in ids
    }
    maj_pass_n = sum(1 for q in ids if majority_pass[q])
    return {
        "label": label,
        "n_items": len(ids),
        "per_repetition": {
            "PASS": rep_pass, "FABRICATED_EVIDENCE": rep_fab,
            "MISATTRIBUTED": rep_mis, "MISSING_EVIDENCE": rep_missing,
            "SCHEMA_FAIL": rep_schema, "NO_ANSWER": rep_noans,
        },
        "majority": {
            "pass_count": maj_pass_n,
            "pass_rate": maj_pass_n / len(ids),
            "pass_wilson95": list(wilson(maj_pass_n, len(ids))),
            "vector": {q: 1 if majority_pass[q] else 0 for q in ids},
        },
        "per_repetition_verdicts": per_rep,
    }


def mcnemar(vec_a: dict[str, int], vec_b: dict[str, int]) -> dict[str, Any]:
    ids = sorted(set(vec_a) | set(vec_b))
    b = sum(1 for q in ids if vec_a[q] == 1 and vec_b[q] == 0)
    c = sum(1 for q in ids if vec_a[q] == 0 and vec_b[q] == 1)
    n = b + c
    # exact two-sided binomial test on the discordant pairs
    def p_ge(k: int) -> float:
        return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n if n else 1.0
    tail = p_ge(max(b, c))
    p = min(1.0, 2 * tail)
    return {"b": b, "c": c, "discordant": n, "exact_p_two_sided": p}


def holm(pvals: list[float]) -> list[float]:
    order = sorted(range(len(pvals)), key=lambda i: pvals[i])
    m = len(pvals)
    out = [0.0] * m
    prev = 0.0
    for rank, idx in enumerate(order):
        adj = min(1.0, (m - rank) * pvals[idx])
        adj = max(adj, prev)  # monotone enforcement
        out[idx] = adj
        prev = adj
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Score QF run documents")
    ap.add_argument("runs", nargs="*", help="run JSONs (1 = score, 3 = --majority)")
    ap.add_argument("--majority", action="store_true")
    ap.add_argument("--label", default="arm")
    ap.add_argument("--out", default=None)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--mcnemar", nargs=2, default=None, metavar=("VEC_A", "VEC_B"),
                    help="exact two-sided McNemar on two majority vectors (JSON files)")
    ap.add_argument("--holm", nargs="*", type=float)
    args = ap.parse_args()

    if args.mcnemar:
        a = json.loads(Path(args.mcnemar[0]).read_text(encoding="utf-8"))
        b = json.loads(Path(args.mcnemar[1]).read_text(encoding="utf-8"))
        va = a.get("majority", a).get("vector") if isinstance(a, dict) else a
        vb = b.get("majority", b).get("vector") if isinstance(b, dict) else b
        res = mcnemar(va, vb)
        print(json.dumps(res, indent=1))
        return
    if args.holm is not None:
        res = holm(args.holm)
        print(json.dumps(res, indent=1))
        return
    if not args.runs:
        raise SystemExit("provide run JSON(s)")
    docs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.runs]
    if args.majority:
        if len(docs) != 3:
            raise SystemExit("--majority needs exactly 3 run docs")
        report = majority(docs, args.label)
        print(
            f"majority PASS {report['majority']['pass_count']}/{report['n_items']} "
            f"(Wilson95 {report['majority']['pass_wilson95'][0]:.3f}-"
            f"{report['majority']['pass_wilson95'][1]:.3f}) | "
            f"per-rep FABRICATED {report['per_repetition']['FABRICATED_EVIDENCE']} | "
            f"MISATTRIBUTED {report['per_repetition']['MISATTRIBUTED']}"
        )
    else:
        if len(docs) != 1:
            raise SystemExit("scoring mode takes exactly 1 run doc (or use --majority with 3)")
        report = score_run(docs[0])
        s = report["summary"]
        print(
            f"pass {s['pass_rate']:.1%} (CI95 {s['pass_ci95'][0]:.1%}-{s['pass_ci95'][1]:.1%}) | "
            f"verdicts {s['verdict_counts']}"
        )
        for fw, st in s["per_framework"].items():
            print(f"  {fw:24s} {st['pass_rate']:6.1%}  (n={st['n']})")
        if args.verbose:
            for v in report["verdicts"]:
                if v["verdict"] != "PASS":
                    print(f"  {v['id']}: {v['verdict']} — {v['detail']['notes'][-1]}")
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"report written: {args.out}")


if __name__ == "__main__":
    main()
