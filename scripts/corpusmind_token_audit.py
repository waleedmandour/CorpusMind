#!/usr/bin/env python3
"""CorpusMind token-inflation audit — run against a real corpus DB.

Background (the 2M -> 5M token report): a corpus whose stats said ~2M tokens
grew past 5M stored token rows. Three suspected causes were isolated:

  (1) Recompile accumulation (FIXED in v2.0.8): pre-2.0.8, every recompile
      created a new AnnotationVersion and never deleted the old versions'
      token rows, so each fully-successful recompile DOUBLED the corpus's
      token-table size (2M x 1.25 growth x 2 copies ~= 5M rows).
  (2) Duplicate documents: the same file ingested twice (drag-drop, retry,
      re-upload) double-counts every token.
  (3) Word/RTF conversion residue: invisible bidi controls (RLM/LRM/
      embeddings), RTF hex escapes, and repeated headers/footers inflating
      the tokenized text itself.

This script READ-ONLY scans the SQLite DB and quantifies all three per
corpus, plus phantom whitespace tokens (the pre-2.0.8 cleaning bug) and the
stats-vs-rows honesty gap. It never writes.

Usage:
  python3 corpusmind_token_audit.py [path/to/corpusmind.db]
  (default: auto-detect the engine data dir's corpusmind.db, or
   CORPUSMIND_DB_URL / CORPUSMIND_DATA_DIR environment variables)

Output: a per-corpus table plus a verdict, plain text, exit 0 even when
inflation is found (the verdict text carries the conclusion).
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Invisible bidi controls that leak out of Word/RTF conversions
BIDI_CHARS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
RTF_ESCAPE_RE = r"\\u-?[0-9]{1,6}\s*\?|\\'[0-9a-fA-F]{2}"


def find_db(argv: list[str]) -> Path:
    if argv:
        return Path(argv[0])
    env = os.environ.get("CORPUSMIND_DB_URL", "")
    if env.startswith("sqlite:///"):
        return Path(env[len("sqlite:///"):])
    env_dir = os.environ.get("CORPUSMIND_DATA_DIR", "")
    if env_dir:
        p = Path(env_dir) / "corpusmind.db"
        if p.exists():
            return p
    for cand in (
        Path.home() / ".local/share/corpusmind/corpusmind.db",
        Path.home() / "AppData/Roaming/corpusmind/corpusmind.db",
        Path.home() / "Library/Application Support/corpusmind/corpusmind.db",
        Path("corpusmind.db"),
    ):
        if cand.exists():
            return cand
    raise SystemExit(
        "usage: corpusmind_token_audit.py <path/to/corpusmind.db>\n"
        "(or set CORPUSMIND_DB_URL / CORPUSMIND_DATA_DIR)"
    )


def q(conn: sqlite3.Connection, sql: str, args=()):
    cur = conn.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def text_stats(text: str) -> dict:
    bidi = sum(text.count(c) for c in BIDI_CHARS)
    zwnj = text.count("\u200c")
    # RTF-style escapes surviving conversion
    import re

    rtf = len(re.findall(RTF_ESCAPE_RE, text))
    return {"chars": len(text), "bidi": bidi, "zwnj": zwnj, "rtf_escapes": rtf}


def header_footer_heuristic(texts: list[str]) -> list[str]:
    """Lines that open >= 30% of documents (>= 3 docs) — page-header/footer
    residue from PDF/Word conversions."""
    if len(texts) < 3:
        return []
    first = Counter(t.lstrip().split("\n")[0][:80] for t in texts if t.strip())
    last = Counter(t.rstrip().split("\n")[-1].lstrip()[:80] for t in texts if t.strip())
    hits = []
    for grp, cnt in first.most_common(3):
        if cnt >= max(3, int(0.3 * len(texts))) and len(grp) >= 15:
            hits.append(f"first-line x{cnt}/{len(texts)}: {grp[:60]!r}")
    for grp, cnt in last.most_common(3):
        if cnt >= max(3, int(0.3 * len(texts))) and len(grp) >= 15:
            hits.append(f"last-line x{cnt}/{len(texts)}: {grp[:60]!r}")
    return hits


def audit(conn: sqlite3.Connection) -> None:
    corpora = q(conn, "SELECT id, name, language, stats FROM corpora ORDER BY created_at")
    if not corpora:
        print("No corpora found — nothing to audit.")
        return

    print(f"{'=' * 100}")
    print("CorpusMind token-inflation audit (read-only)")
    print(f"{'=' * 100}")

    for c in corpora:
        cid = c["id"]
        name = c.get("name") or cid
        lang = c.get("language") or "?"
        stats = c.get("stats") or "{}"
        import json

        try:
            stats_d = json.loads(stats) if isinstance(stats, str) else (stats or {})
        except Exception:
            stats_d = {}
        stats_tokens = int(stats_d.get("token_count", 0) or 0)

        docs = q(
            conn,
            "SELECT id, filename, length(cleaned_text) AS len FROM documents WHERE corpus_id=? ORDER BY created_at",
            (cid,),
        )
        versions = q(
            conn,
            "SELECT id, version_label, model_name, token_count, created_at FROM annotation_versions"
            " WHERE corpus_id=? ORDER BY created_at",
            (cid,),
        )
        rows_per_version = {
            v["id"]: q(
                conn,
                "SELECT COUNT(*) AS n FROM tokens WHERE version_id=?",
                (v["id"],),
            )[0]["n"]
            for v in versions
        }
        total_rows = sum(rows_per_version.values())

        print(f"\n--- corpus {name} [{cid}] lang={lang} ---")
        print(f"stats token_count (UI-facing): {stats_tokens:>12,}")
        print(f"documents: {len(docs):>12,}")
        print(f"annotation versions: {len(versions)}")
        for v in versions:
            print(
                f"  {v['version_label']!r:24} {v['model_name'][:40]:42} created {v['created_at']}"
                f"  claimed={v['token_count']:>10,}  actual_rows={rows_per_version[v['id']]:>10,}"
            )
        latest = versions[-1]["id"] if versions else None
        latest_rows = rows_per_version.get(latest, 0)

        print(f"stored token rows (all versions): {total_rows:>12,}")
        print(f"stored token rows (latest only):  {latest_rows:>12,}")
        if stats_tokens and latest_rows:
            ratio = latest_rows / stats_tokens
            print(f"latest-rows / stats-tokens ratio: {ratio:.3f} (1.0 = honest; >1.02 = stats under-report)")

        # ---- Cause 1: stale superseded versions -------------------------
        stale = total_rows - latest_rows
        if len(versions) > 1:
            print(f"\n[cause 1] superseded-version rows (stale, safe to prune): {stale:,}")
            # sample-duplicate check: does an older version duplicate the latest?
            if latest and len(versions) > 1:
                for v in versions[:-1]:
                    dup = q(
                        conn,
                        "SELECT COUNT(*) AS n FROM tokens a JOIN tokens b"
                        " ON a.document_id=b.document_id AND a.sentence_idx=b.sentence_idx"
                        " AND a.token_idx=b.token_idx AND a.text=b.text"
                        " WHERE a.version_id=? AND b.version_id=?",
                        (v["id"], latest),
                    )[0]["n"]
                    a_rows = rows_per_version.get(v["id"], 0)
                    pct = (dup / a_rows * 100) if a_rows else 0
                    print(
                        f"  {v['version_label']!r}: {dup:,} rows duplicated in latest"
                        f" ({pct:.0f}% of its {a_rows:,})"
                        + ("  <- recompile accumulation signature" if pct > 90 else "")
                    )
            if stale > 0:
                print("  v2.0.8+ note: a fully-successful recompile now prunes these automatically;"
                      " running 'Recompile' once on this corpus clears them.")
        else:
            print("[cause 1] single annotation version — no stale-version accumulation")

        # ---- Cause 2: duplicate documents -------------------------------
        dups: list[str] = []
        if docs:
            hashes = defaultdict(list)
            fnames = defaultdict(int)
            for d in docs:
                row = conn.execute(
                    "SELECT cleaned_text FROM documents WHERE id=?", (d["id"],)
                ).fetchone()
                if row and row[0]:
                    hashes[hashlib.sha256(row[0].encode("utf-8", "ignore")).hexdigest()].append(d["filename"])
                fnames[d["filename"]] += 1
            exact = {h: fs for h, fs in hashes.items() if len(fs) > 1}
            same_name = {f: n for f, n in fnames.items() if n > 1}
            for fs in exact.values():
                dups.append(f"identical text: {', '.join(fs[:3])}{' …' if len(fs) > 3 else ''}")
            for f, n in same_name.items():
                dups.append(f"same filename ingested x{n}: {f[:60]}")
        if dups:
            print(f"\n[cause 2] duplicate documents: {len(dups)}")
            for s in dups[:10]:
                print(f"  - {s}")
        else:
            print("[cause 2] no duplicate documents (by identical text or filename)")

        # ---- Cause 3: Word/RTF residue + phantom rows -------------------
        agg = {"bidi": 0, "zwnj": 0, "rtf_escapes": 0}
        phantom = 0
        bidi_in_tokens = 0
        if docs:
            sample = conn.execute(
                "SELECT cleaned_text FROM documents WHERE corpus_id=? ORDER BY created_at",
                (cid,),
            ).fetchall()
            texts = [r[0] or "" for r in sample]
            for t in texts:
                s = text_stats(t)
                agg["bidi"] += s["bidi"]
                agg["zwnj"] += s["zwnj"]
                agg["rtf_escapes"] += s["rtf_escapes"]
            hf = header_footer_heuristic(texts)
            phantom = conn.execute(
                "SELECT COUNT(*) FROM tokens t JOIN documents d ON t.document_id=d.id"
                " WHERE d.corpus_id=? AND trim(t.text)=''",
                (cid,),
            ).fetchone()[0]
            bidi_in_tokens = conn.execute(
                "SELECT COUNT(*) FROM tokens t JOIN documents d ON t.document_id=d.id"
                " WHERE d.corpus_id=? AND (instr(t.text, char(0x200E))>0"
                " OR instr(t.text, char(0x200F))>0 OR instr(t.text, char(0x202B))>0"
                " OR instr(t.text, char(0x202C))>0)",
                (cid,),
            ).fetchone()[0]
        print(f"\n[cause 3] Word/RTF residue across {len(docs)} documents:")
        print(f"  bidi control chars (RLM/LRM/embeddings) in stored text: {agg['bidi']:,}")
        print(f"  ZWNJ (U+200C): {agg['zwnj']:,}  (expected in Persian/Urdu; notable in Arabic/English)")
        print(f"  RTF hex escapes (\\uNNNN? / \\'xx): {agg['rtf_escapes']:,}")
        print(f"  token rows containing a bidi char: {bidi_in_tokens:,}")
        print(f"  phantom whitespace token rows: {phantom:,}  (pre-2.0.8 clean signature; v2.0.8 never stores them)")
        # header/footer hint
        if docs:
            hf = header_footer_heuristic([r[0] or "" for r in sample])
            if hf:
                print("  repeated edge lines (possible headers/footers):")
                for s in hf[:6]:
                    print(f"    - {s}")

        # ---- verdict -----------------------------------------------------
        print("\nverdict:")
        parts = []
        if stale > 0:
            parts.append(f"stale-version accumulation contributes ~{stale:,} removable rows (recompile once on v2.0.8+)")
        if dups:
            parts.append(f"{len(dups)} duplicate document group(s) double-count tokens (dedupe + recompile)")
        if agg["bidi"] > 0:
            parts.append(
                f"{agg['bidi']:,} bidi controls live inside the stored text itself (Clean Corpus ->"
                " 'Strip direction marks', then recompile)"
            )
        if phantom > 0:
            parts.append(f"{phantom:,} phantom whitespace rows (Clean Corpus on v2.0.8+ removes them)")
        if agg["rtf_escapes"] > 0:
            parts.append(f"{agg['rtf_escapes']:,} RTF hex escapes survived conversion (check the source pipeline)")
        if not parts:
            print("  storage matches expectations: no accumulation, no duplicates, no residue detected.")
            if stats_tokens and latest_rows and abs(latest_rows / stats_tokens - 1.0) > 0.05:
                print(f"  (stats/rows mismatch remains: latest rows {latest_rows:,} vs stats {stats_tokens:,})")
        else:
            for i, p in enumerate(parts, 1):
                print(f"  {i}. {p}")

    print(f"\n{'=' * 100}")
    print("Done. The script is read-only; nothing was modified.")


def main() -> None:
    db = find_db(sys.argv[1:])
    if not db.exists():
        raise SystemExit(f"DB not found: {db}")
    print(f"DB: {db} ({db.stat().st_size / 1048576:.1f} MB)")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        audit(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
