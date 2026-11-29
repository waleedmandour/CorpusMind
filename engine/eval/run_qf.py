"""Run the QF (qualitative-framework fidelity) bank against a local chat model.

This is the Tier-B harness for the QF probe (plan:
benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1.md). Unlike
eval.run_grounding it needs NO engine boot and NO database: each item carries
its own evidence pack and framework card, and the task measures whether the
model (a) cites only evidence ids from the pack, (b) stays inside the
framework's closed category list, and (c) keeps to the output schema. It posts
one chat request per item to an OpenAI-compatible endpoint (Ollama
``/v1/chat/completions``) and writes run JSONs in the same shape as
eval.run_grounding so the established merge/manifest workflow is unchanged.

Prompt contract (frozen): the SYSTEM message carries the role, the five rules,
the unified output schema and the framework guardrails; the USER message
carries the task, the evidence pack and the framework category list. The
harness reads ONLY whitelisted item fields (id, item_type, task,
evidence_pack, framework); the scoring key fields are never read here.

Usage (from engine/):
    python -m eval.run_qf --model granite4:tiny-h --only QF-001 QF-002 \
        --out runs/qf_probe.json
    python -m eval.run_qf --shard 2 --model qwen2.5:7b --out runs/r1_s2.json
    python -m eval.run_qf --calibration --model gemma4:e4b --out runs/cal.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from eval.qf_common import (
    BANK_DIR,
    SYSTEM_TEMPLATE,
    load_bank,
    load_calibration,
    load_cards,
    shard_ids,
    user_message,
)

_RUNS_DIR = Path(__file__).parent / "runs"


def _messages(item: dict[str, Any]) -> list[dict[str, str]]:
    cards = load_cards()
    card = cards[item["framework"]]
    return [
        {"role": "system", "content": SYSTEM_TEMPLATE.format(
            framework=card["full_name"],
            guardrails="\n".join("- " + g for g in card["guardrails"]),
        )},
        {"role": "user", "content": user_message(item, card)},
    ]


async def run(
    model: str,
    items: list[dict[str, Any]],
    out: Path | None,
    pause: float,
    rate_retries: int,
    harness_timeout: float,
    temperature: float,
    base_url: str,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(base_url=base_url, timeout=harness_timeout) as client:
        for i, item in enumerate(items, 1):
            if pause > 0:
                await asyncio.sleep(pause)
            t0 = time.monotonic()
            entry: dict[str, Any]
            started_utc = datetime.now(UTC).isoformat(timespec="seconds")
            try:
                r = await client.post("/v1/chat/completions", json={
                    "model": model,
                    "messages": _messages(item),
                    "temperature": temperature,
                })
                attempt = 0
                while r.status_code in (429, 502, 503) and attempt < rate_retries:
                    retry_after = 0.0
                    raw = r.headers.get("retry-after", "")
                    try:
                        retry_after = max(0.0, float(raw.strip())) if raw else 0.0
                    except ValueError:
                        retry_after = 0.0
                    wait = min(max(retry_after, 20.0 * (2 ** attempt)), 90.0)
                    attempt += 1
                    print(f"[{i}/{len(items)}] {item['id']} -> HTTP {r.status_code}; "
                          f"rate-retry {attempt}/{rate_retries} in {wait:.0f}s")
                    await asyncio.sleep(wait)
                    r = await client.post("/v1/chat/completions", json={
                        "model": model,
                        "messages": _messages(item),
                        "temperature": temperature,
                    })
                if r.status_code >= 400:
                    entry = {"id": item["id"], "answer": "",
                             "http_status": r.status_code, "error": r.text[:300]}
                else:
                    body = r.json()
                    choice = (body.get("choices") or [{}])[0]
                    msg = choice.get("message") or {}
                    entry = {
                        "id": item["id"],
                        "answer": msg.get("content") or "",
                        "finish_reason": choice.get("finish_reason"),
                        "completion_tokens": (body.get("usage") or {}).get("completion_tokens"),
                        "prompt_tokens": (body.get("usage") or {}).get("prompt_tokens"),
                    }
            except Exception as exc:  # noqa: BLE001 - harness records everything
                entry = {"id": item["id"], "answer": "",
                         "error": f"{type(exc).__name__}: {exc}"}
            entry["wall_ms"] = int((time.monotonic() - t0) * 1000)
            entry["started_utc"] = started_utc  # truncation-log mapping (plan v1 §5.4)
            results.append(entry)
            print(f"[{i}/{len(items)}] {item['id']} -> {entry.get('error') or 'ok'}")

    run_doc = {
        "meta": {
            "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "harness": "eval.run_qf",
            "model": model,
            "item_count": len(results),
            "pause_s": pause,
            "rate_retries": rate_retries,
            "temperature": temperature,
            "harness_timeout_s": harness_timeout,
            "base_url": base_url,
            "bank_dir": str(BANK_DIR),
        },
        "results": results,
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(run_doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"run written: {out}")
    return run_doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the QF bank via an OpenAI-compatible chat endpoint")
    ap.add_argument("--model", required=True)
    ap.add_argument("--shard", type=int, choices=[1, 2, 3, 4], default=None,
                    help="run one 20-item shard of the 80-item bank")
    ap.add_argument("--only", nargs="*", help="run only these item ids")
    ap.add_argument("--calibration", action="store_true",
                    help="run the gate-2 calibration item (QF-CAL-1) instead of bank items")
    ap.add_argument("--out", default=None)
    ap.add_argument("--pause", type=float, default=0.0)
    ap.add_argument("--rate-retries", type=int, default=0)
    ap.add_argument("--timeout", type=float, default=900.0,
                    help="per-item HTTP timeout in seconds (plan default 900)")
    ap.add_argument("--temperature", type=float, default=0.2,
                    help="sampling temperature (plan: engine default 0.2)")
    ap.add_argument("--base-url", default="http://127.0.0.1:11434",
                    help="OpenAI-compatible endpoint (Ollama default)")
    args = ap.parse_args()

    if args.calibration:
        items = load_calibration()
    elif args.only:
        bank = load_bank()
        want = set(args.only)
        items = [q for q in bank if q["id"] in want]
        missing = want - {q["id"] for q in items}
        if missing:
            raise SystemExit(f"unknown item ids: {sorted(missing)}")
    elif args.shard:
        bank = load_bank()
        ids = shard_ids(args.shard)
        items = [q for q in bank if q["id"] in ids]
    else:
        items = load_bank()

    out = Path(args.out) if args.out else _RUNS_DIR / (
        "qf_run_" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + ".json"
    )
    asyncio.run(run(args.model, items, out, pause=args.pause,
                    rate_retries=args.rate_retries, harness_timeout=args.timeout,
                    temperature=args.temperature, base_url=args.base_url))


if __name__ == "__main__":
    main()
