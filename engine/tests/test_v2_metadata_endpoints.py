"""v2.0.13-rc1 — metadata ENDPOINT tests (Workstream A/A3 + D4/D6).

Pins the HTTP surface: PATCH validation 422 paths, MetadataAudit rows,
bump_data_epoch called on every metadata write (assert the epoch CHANGED),
the coverage endpoint, the schema CRUD (lazy seed, PUT deletion guard 409)
and the D6 criteria extensions (_in / _exists) through subcorpus resolution.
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

from stats.service import current_data_epoch  # noqa: E402

_DOC_TEXT = "The researcher tagged every corpus sample by genre and register."


async def _make_corpus(ac: AsyncClient, *, name: str = "C") -> tuple[str, str]:
    r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": name, "language": "en"})
    cid = r.json()["id"]
    return pid, cid


async def _add_doc(ac: AsyncClient, cid: str, filename: str) -> str:
    r = await ac.post(
        f"/api/v1/corpora/{cid}/documents",
        files=[("files", (filename, _DOC_TEXT.encode(), "text/plain"))],
    )
    assert r.status_code == 200, r.text
    return r.json()[0]["id"]


def _boot(tmp_path: Path, name: str) -> Any:
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


@pytest.mark.asyncio
async def test_patch_meta_validates_and_writes_audit(tmp_path: Path) -> None:
    """Hard violations answer 422 and write NOTHING; applied writes record a
    MetadataAudit row and bump the epoch AFTER commit."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "patch.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            _, cid = await _make_corpus(ac)
            did = await _add_doc(ac, cid, "a.txt")

            before_epoch = current_data_epoch()
            # Hard violation: year out of range → 422, nothing written.
            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"year": 99999}},
            )
            assert r.status_code == 422, r.text
            assert "out of range" in str(r.json()["detail"])
            assert current_data_epoch() == before_epoch  # no write → no bump

            # Non-ISO date → 422.
            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"date": "May 2021"}},
            )
            assert r.status_code == 422

            # Canonicalizing write applies and bumps the epoch exactly once.
            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"genre": "NEWS", "year": "2021"}, "origin": "ui"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["meta"]["genre"] == "news"
            assert body["meta"]["year"] == 2021
            assert current_data_epoch() > before_epoch

            # Audit trail records the update with old→new values.
            r = await ac.get(f"/api/v1/corpora/{cid}/metadata/audit")
            assert r.status_code == 200
            items = r.json()["items"]
            assert any(i["action"] == "update" and i["origin"] == "ui" for i in items)
            update = next(i for i in items if i["action"] == "update")
            assert update["changed"]["genre"] == {"old": None, "new": "news"}

            # Legacy free enum value is accepted with a soft warning.
            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"genre": "cats"}},
            )
            assert r.status_code == 200
            assert r.json()["warnings"]
    await dispose_db()


@pytest.mark.asyncio
async def test_bulk_meta_endpoint_validates(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "bulk.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            _, cid = await _make_corpus(ac)
            await _add_doc(ac, cid, "a.txt")
            await _add_doc(ac, cid, "b.txt")

            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/meta",
                json={"meta": {"year": 3000}},
            )
            assert r.status_code == 422
            r = await ac.patch(
                f"/api/v1/corpora/{cid}/documents/meta",
                json={"meta": {"genre": "spoken"}},
            )
            assert r.status_code == 200
    await dispose_db()


@pytest.mark.asyncio
async def test_schema_endpoints_seed_guard_and_coverage(tmp_path: Path) -> None:
    """GET lazily seeds the D2 default; PUT refuses deletion of carried keys
    with 409 + counts; coverage endpoint reports per-field completeness and
    custom fields."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "schema.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            pid, cid = await _make_corpus(ac)
            did = await _add_doc(ac, cid, "a.txt")
            await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"genre": "news", "topic": "politics"}},
            )

            # GET seeds the default profile.
            r = await ac.get(f"/api/v1/projects/{pid}/metadata/schema")
            assert r.status_code == 200
            schema = r.json()
            assert schema["version"] == 1
            keys = [f["key"] for f in schema["fields"]]
            assert "genre" in keys and "l1" in keys

            # PUT: add a field (allowed)...
            new_fields = [f for f in schema["fields"]]
            new_fields.append({"key": "outlet", "type": "string", "max_length": 100})
            r = await ac.put(
                f"/api/v1/projects/{pid}/metadata/schema",
                json={"version": 1, "fields": new_fields},
            )
            assert r.status_code == 200, r.text

            # ...but deleting a carried key answers 409 with per-key counts.
            reduced = [f for f in schema["fields"] if f["key"] != "genre"]
            r = await ac.put(
                f"/api/v1/projects/{pid}/metadata/schema",
                json={"version": 1, "fields": reduced},
            )
            assert r.status_code == 409, r.text
            assert r.json()["detail"]["counts"]["genre"] == 1

            # Unknown type → 422.
            r = await ac.put(
                f"/api/v1/projects/{pid}/metadata/schema",
                json={"version": 1, "fields": [{"key": "weird", "type": "float64"}]},
            )
            assert r.status_code == 422

            # Coverage: schema field + custom field reported.
            r = await ac.get(f"/api/v1/corpora/{cid}/metadata/coverage")
            assert r.status_code == 200
            cov = r.json()
            assert cov["fields"]["genre"]["filled"] == 1
            assert cov["fields"]["genre"]["pct"] == 100.0
            assert cov["custom_fields"] == [{"key": "topic", "documents": 1}]
    await dispose_db()


@pytest.mark.asyncio
async def test_criteria_in_and_exists_resolution(tmp_path: Path) -> None:
    """D6: <key>_in (set membership) and <key>_exists (coverage filtering)
    resolve through the same subcorpus mechanism; year_min/year_max still work."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "criteria.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            _, cid = await _make_corpus(ac)
            a = await _add_doc(ac, cid, "a.txt")
            b = await _add_doc(ac, cid, "b.txt")
            c = await _add_doc(ac, cid, "c.txt")
            await ac.patch(f"/api/v1/corpora/{cid}/documents/{a}/meta", json={"meta": {"genre": "news", "year": 2019}})
            await ac.patch(f"/api/v1/corpora/{cid}/documents/{b}/meta", json={"meta": {"genre": "blog", "year": 2021}})

            async def _resolve(criteria: dict) -> set[str]:
                r = await ac.post(
                    f"/api/v1/corpora/{cid}/subcorpora",
                    json={"name": "t", "filter_criteria": criteria},
                )
                assert r.status_code == 200, r.text
                from api.corpora import resolve_subcorpus_document_ids
                from storage.session import session_scope

                async with session_scope() as session:
                    ids = await resolve_subcorpus_document_ids(session, r.json()["id"])
                return set(ids)

            assert await _resolve({"genre_in": ["news", "blog"]}) == {a, b}
            assert await _resolve({"genre_in": ["news"]}) == {a}
            assert await _resolve({"year_exists": True}) == {a, b}
            assert await _resolve({"year_exists": False}) == {c}
            assert await _resolve({"year_min": 2020}) == {b}
            assert await _resolve({"genre": "news", "year_max": 2020}) == {a}
    await dispose_db()


@pytest.mark.asyncio
async def test_datacite_payload_mandatory_properties(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "datacite.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            _, cid = await _make_corpus(ac)
            did = await _add_doc(ac, cid, "a.txt")
            await ac.patch(
                f"/api/v1/corpora/{cid}/documents/{did}/meta",
                json={"meta": {"author": "Waleed Mandour", "year": 2021, "genre": "news"}},
            )
            r = await ac.get(f"/api/v1/corpora/{cid}/metadata/datacite")
            assert r.status_code == 200
            dc = r.json()["datacite"]
            assert dc["creators"][0]["name"] == "Waleed Mandour"
            assert dc["publicationYear"] == 2021
            assert dc["resourceType"]["resourceTypeGeneral"] == "Dataset"
            assert dc["publisher"]
            assert any(s["subject"] == "news" for s in dc["subjects"])
    await dispose_db()
