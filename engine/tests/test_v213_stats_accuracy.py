"""v2.0.13-2 corpus-stats accuracy regression tests (corpus-inflation audit).

The audit (probe: scripts/probe_corpus_inflation.py) found two reported-count
defects in the tagging/persistence path — neither ever corrupted STORED token
rows, but both inflated/misstated the reported corpus size:

1. Upload-only corpora inflated type_count: ingest ADDED each document's
   unique-type count, so a type appearing in every document was counted once
   per document (two tiny docs reported 37 types; their true vocabulary was
   28). The exact count is now read back from the stored rows — the same
   number every frequency/vocab analysis computes from the same rows.
2. Recompiled annotation versions left sentence_count at its 0 default, and
   corpus.stats kept the ingest-accumulated value after document deletions
   (stale-high forever).

These tests pin the exact semantics: type_count == COUNT(DISTINCT text) over
the version's stored rows, and sentence_count == the pipeline-reported total
on every version row and in corpus.stats — across ingest, recompile and
document deletion.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

from nlp.general.pipeline import get_pipeline  # noqa: E402
from storage.models import AnnotationVersion, Token  # noqa: E402

_DOC_A = (
    "The researcher collected every corpus sample carefully. She labelled "
    "each sample by genre.\n\nThe corpus grew quickly, and the samples "
    "varied across genres."
)
_DOC_B = (
    "Frequencies varied across genres. The corpus sample was checked twice! "
    "The researcher checked the annotations."
)


def _stored_tokens(text: str) -> list[Any]:
    """What ingest would store: pipeline tokens minus whitespace-only."""
    parsed = get_pipeline(backend="spacy", language="en").parse_document(text)
    return [
        tok
        for sent in parsed.sentences
        for tok in sent.tokens
        if tok.text and tok.text.strip()
    ]


def _sentence_count(text: str) -> int:
    return len(get_pipeline(backend="spacy", language="en").parse_document(text).sentences)


def _boot(tmp_path: Path, name: str) -> Any:
    """Point the engine at this test's file DB, reset settings, import the
    FastAPI app and return it (typed Any — app.main import happens here)."""
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


def _db_session(tmp_path: Path, name: str) -> async_sessionmaker[AsyncSession]:
    """Own session factory on the test's file DB — independent of the app's
    engine (same read-back pattern as test_v213_tagging_performance.py)."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _latest_version(session: AsyncSession, cid: str) -> AnnotationVersion:
    vid = await session.scalar(
        select(AnnotationVersion.id)
        .where(AnnotationVersion.corpus_id == cid)
        .order_by(AnnotationVersion.created_at.desc())
        .limit(1)
    )
    av = await session.get(AnnotationVersion, vid)
    assert av is not None
    return av


@pytest.mark.asyncio
async def test_type_count_is_exact_across_documents(tmp_path: Path) -> None:
    """Types shared across documents must count ONCE: stats and the version
    row must equal COUNT(DISTINCT text) over the version's stored rows."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "types.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "T", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"}
            )
            cid = r.json()["id"]
            for name, text in (("a.txt", _DOC_A), ("b.txt", _DOC_B)):
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[("files", (name, text.encode("utf-8"), "text/plain"))],
                )
                assert r.status_code == 200, r.text

            true_types = len(
                {t.text for t in _stored_tokens(_DOC_A)}
                | {t.text for t in _stored_tokens(_DOC_B)}
            )

            factory = _db_session(tmp_path, "types.db")
            async with factory() as s:
                av = await _latest_version(s, cid)
                stored_distinct = await s.scalar(
                    select(func.count(func.distinct(Token.text))).where(
                        Token.version_id == av.id
                    )
                )
            assert av.type_count == stored_distinct == true_types, (
                f"type_count {av.type_count}, stored distinct {stored_distinct}, "
                f"ground truth {true_types} — shared types must not double-count"
            )
            r = await ac.get(f"/api/v1/corpora/{cid}")
            assert r.json()["stats"]["type_count"] == true_types
    await dispose_db()


@pytest.mark.asyncio
async def test_recompile_writes_honest_sentence_count(tmp_path: Path) -> None:
    """Recompiled version rows must carry the pipeline-reported sentence
    total (ingest semantics), not the column's 0 default."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "sents.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "T", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"}
            )
            cid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("a.txt", _DOC_A.encode("utf-8"), "text/plain"))],
            )
            assert r.status_code == 200, r.text

            true_sentences = _sentence_count(_DOC_A)

            factory = _db_session(tmp_path, "sents.db")
            async with factory() as s:
                av_ingest = await _latest_version(s, cid)
            assert av_ingest.sentence_count == true_sentences > 0

            r = await ac.post(f"/api/v1/corpora/{cid}/recompile")
            assert r.status_code == 200, r.text
            async with factory() as s:
                av_recompiled = await _latest_version(s, cid)
            assert av_recompiled.sentence_count == true_sentences, (
                "recompiled version must carry the pipeline-reported sentence "
                "count, not the 0 default"
            )
            r = await ac.get(f"/api/v1/corpora/{cid}")
            assert r.json()["stats"]["sentence_count"] == true_sentences
    await dispose_db()


@pytest.mark.asyncio
async def test_delete_document_stops_counting_its_sentences(tmp_path: Path) -> None:
    """After deleting a document, corpus.stats must not keep reporting its
    sentences (the old accumulation was stale-high forever)."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "del.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "T", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"}
            )
            cid = r.json()["id"]
            for name, text in (("a.txt", _DOC_A), ("b.txt", _DOC_B)):
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[("files", (name, text.encode("utf-8"), "text/plain"))],
                )
                assert r.status_code == 200, r.text

            r = await ac.get(f"/api/v1/corpora/{cid}/documents")
            docs = r.json()
            doc_b = next(d["id"] for d in docs if d["filename"] == "b.txt")

            r = await ac.delete(f"/api/v1/corpora/{cid}/documents/{doc_b}")
            assert r.status_code == 200, r.text

            sentences_a = _sentence_count(_DOC_A)
            r = await ac.get(f"/api/v1/corpora/{cid}")
            stats = r.json()["stats"]
            assert stats["document_count"] == 1
            assert stats["sentence_count"] == sentences_a, (
                f"sentence_count {stats['sentence_count']} must equal doc A's "
                f"{sentences_a} after deleting doc B (no stale-high residue)"
            )
    await dispose_db()
