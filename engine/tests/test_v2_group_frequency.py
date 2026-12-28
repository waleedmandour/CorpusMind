"""v2.0.13-rc1 — compute_group_frequency upgrades (Workstream E1, §11).

Pins the E1 behaviour: ``date_part`` bucketing for DATE fields, enum groups
ordered by PROFILE order, integer years ascending, Arabic labels verbatim,
and the ``(uncategorised)`` group keeping its exact spelling and first
position. ``groups_meta`` echoes the field's schema type + coverage. The E2
``comparison_meta`` threshold mechanics live in test_v2_rc_review.py.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

_DOC_TEXT = "The government announced a new policy for every registered voter."

UNCAT = "(uncategorised)"


def _boot(tmp_path: Path, name: str) -> Any:
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


async def _seed(ac: AsyncClient) -> str:
    """A corpus whose documents carry genre / year / date / نوع values."""
    r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "Pivot", "language": "en"})
    cid = r.json()["id"]
    rows = [
        ("n1.txt", {"genre": "news", "year": 2022, "date": "2022-03-01"}),
        ("n2.txt", {"genre": "news", "year": 2020, "date": "2020-07-15"}),
        ("a1.txt", {"genre": "academic", "year": 2021, "date": "2021-11-30"}),
        ("u1.txt", {}),  # nothing tagged — the (uncategorised) group
        ("ar1.txt", {"genre": "spoken"}),  # covers schema-order stability
    ]
    for fname, meta in rows:
        r = await ac.post(
            f"/api/v1/corpora/{cid}/documents",
            files=[("files", (fname, _DOC_TEXT.encode(), "text/plain"))],
        )
        did = r.json()[0]["id"]
        if meta:
            r = await ac.patch(f"/api/v1/corpora/{cid}/documents/{did}/meta", json={"meta": meta})
            assert r.status_code == 200, r.text
    return cid


def _group(result: dict, name: str) -> dict:
    return next(g for g in result["groups"] if g["name"] == name)


@pytest.mark.asyncio
async def test_enum_order_follows_schema_and_uncategorised_first(tmp_path: Path) -> None:
    from stats.service import compute_group_frequency
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "gf_enum.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed(ac)
            async with __import__("storage.session", fromlist=["session_scope"]).session_scope() as session:
                result = await compute_group_frequency(session, cid, "genre")

            names = [g["name"] for g in result["groups"]]
            # "(uncategorised)" FIRST, then enum values in PROFILE order
            # (academic, news, spoken, … — NOT frequency order).
            assert names[0] == UNCAT
            assert names.index("academic") < names.index("news") < names.index("spoken")
            assert _group(result, UNCAT)["documents"] == 1
            assert _group(result, "news")["documents"] == 2

            # groups_meta echoes field type + coverage (E1).
            gm = result["groups_meta"]
            assert gm["field"] == "genre" and gm["type"] == "enum"
            assert gm["coverage"] == pytest.approx(80.0)  # 4 of 5 docs tagged
    await dispose_db()


@pytest.mark.asyncio
async def test_year_integer_order_is_ascending(tmp_path: Path) -> None:
    from stats.service import compute_group_frequency
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "gf_year.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed(ac)
            async with __import__("storage.session", fromlist=["session_scope"]).session_scope() as session:
                result = await compute_group_frequency(session, cid, "year")

            names = [g["name"] for g in result["groups"]]
            assert names[0] == UNCAT
            assert names[1:] == ["2020", "2021", "2022"]  # int ascending
    await dispose_db()


@pytest.mark.asyncio
async def test_date_part_year_and_year_month_bucketing(tmp_path: Path) -> None:
    from stats.service import compute_group_frequency
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "gf_date.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed(ac)
            async with __import__("storage.session", fromlist=["session_scope"]).session_scope() as session:
                yearly = await compute_group_frequency(session, cid, "date", date_part="year")
                monthly = await compute_group_frequency(session, cid, "date", date_part="year_month")

            ynames = [g["name"] for g in yearly["groups"]]
            assert ynames[0] == UNCAT
            assert ynames[1:] == ["2020", "2021", "2022"]
            assert yearly["groups_meta"]["date_part"] == "year"

            mnames = [g["name"] for g in monthly["groups"]]
            assert mnames[0] == UNCAT
            assert "2020-07" in mnames and "2022-03" in mnames
            assert _group(monthly, "2020-07")["documents"] == 1
            assert monthly["groups_meta"]["date_part"] == "year_month"

            # An invalid date_part is coerced to None (no crash, no buckets).
            async with __import__("storage.session", fromlist=["session_scope"]).session_scope() as session:
                plain = await compute_group_frequency(session, cid, "date", date_part="week")
            assert plain["groups_meta"]["date_part"] is None
            assert _group(plain, "2022-03-01")["documents"] == 1
    await dispose_db()


@pytest.mark.asyncio
async def test_arabic_labels_and_values_survive_the_pivot(tmp_path: Path) -> None:
    from stats.service import compute_group_frequency
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "gf_ar.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "AR", "language": "en"})
            cid = r.json()["id"]
            ar_values = ["أخبار", "أكاديمي"]
            # Arabic schema KEYS are invalid by design (D2: lower-snake-case
            # keys); Arabic VALUES and AR labels are first-class (rule 9).
            r = await ac.put(
                f"/api/v1/projects/{pid}/metadata/schema",
                json={
                    "version": 1,
                    "fields": [
                        {"key": "genre", "label_en": "Genre", "label_ar": "النوع",
                         "type": "enum", "values": ar_values},
                        {"key": "topic", "label_en": "Topic", "type": "string"},
                    ],
                },
            )
            assert r.status_code == 200, r.text
            for fname, meta in (
                ("x1.txt", {"genre": "أخبار"}),
                ("x2.txt", {"genre": "أخبار"}),
                ("x3.txt", {"genre": "أكاديمي"}),
                ("x4.txt", {"topic": "صحافة"}),
            ):
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/documents",
                    files=[("files", (fname, _DOC_TEXT.encode(), "text/plain"))],
                )
                did = r.json()[0]["id"]
                await ac.patch(f"/api/v1/corpora/{cid}/documents/{did}/meta", json={"meta": meta})

            async with __import__("storage.session", fromlist=["session_scope"]).session_scope() as session:
                result = await compute_group_frequency(session, cid, "genre")

            names = [g["name"] for g in result["groups"]]
            # Arabic enum values verbatim, in schema order; the separate
            # custom 'topic' field (Arabic values) never merges into genre.
            assert names == [UNCAT, "أخبار", "أكاديمي"]
            assert _group(result, "أخبار")["documents"] == 2
    await dispose_db()


@pytest.mark.asyncio
async def test_groups_frequency_http_endpoint_passes_options(tmp_path: Path) -> None:
    """The HTTP pivot endpoint (E1) passes date_part through and keeps the
    response backward-compatible (groups + rows + groups_meta)."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "gf_http.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed(ac)
            r = await ac.post(
                f"/api/v1/corpora/{cid}/groups/frequency",
                json={"meta_field": "date", "date_part": "year"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            names = [g["name"] for g in body["groups"]]
            assert names[0] == UNCAT and "2021" in names
            assert body["groups_meta"]["date_part"] == "year"
    await dispose_db()
