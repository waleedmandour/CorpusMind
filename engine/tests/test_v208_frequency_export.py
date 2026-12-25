"""v2.0.8 defect A4 — frequency export ignores the screen's filters.

Field report: the Frequency panel lets the user apply min frequency,
a stopword list and Arabic normalization, but the export endpoint called
compute_frequency() with only (unit, min_freq=1, limit) — no stopword set,
no normalization, no subcorpus scope, no include_punct. The downloaded
file therefore did not match what was on screen.

Fix contract: ExportFrequencyRequest gains the SAME optional filter fields
the analysis request has (all defaulting to the previous behaviour) and
_export_frequency resolves + passes them, exactly like POST /frequency.

The frontend part (sending the screen's filters, disabling the stopword
menu for POS/root/pattern) is covered by the vitest suite.
"""
from __future__ import annotations

import io
import os

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from httpx import AsyncClient


@pytest.fixture
async def client() -> AsyncIterator["AsyncClient"]:
    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    from httpx import ASGITransport, AsyncClient

    from app.main import app
    from storage.session import dispose_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        async with app.router.lifespan_context(app):
            yield ac
    await dispose_db()


def _csv_rows(text: str) -> list[list[str]]:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return [ln.split(",") for ln in lines]


@pytest.mark.asyncio
async def test_export_frequency_honors_stopwords_and_min_freq(client: AsyncClient) -> None:
    r = await client.post("/api/v1/projects", json={"name": "T", "language": "en"})
    pid = r.json()["id"]
    r = await client.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    cid = r.json()["id"]
    content = b"The cat sat on the mat. The dog sat on the rug."
    await client.post(
        f"/api/v1/corpora/{cid}/documents",
        files={"files": ("t.txt", io.BytesIO(content), "text/plain")},
    )

    # The screen with min_freq=2 + the English stopword list shows only the
    # content words occurring >= 2 times — the export must be the same list.
    r = await client.post(
        f"/api/v1/corpora/{cid}/export/frequency?fmt=csv",
        json={"unit": "word", "min_freq": 2, "stopword_list_id": "builtin:en"},
    )
    assert r.status_code == 200
    rows = _csv_rows(r.text)
    items = {row[0].lower() for row in rows[1:] if row}
    assert "sat" in items, f"satisfies min_freq=2 and is not a stopword: {items}"
    assert "the" not in items, "stopwords must not appear in the export"
    assert "on" not in items
    assert "cat" not in items, "freq 1 < min_freq 2 must be excluded"


@pytest.mark.asyncio
async def test_export_frequency_without_filters_is_unchanged(client: AsyncClient) -> None:
    """Defaults keep the old behaviour (no stopwords, no normalization)."""
    r = await client.post("/api/v1/projects", json={"name": "T", "language": "en"})
    pid = r.json()["id"]
    r = await client.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    cid = r.json()["id"]
    content = b"The cat sat. The dog sat."
    await client.post(
        f"/api/v1/corpora/{cid}/documents",
        files={"files": ("t.txt", io.BytesIO(content), "text/plain")},
    )
    r = await client.post(
        f"/api/v1/corpora/{cid}/export/frequency?fmt=csv",
        json={"unit": "word", "min_freq": 1},
    )
    assert r.status_code == 200
    items = {row[0].lower() for row in _csv_rows(r.text)[1:] if row}
    assert "the" in items  # no stopword list by default


@pytest.mark.asyncio
async def test_export_frequency_honors_arabic_normalization(client: AsyncClient) -> None:
    """With normalize_arabic=true the أ/ا variants fold into one row —
    same as the screen's Arabic normalization toggle."""
    import storage.session as _ss
    from storage.models import AnnotationVersion, Corpus, Document, Project, Token

    sm = _ss._sessionmaker
    assert sm is not None
    ar_cid: str | None = None
    async with sm() as s:
        p = Project(name="T", language="ar")
        s.add(p)
        await s.flush()
        c = Corpus(project_id=p.id, name="AR", language="ar")
        s.add(c)
        await s.flush()
        v = AnnotationVersion(corpus_id=c.id, version_label="v1", model_name="test")
        s.add(v)
        await s.flush()
        d = Document(corpus_id=c.id, filename="ar.txt", cleaned_text="seed")
        s.add(d)
        await s.flush()
        for idx, w in enumerate(["اسلام", "اسلام", "إسلام"]):
            s.add(
                Token(
                    version_id=v.id,
                    document_id=d.id,
                    sentence_idx=0,
                    token_idx=idx,
                    text=w,
                    lemma=w,
                    pos="NOUN",
                    is_punct=False,
                )
            )
        await s.commit()  # the seeding session closes before the request runs
        ar_cid = c.id

    r = await client.post(
        f"/api/v1/corpora/{ar_cid}/export/frequency?fmt=json",
        json={"unit": "word", "normalize_arabic": True},
    )
    assert r.status_code == 200
    rows = r.json()
    items = {row["Word"] for row in rows}
    assert "اسلام" in items and "إسلام" not in items, (
        f"normalization must fold إسلام into اسلام on the export: {items}"
    )
    folded = next(row for row in rows if row["Word"] == "اسلام")
    assert folded["Frequency"] == 3

    # Without the flag, the two spellings stay separate (default unchanged).
    r2 = await client.post(
        f"/api/v1/corpora/{ar_cid}/export/frequency?fmt=json",
        json={"unit": "word"},
    )
    items2 = {row["Word"] for row in r2.json()}
    assert {"اسلام", "إسلام"} <= items2
