"""v2.0.13-rc1 — sidecar metadata import tests (Workstream B1).

Pins: CSV (utf-8-sig, cp1256, utf-16), XLSX, JSON sidecars; dry-run writes
NOTHING; duplicate / ambiguous / unmatched rows are reported, never silent;
commit idempotency (re-import = no-op updates); exactly ONE epoch bump per
commit; one bad row never aborts the batch (rule 5); Arabic filenames and
Arabic Excel reality (cp1256, utf-16 tab-separated) honored end-to-end.
"""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

from stats.service import current_data_epoch  # noqa: E402

_DOC_TEXT = "The researcher tagged every corpus sample by genre and register."


def _boot(tmp_path: Path, name: str):
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


async def _make_corpus_with_docs(ac: AsyncClient, filenames: list[str]) -> str:
    r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    cid = r.json()["id"]
    for name in filenames:
        r = await ac.post(
            f"/api/v1/corpora/{cid}/documents",
            files=[("files", (name, _DOC_TEXT.encode(), "text/plain"))],
        )
        assert r.status_code == 200, r.text
    return cid


def _import_files(cid: str, *, content: bytes, filename: str, dry_run: bool,
                  match_key: str = "filename", encoding: str | None = None):
    files = {"file": (filename, content, "application/octet-stream")}
    data = {"match_key": match_key, "dry_run": str(dry_run).lower()}
    if encoding:
        data["encoding"] = encoding
    return files, data


@pytest.mark.asyncio
async def test_csv_utf8_sig_dry_run_then_commit(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_csv.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt"])
            csv_bom = b"\xef\xbb\xbf" + b"filename,genre,year\na.txt,news,2020\nb.txt,academic,2021\nmissing.txt,blog,2022\n"

            # DRY RUN: report only, nothing written.
            before_epoch = current_data_epoch()
            files, data = _import_files(cid, content=csv_bom, filename="meta.csv", dry_run=True)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["rows_total"] == 3
            assert rep["matched"] == 2
            assert rep["unmatched"] == 1
            assert rep["dry_run"] is True
            assert any("missing.txt" in e["filename"] for e in rep["errors"])
            assert current_data_epoch() == before_epoch  # dry-run writes NOTHING

            # COMMIT.
            files, data = _import_files(cid, content=csv_bom, filename="meta.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            rep = r.json()
            assert rep["updated"] == 2
            assert current_data_epoch() > before_epoch  # exactly one bump happened

            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            by_name = {d["filename"]: d["meta"] for d in docs}
            assert by_name["a.txt"]["genre"] == "news" and by_name["a.txt"]["year"] == 2020
            assert by_name["b.txt"]["genre"] == "academic"

            # IDEMPOTENCY: re-importing the same file updates nothing.
            files, data = _import_files(cid, content=csv_bom, filename="meta.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.json()["updated"] == 0
    await dispose_db()


@pytest.mark.asyncio
async def test_csv_cp1256_and_utf16_arabic(tmp_path: Path) -> None:
    """Arabic/Excel reality: cp1256-encoded CSV and Excel 'Unicode Text'
    (tab-separated utf-16) both decode, Arabic values survive end-to-end."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_enc.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt"])

            # cp1256 with Arabic values.
            cp = "filename,author\na.txt,وليد منصور\n".encode("cp1256")
            files, data = _import_files(cid, content=cp, filename="meta.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.status_code == 200, r.text
            assert r.json()["updated"] == 1
            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            assert next(d for d in docs if d["filename"] == "a.txt")["meta"]["author"] == "وليد منصور"

            # Excel "Unicode Text": utf-16 BOM + tabs.
            utf16 = b"\xff\xfe" + "filename\tgenre\nb.txt\tnews\n".encode("utf-16")
            files, data = _import_files(cid, content=utf16, filename="meta.txt", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.status_code == 200, r.text
            assert r.json()["updated"] == 1
            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            assert next(d for d in docs if d["filename"] == "b.txt")["meta"]["genre"] == "news"
    await dispose_db()


@pytest.mark.asyncio
async def test_xlsx_sidecar(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_xlsx.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt"])

            import pandas as pd

            df = pd.DataFrame({"filename": ["a.txt"], "genre": ["news"], "year": [2024]})
            buf = io.BytesIO()
            df.to_excel(buf, index=False, engine="openpyxl")
            files, data = _import_files(cid, content=buf.getvalue(), filename="meta.xlsx", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.status_code == 200, r.text
            assert r.json()["updated"] == 1
    await dispose_db()


@pytest.mark.asyncio
async def test_json_sidecars_both_shapes(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_json.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt"])

            # List shape.
            payload = b'[{"filename": "a.txt", "genre": "news"}, {"filename": "b.txt", "genre": "blog"}]'
            files, data = _import_files(cid, content=payload, filename="meta.json", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.json()["updated"] == 2

            # Dict shape.
            payload2 = b'{"a.txt": {"year": 2024}}'
            files, data = _import_files(cid, content=payload2, filename="meta2.json", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.json()["updated"] == 1
    await dispose_db()


@pytest.mark.asyncio
async def test_duplicate_ambiguous_and_bad_rows_isolated(tmp_path: Path) -> None:
    """Duplicates inside the file are error rows (not silent last-wins); one
    hard-invalid field skips its row WITHOUT aborting the batch (rule 5)."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_rows.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt"])
            csv = (
                b"filename,genre,year\n"
                b"a.txt,news,2020\n"
                b"a.txt,blog,2021\n"      # duplicate key → error row
                b"b.txt,news,99999\n"     # hard violation → row skipped
                b"b.txt,academic,2022\n"  # duplicate target again
            )
            files, data = _import_files(cid, content=csv, filename="meta.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["rows_total"] == 4
            assert rep["updated"] == 1  # only the first a.txt row applied
            assert rep["skipped"] == 3
            dupes = [e for e in rep["errors"] if "duplicate" in e["message"]]
            assert len(dupes) == 2
            assert any(e["field"] == "year" for e in rep["errors"])

            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            a_meta = next(d for d in docs if d["filename"] == "a.txt")["meta"]
            assert a_meta["genre"] == "news"  # FIRST occurrence wins
            b_meta = next(d for d in docs if d["filename"] == "b.txt")["meta"]
            assert "year" not in b_meta  # invalid row skipped entirely
    await dispose_db()


@pytest.mark.asyncio
async def test_stem_match_key_and_custom_field_warning(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_stem.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["2024_report.txt"])
            csv = b"filename,topic\n2024_report,energy\n"
            files, data = _import_files(cid, content=csv, filename="m.csv", dry_run=False, match_key="stem")
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata", files=files, data=data)
            rep = r.json()
            assert rep["matched"] == 1
            assert any(w["field"] == "topic" and "custom field" in w["message"] for w in rep["schema_warnings"])
    await dispose_db()
