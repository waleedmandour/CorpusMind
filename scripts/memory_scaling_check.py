"""Memory-scaling regression check for spaCy ingestion (post-2.0.3-tag hardening).

WHY
   Before the hardening, spaCy ingestion peak RSS scaled with DOCUMENT size:
   nlp.pipe()'s default batching processed several 900k-char chunks
   concurrently, so a 1.3M-char field document OOM-killed the engine sidecar
   (~3.9 GB RSS, exit 137) on a 4 GB machine. The fix pins
   MAX_CHUNK_CHARS = 300_000 and calls nlp.pipe(..., batch_size=1), which
   should keep peak RSS at the single-chunk level REGARDLESS of document size.

WHAT
   Runs the REAL production ingest path (ingestion.service.ingest_document:
   parse_file -> spaCy pipeline -> Token rows in SQLite) in a child subprocess
   twice — once for a ~300k-char document, once for a ~1.5M-char document —
   and compares the children's peak RSS (resource.getrusage RUSAGE_CHILDREN
   ru_maxrss, KiB on Linux). Each measurement runs in its own fresh parent +
   child pair so the RUSAGE_CHILDREN reading is unambiguous (ru_maxrss of
   RUSAGE_CHILDREN is a max over all waited-for children).

   The assertion is a SCALE-INVARIANCE bound, not an absolute: peak RSS for
   the 1.5M-char document must stay below 1.6x the 300k-char peak. The 1.6x
   slack covers the genuinely linear parts of ingestion (the in-memory
   Token row list, SQLite write buffers) — spaCy's pipeline share must NOT
   scale with document size.

   The child also verifies sentence continuity end-to-end: in the ingested
   document, max(sentence_idx)+1 must equal the number of distinct
   sentence_idx values (no gaps/duplicates across chunk seams). token_idx
   gaps inside sentences are pre-existing behaviour and deliberately NOT
   asserted here.

   Numbers are environment-specific: re-measure on your hardware and treat
   the output as a sanity check, not as constants.

MODES
   --child <chars> --out PATH   Run one ingest of ~<chars> chars; write the
                                result JSON (incl. sentence continuity) to PATH.
   --measure <chars>            Spawn one --child in a subprocess, report its
                                peak RSS (RUSAGE_CHILDREN) as JSON on stdout.
   --compare [--json-dir DIR]   Measure 300k and 1.5M, assert ratio < 1.6,
                                print a summary, exit 0/1.
                                (Also invoked by the slow-marked test
                                tests/test_v203_spacy_chunking.py::
                                test_memory_scaling_scale_invariance when
                                CORPUSMIND_RUN_MEMORY_CHECK=1.)

Run:
    python scripts/memory_scaling_check.py --compare
    CORPUSMIND_RUN_MEMORY_CHECK=1 python -m pytest tests/test_v203_spacy_chunking.py -k memory -q
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "engine"))

SMALL_CHARS = 300_000
LARGE_CHARS = 1_500_000
RATIO_BOUND = 1.6
CHILD_TIMEOUT_S = 1800


def build_document(target_chars: int) -> str:
    """Deterministic English document of ~target_chars chars.

    Sentence-per-sentence English so the spaCy parser produces realistic
    sentence structures; paragraphs of 8 sentences separated by blank lines
    so the paragraph-bounded chunker cuts at paragraph seams.
    """
    sentence = (
        "Study {i} examined the effect of factor {a} on outcome {b} across "
        "sites with careful controls and repeated measurements over time."
    )
    sentences: list[str] = []
    total = 0
    i = 0
    while total < target_chars:
        i += 1
        s = sentence.format(i=i, a=i % 17, b=i % 23)
        sentences.append(s)
        total += len(s) + 1
    paragraphs = [
        " ".join(sentences[j:j + 8]) for j in range(0, len(sentences), 8)
    ]
    return "\n\n".join(paragraphs)


def run_child(chars: int, out_path: Path, db_path: Path, data_dir: Path) -> int:
    """--child mode: one real ingest_document into a temp SQLite DB."""
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    from sqlalchemy import func, select

    from ingestion.service import ingest_document
    from storage.models import Corpus, Project, Token
    from storage.session import dispose_db, get_session, init_db

    result: dict = {"chars": chars}
    try:
        text = build_document(chars)
        result["document_chars"] = len(text)
        t0 = time.perf_counter()

        async def _ingest() -> None:
            await init_db()
            async for session in get_session():
                project = Project(name="memscale")
                session.add(project)
                await session.flush()
                corpus = Corpus(project_id=project.id, name="target", language="en")
                session.add(corpus)
                await session.flush()
                doc = await ingest_document(
                    session, corpus, "memscale.txt", text.encode("utf-8"),
                    language="en",
                )
                await session.commit()
                result["document_id"] = doc.id
                result["elapsed_s"] = round(time.perf_counter() - t0, 2)
                # Sentence continuity across chunk seams (end-to-end, in DB).
                max_idx = await session.scalar(
                    select(func.max(Token.sentence_idx))
                    .where(Token.document_id == doc.id)
                )
                distinct = await session.scalar(
                    select(func.count(func.distinct(Token.sentence_idx)))
                    .where(Token.document_id == doc.id)
                )
                n_tokens = await session.scalar(
                    select(func.count()).select_from(Token)
                    .where(Token.document_id == doc.id)
                )
                result["sentence_idx_max"] = max_idx
                result["sentence_idx_distinct"] = distinct
                result["token_rows"] = n_tokens
                result["continuous"] = (
                    max_idx is not None and distinct is not None
                    and max_idx + 1 == distinct
                )
        asyncio.run(_ingest())
        result["ok"] = bool(result.get("continuous")) and result["token_rows"] > 0
    except Exception as e:  # noqa: BLE001 — report, don't crash silently
        result["ok"] = False
        result["error"] = f"{type(e).__name__}: {e}"
    finally:
        out_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
        try:
            asyncio.run(dispose_db())
        except Exception:
            pass
    return 0 if result.get("ok") else 1


def run_measure(chars: int, json_dir: Path | None) -> dict:
    """--measure mode: spawn ONE child in a fresh subprocess, read its peak RSS."""
    tmp = Path(tempfile.mkdtemp(prefix=f"memscale-{chars}-"))
    out_path = tmp / "child_result.json"
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "engine")}
    cmd = [
        sys.executable, str(Path(__file__).resolve()),
        "--child", str(chars), "--out", str(out_path),
        "--db", str(tmp / "memscale.db"), "--data-dir", str(tmp / "data"),
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True,
                          timeout=CHILD_TIMEOUT_S, cwd=REPO_ROOT)
    wall_s = round(time.perf_counter() - t0, 2)
    if not out_path.exists():
        raise RuntimeError(
            f"child for {chars} chars produced no result JSON\n"
            f"stdout:\n{proc.stdout[-2000:]}\nstderr:\n{proc.stderr[-4000:]}"
        )
    child = json.loads(out_path.read_text(encoding="utf-8"))
    # ru_maxrss of RUSAGE_CHILDREN after waiting for exactly one child = that
    # child's peak RSS (KiB on Linux).
    peak_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    report = {
        "chars": chars,
        "child_peak_rss_kib": peak_kib,
        "child_peak_rss_mib": round(peak_kib / 1024, 1),
        "child_exit_code": proc.returncode,
        "wall_s": wall_s,
        "child": child,
    }
    if json_dir is not None:
        json_dir.mkdir(parents=True, exist_ok=True)
        (json_dir / f"memscale_{chars}.json").write_text(
            json.dumps(report, indent=1), encoding="utf-8"
        )
    return report


def run_compare(json_dir: Path | None) -> int:
    """--compare mode: two measurements, scale-invariance bound, verdict."""
    print(f"CorpusMind memory-scaling check (bound: 1.5M peak < {RATIO_BOUND}x 300k peak)",
          flush=True)
    small = run_measure(SMALL_CHARS, json_dir)
    print(f"  ~{SMALL_CHARS:,}-char doc: peak {small['child_peak_rss_mib']} MiB "
          f"({small['wall_s']}s, tokens={small['child'].get('token_rows')})", flush=True)
    large = run_measure(LARGE_CHARS, json_dir)
    print(f"  ~{LARGE_CHARS:,}-char doc: peak {large['child_peak_rss_mib']} MiB "
          f"({large['wall_s']}s, tokens={large['child'].get('token_rows')})", flush=True)
    ratio = large["child_peak_rss_kib"] / max(1, small["child_peak_rss_kib"])
    ok = (
        small["child_exit_code"] == 0 and large["child_exit_code"] == 0
        and ratio < RATIO_BOUND
    )
    verdict = "PASS" if ok else "FAIL"
    print(f"  ratio large/small = {ratio:.3f} -> {verdict}", flush=True)
    if json_dir is not None:
        json_dir.mkdir(parents=True, exist_ok=True)
        (json_dir / "memscale_report.json").write_text(json.dumps({
            "small": small, "large": large,
            "ratio": round(ratio, 4), "bound": RATIO_BOUND, "verdict": verdict,
        }, indent=1), encoding="utf-8")
        print(f"  report written to {json_dir / 'memscale_report.json'}", flush=True)
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--child", type=int, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--out", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--db", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--data-dir", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--measure", type=int, default=None)
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--json-dir", type=Path, default=None)
    args = ap.parse_args()

    if args.child is not None:
        assert args.out is not None and args.db is not None and args.data_dir is not None
        return run_child(args.child, args.out, args.db, args.data_dir)
    if args.measure is not None:
        print(json.dumps(run_measure(args.measure, args.json_dir), indent=1))
        return 0
    if args.compare:
        return run_compare(args.json_dir)
    ap.error("choose --child / --measure / --compare")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
