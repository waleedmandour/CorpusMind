"""post-2.0.4 write-lock regression tests (field report: HTTP 500 while adding
files / changing the tagging set).

ingest_document() used to flush the Document INSERT *before* the (potentially
minutes-long) parse_document() call, holding SQLite's writer lock across the
whole parse. Any concurrent write in that window — e.g. PATCH
/corpora/{cid}/tagset — blocked on the lock, exhausted the 30 s busy timeout,
and surfaced as a bare HTTP 500 "Internal Server Error". Reproduced with a
1.5 MB text: the PATCH failed at exactly 30.1 s while the upload itself
succeeded at 58 s.

These tests pin the fixed ordering: no DB write transaction may be open while
parse_document() runs. They use a FILE-backed database (the :memory: URL the
conftest default shares a single connection, which cannot reproduce lock
contention). parse_document is a SYNCHRONOUS method invoked via
asyncio.to_thread, so the patches below are sync too, using threading events.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient, Response

if TYPE_CHECKING:
    from nlp.general.pipeline import ParsedDocument, SpaCyPipeline

pytestmark = pytest.mark.asyncio

DOC_BYTES = b"hello corpus world " * 50


def _file_db(tmp_path: Path) -> Path:
    """Point the engine at a fresh file-backed DB (real lock semantics)."""
    db = tmp_path / "lock-test.db"
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{db}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    from app.settings import get_settings

    get_settings.cache_clear()
    return db


def _tiny_parsed() -> ParsedDocument:
    """A minimal ParsedDocument so the patched parse still lands rows."""
    from nlp.general.pipeline import ParsedDocument, ParsedSentence, ParsedToken

    tok = ParsedToken(
        text="word", lemma="word", pos="NOUN", pos_fine="NN",
        morph="Number=Sing", dep_head=0, dep_rel="root",
        is_punct=False, is_stop=False,
    )
    return ParsedDocument(sentences=[ParsedSentence(tokens=[tok])])


async def _make_corpus(ac: AsyncClient) -> str:
    r = await ac.post("/api/v1/projects", json={"name": "Lock", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    return str(r.json()["id"])


async def test_no_write_lock_held_during_parse(tmp_path: Path) -> None:
    """While parse_document() runs, another connection must be able to WRITE
    immediately. Before the fix this write blocked behind the ingest's open
    write transaction (the Document INSERT was flushed first)."""
    db = _file_db(tmp_path)
    from app.main import app
    from nlp.general.pipeline import SpaCyPipeline
    from storage.session import dispose_db

    probe_secs: list[float] = []

    def probe_parse(self: SpaCyPipeline, text: str) -> ParsedDocument:
        # Runs in the to_thread worker, exactly where the real parse runs.
        # A separate connection writes RIGHT NOW: with the fix no ingest
        # transaction is open, so this must complete near-instantly (its own
        # busy timeout is 3 s).
        t0 = time.monotonic()
        conn = sqlite3.connect(str(db), timeout=3.0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS lock_probe (id INTEGER PRIMARY KEY, ts REAL)"
            )
            conn.execute("INSERT INTO lock_probe (ts) VALUES (?)", (time.time(),))
            conn.commit()
        finally:
            conn.close()
        probe_secs.append(time.monotonic() - t0)
        return _tiny_parsed()

    orig = SpaCyPipeline.parse_document
    SpaCyPipeline.parse_document = probe_parse  # type: ignore[method-assign]
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", timeout=120,
        ) as ac:
            async with app.router.lifespan_context(app):
                cid = await _make_corpus(ac)
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[("files", ("doc.txt", DOC_BYTES, "text/plain"))],
                )
                assert r.status_code == 200, r.text
                assert len(r.json()) == 1
    finally:
        SpaCyPipeline.parse_document = orig  # type: ignore[method-assign]
        await dispose_db()

    assert probe_secs, "patched parse was never invoked"
    # Before the fix the probe burned its whole 3 s busy timeout and raised
    # OperationalError; with the fix it completes in well under a second.
    assert probe_secs[0] < 2.5, (
        f"write lock still held during parse (probe took {probe_secs[0]:.2f}s)"
    )


async def test_patch_tagset_during_ingest_succeeds(tmp_path: Path) -> None:
    """End-to-end: a tagset change issued while an ingest is parsing must
    return 200, not a bare 500. Before the fix the PATCH sat behind the
    ingest's write lock and died with 'database is locked'."""
    _file_db(tmp_path)
    from app.main import app
    from nlp.general.pipeline import SpaCyPipeline
    from storage.session import dispose_db

    parse_started = threading.Event()
    release_parse = threading.Event()

    def gated_parse(self: SpaCyPipeline, text: str) -> ParsedDocument:
        parse_started.set()
        release_parse.wait(timeout=20)
        return _tiny_parsed()

    orig = SpaCyPipeline.parse_document
    SpaCyPipeline.parse_document = gated_parse  # type: ignore[method-assign]
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", timeout=60,
        ) as ac:
            async with app.router.lifespan_context(app):
                cid = await _make_corpus(ac)

                async def upload() -> Response:
                    return await ac.post(
                        f"/api/v1/corpora/{cid}/documents",
                        files=[("files", ("doc.txt", DOC_BYTES, "text/plain"))],
                    )

                up_task = asyncio.create_task(upload())
                await asyncio.to_thread(parse_started.wait, 10)
                assert parse_started.is_set(), "patched parse never started"
                # The parse is parked mid-flight: the ingest must NOT hold the
                # writer lock here, so this PATCH commits immediately.
                t0 = time.monotonic()
                r = await ac.patch(f"/api/v1/corpora/{cid}/tagset", json={"tagset": "ptb"})
                dt = time.monotonic() - t0
                release_parse.set()
                up = await up_task

                assert r.status_code == 200, (
                    f"PATCH during ingest failed: HTTP {r.status_code} {r.text[:200]}"
                )
                assert dt < 10, f"PATCH blocked {dt:.1f}s behind the ingest"
                assert up.status_code == 200, up.text[:200]
    finally:
        SpaCyPipeline.parse_document = orig  # type: ignore[method-assign]
        await dispose_db()


async def test_multi_file_upload_never_holds_lock_across_parse(tmp_path: Path) -> None:
    """post-2.0.6, gap 2 of the write-lock review: ONE multi-file POST used to
    commit only at request end, so the write transaction opened by file 1's
    Document INSERT stayed open across the parses of files 2..N — the same
    lock-across-parse shape the single-file fix removed, made worse by folder
    upload. Each file must now be committed BEFORE the next file's parse
    starts: an independent connection's write must be instant during EVERY
    parse of the batch, and every uploaded file must appear in the response.
    """
    db = _file_db(tmp_path)
    from app.main import app
    from nlp.general.pipeline import SpaCyPipeline
    from storage.session import dispose_db

    probe_secs: list[float] = []

    def probe_parse(self: SpaCyPipeline, text: str) -> ParsedDocument:
        # Independent-connection write during EVERY parse of the batch.
        # Before the per-file commit, parse #2..N ran inside file 1's open
        # write transaction, so this probe burned its 3 s busy timeout and
        # raised OperationalError; with the fix it completes near-instantly.
        t0 = time.monotonic()
        conn = sqlite3.connect(str(db), timeout=3.0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS lock_probe (id INTEGER PRIMARY KEY, ts REAL)"
            )
            conn.execute("INSERT INTO lock_probe (ts) VALUES (?)", (time.time(),))
            conn.commit()
        finally:
            conn.close()
        probe_secs.append(time.monotonic() - t0)
        return _tiny_parsed()

    orig = SpaCyPipeline.parse_document
    SpaCyPipeline.parse_document = probe_parse  # type: ignore[method-assign]
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", timeout=120,
        ) as ac:
            async with app.router.lifespan_context(app):
                cid = await _make_corpus(ac)
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[
                        ("files", ("doc1.txt", DOC_BYTES, "text/plain")),
                        ("files", ("doc2.txt", DOC_BYTES, "text/plain")),
                        ("files", ("doc3.txt", DOC_BYTES, "text/plain")),
                    ],
                )
                assert r.status_code == 200, r.text
                # Every row present: per-file commits keep predecessors alive
                # even if a later file were to fail.
                assert [d["filename"] for d in r.json()] == ["doc1.txt", "doc2.txt", "doc3.txt"]
    finally:
        SpaCyPipeline.parse_document = orig  # type: ignore[method-assign]
        await dispose_db()

    assert len(probe_secs) == 3, f"expected 3 parses, probe ran {len(probe_secs)}x"
    for i, dt in enumerate(probe_secs, start=1):
        assert dt < 2.5, (
            f"parse #{i} ran with a write transaction open (probe took {dt:.2f}s)"
        )


async def test_recompile_never_holds_write_lock_during_parse(tmp_path: Path) -> None:
    """post-2.0.6, gap 3 of the write-lock review: recompile_corpus() used to
    flush the new AnnotationVersion INSERT before the parse loop, holding the
    writer lock across EVERY document's parse — a tagset change mid-recompile
    hit the same 30 s busy-timeout -> bare HTTP 500 as uploads did. The
    recompile is two-phase now: parse everything with NO transaction open,
    then one bounded write transaction. A concurrent PATCH tagset must
    succeed mid-parse AND survive the recompile's own commit (no clobber
    from the stale request-start snapshot), and the recompiled token rows
    must follow ingestion's storage rules (whitespace skipped, is_stop kept).
    """
    db = _file_db(tmp_path)
    from app.main import app
    from nlp.general.pipeline import (
        ParsedDocument,
        ParsedSentence,
        ParsedToken,
        SpaCyPipeline,
    )
    from storage.session import dispose_db

    parse_started = threading.Event()
    release_parse = threading.Event()

    def gated_parse(self: SpaCyPipeline, text: str) -> ParsedDocument:
        parse_started.set()
        release_parse.wait(timeout=20)
        # One real token (a stopword) + one whitespace-only token: pins both
        # storage-parity rules on the recompiled version.
        real = ParsedToken(
            text="the", lemma="the", pos="DET", pos_fine="DT", morph="",
            dep_head=1, dep_rel="det", is_punct=False, is_stop=True,
        )
        blank = ParsedToken(
            text="   ", lemma="   ", pos="X", pos_fine="", morph="",
            dep_head=0, dep_rel="", is_punct=False, is_stop=False,
        )
        return ParsedDocument(sentences=[ParsedSentence(tokens=[real, blank])])

    orig = SpaCyPipeline.parse_document
    SpaCyPipeline.parse_document = gated_parse  # type: ignore[method-assign]
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", timeout=60,
        ) as ac:
            async with app.router.lifespan_context(app):
                cid = await _make_corpus(ac)
                # A real upload first (unpatched pipeline) so the corpus has
                # a document with committed tokens under version v1.
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[("files", ("doc.txt", DOC_BYTES, "text/plain"))],
                )
                assert r.status_code == 200, r.text

                async def recompile() -> Response:
                    return await ac.post(f"/api/v1/corpora/{cid}/recompile")

                rec_task = asyncio.create_task(recompile())
                await asyncio.to_thread(parse_started.wait, 10)
                assert parse_started.is_set(), "patched parse never started"

                # Independent-connection write while the recompile parses:
                # with the fix no transaction is open, so this is instant.
                t0 = time.monotonic()
                conn = sqlite3.connect(str(db), timeout=3.0)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS lock_probe (id INTEGER PRIMARY KEY, ts REAL)"
                    )
                    conn.execute("INSERT INTO lock_probe (ts) VALUES (?)", (time.time(),))
                    conn.commit()
                finally:
                    conn.close()
                probe_dt = time.monotonic() - t0

                # A tagset change issued mid-recompile must commit now...
                t1 = time.monotonic()
                pr = await ac.patch(f"/api/v1/corpora/{cid}/tagset", json={"tagset": "ptb"})
                patch_dt = time.monotonic() - t1

                release_parse.set()
                rec = await rec_task

                assert pr.status_code == 200, pr.text[:200]
                assert patch_dt < 10, f"PATCH blocked {patch_dt:.1f}s behind the recompile"
                assert probe_dt < 2.5, (
                    f"write lock still held during the recompile parse ({probe_dt:.2f}s)"
                )
                assert rec.status_code == 200, rec.text[:200]
                body = rec.json()
                assert body["recompiled"] == 1 and body["failed"] == []
    finally:
        SpaCyPipeline.parse_document = orig  # type: ignore[method-assign]
        await dispose_db()

    # ...and the tagset must SURVIVE the recompile's own commit: phase 2
    # re-reads the corpus row instead of writing the stale recipe back.
    import json as _json

    conn = sqlite3.connect(str(db))
    try:
        recipe = _json.loads(conn.execute("SELECT pipeline_recipe FROM corpora").fetchone()[0])
        assert recipe.get("tagset") == "ptb", recipe
        assert recipe.get("backend"), recipe  # the recompile's own keys landed too
        vid = conn.execute(
            "SELECT id FROM annotation_versions ORDER BY created_at DESC LIMIT 1"
        ).fetchone()[0]
        n, stops = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(is_stop), 0) FROM tokens WHERE version_id = ?",
            (vid,),
        ).fetchone()
        # Ingestion storage parity: the whitespace token is skipped, the real
        # token lands with its is_stop annotation (pre-fix the recompile
        # stored blank tokens and marked every token non-stop).
        assert (n, stops) == (1, 1), f"version {vid}: rows={n} stops={stops}"
    finally:
        conn.close()
