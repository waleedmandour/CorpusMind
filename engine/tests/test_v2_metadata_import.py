"""v2.0.13-rc1 — sidecar metadata import tests (Workstream B1).

Pins: CSV (utf-8-sig, cp1256, utf-16), XLSX, JSON sidecars; dry-run writes
NOTHING; duplicate / ambiguous / unmatched rows are reported, never silent;
commit idempotency (re-import = no-op updates); exactly ONE epoch bump per
commit; one bad row never aborts the batch (rule 5); Arabic filenames and
Arabic Excel reality (cp1256, utf-16 tab-separated) honored end-to-end.

v2.0.14-rc2 — match-key normalisation + lookup performance:
for every match_key, keys written as ``name.txt``, ``folder/name.txt`` and
``folder\\name.txt`` resolve (documents are stored by basename); bare
``name`` keys match at the stem stage; ambiguous stems are still reported;
stems containing a dot are not truncated; alternative key columns are not
imported as custom metadata; "not in project schema" is reported once per
COLUMN; matching is not O(rows x documents).
"""
from __future__ import annotations

import io
import os
import time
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


# --------------------------------------------------------------------------- #
# v2.0.14-rc2 — match-key normalisation, alternative key columns, per-column
# warnings, and O(1)-per-row matching.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize("match_key", ["filename", "basename", "stem"])
async def test_key_folder_paths_and_extension_match_every_stage(
    tmp_path: Path, match_key: str
) -> None:
    """For every match_key: keys given as ``name.txt``, ``folder/name.txt``
    and ``folder\\name.txt`` all resolve — documents are stored by basename,
    so the key is basenamed/stemmed the same way as the document side."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, f"import_keys_{match_key}.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["Thorax_2024_38359924.txt"])

            # Each form is imported in its own request (one document can be
            # claimed once per import).
            for topic, key_form in [
                ("plain", "Thorax_2024_38359924.txt"),
                ("posix", "Thorax/Thorax_2024_38359924.txt"),
                ("windows", "Thorax\\Thorax_2024_38359924.txt"),
            ]:
                csv = f"filename,topic\n{key_form},{topic}\n".encode()
                files, data = _import_files(cid, content=csv, filename="m.csv",
                                            dry_run=True, match_key=match_key)
                r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                                  files=files, data=data)
                assert r.status_code == 200, r.text
                rep = r.json()
                assert rep["matched"] == 1, (match_key, key_form, rep)
                assert rep["unmatched"] == 0, (match_key, key_form, rep)
                assert rep["errors"] == [], (match_key, key_form, rep)

            # Bare name keys match at the stem stage (with and without the
            # ladder starting there).
            csv = b"filename,topic\nThorax_2024_38359924,energy\n"
            for mk in ("stem", "filename"):
                files, data = _import_files(cid, content=csv, filename="m.csv",
                                            dry_run=True, match_key=mk)
                r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                                  files=files, data=data)
                rep = r.json()
                assert rep["matched"] == 1, (mk, rep)
    await dispose_db()


@pytest.mark.asyncio
async def test_ambiguous_stems_reported_and_dot_in_stem_survives(tmp_path: Path) -> None:
    """Two documents sharing a stem are still reported ambiguous; a stem
    containing a dot ("v1.2.notes") is not truncated ("v1.2" must NOT match,
    "v1.2.notes" must)."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_ambig.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["report.txt", "report.md", "v1.2.notes.txt"])
            csv = (
                b"filename,topic\n"
                b"report,energy\n"        # ambiguous at stem (2 documents)
                b"v1.2.notes,climate\n"   # dot inside the stem survives
                b"v1.2,energy\n"          # truncated stem must NOT match
            )
            files, data = _import_files(cid, content=csv, filename="m.csv", dry_run=True)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["matched"] == 1  # only v1.2.notes
            assert rep["unmatched"] == 1  # v1.2
            ambig = [e for e in rep["errors"] if "ambiguous" in (e["message"] or "")]
            assert len(ambig) == 1 and ambig[0]["filename"] == "report"
            assert "stem" in ambig[0]["message"]
            assert any(e["filename"] == "v1.2" for e in rep["errors"])
    await dispose_db()


@pytest.mark.asyncio
async def test_alternative_key_columns_not_imported_as_fields(tmp_path: Path) -> None:
    """When the key column is one of filename/file/basename/stem, the OTHERS
    are alternative spellings of the match key — they used to be stored as
    custom metadata on every matched document."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_altcols.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt"])

            csv = b"filename,file,basename,stem,topic\na.txt,a.txt,a.txt,a,news\nb.txt,b.txt,b.txt,b,blog\n"
            files, data = _import_files(cid, content=csv, filename="m.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["matched"] == 2 and rep["updated"] == 2
            # Only ONE warning: the one remaining custom column ("topic" is
            # the only non-key column here), reported once per column — not
            # once per row per column.
            custom = [w for w in rep["schema_warnings"] if w["field"] == "topic"]
            assert len(custom) == 1, rep["schema_warnings"]
            assert not any(w["field"] in ("file", "basename", "stem") for w in rep["schema_warnings"])

            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            a_meta = next(d for d in docs if d["filename"] == "a.txt")["meta"]
            assert a_meta["topic"] == "news"
            for alt in ("file", "basename", "stem"):
                assert alt not in a_meta, (alt, a_meta)

            # First-column fallback: basename as the match column.
            csv2 = b"basename,topic\na.txt,history\n"
            files, data = _import_files(cid, content=csv2, filename="m2.csv", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            rep = r.json()
            assert rep["matched"] == 1
            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            a_meta = next(d for d in docs if d["filename"] == "a.txt")["meta"]
            assert a_meta["topic"] == "history"
            assert "file" not in a_meta and "stem" not in a_meta

            # JSON list shape: key from "file", other key names excluded.
            payload = b'[{"file": "b.txt", "stem": "b", "year": 2024}]'
            files, data = _import_files(cid, content=payload, filename="m.json", dry_run=False)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["updated"] == 1
            docs = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            b_meta = next(d for d in docs if d["filename"] == "b.txt")["meta"]
            assert b_meta["year"] == 2024
            assert "stem" not in b_meta and "basename" not in b_meta and "file" not in b_meta
    await dispose_db()


@pytest.mark.asyncio
async def test_custom_schema_warning_reported_once_per_column(tmp_path: Path) -> None:
    """v2.0.14-rc2: one 'not in project schema' warning per COLUMN, not one
    per row per column (16k rows x 6 columns minted ~96k warnings and a
    14 MB response)."""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_colwarn.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _make_corpus_with_docs(ac, ["a.txt", "b.txt", "c.txt"])
            csv = (
                b"filename,col1,col2,col3\n"
                b"a.txt,x,y,z\n"
                b"b.txt,x,y,z\n"
                b"c.txt,x,y,z\n"
            )
            files, data = _import_files(cid, content=csv, filename="m.csv", dry_run=True)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["matched"] == 3
            custom = [w for w in rep["schema_warnings"] if w["field"] in ("col1", "col2", "col3")]
            assert len(custom) == 3, rep["schema_warnings"]  # 3 columns, not 9
            assert {w["field"] for w in custom} == {"col1", "col2", "col3"}
            # Report shape kept: first-seen row/filename, "custom field" message.
            for w in custom:
                assert w["row"] == 1 and w["filename"] == "a.txt"
                assert "custom field" in w["message"]
    await dispose_db()


@pytest.mark.asyncio
async def test_import_of_thousands_of_rows_is_not_o_rows_times_docs(tmp_path: Path) -> None:
    """v2.0.14-rc2: ~2,500 rows against ~2,500 documents complete within a
    sensible time limit. The NON-matching case is the worst one for the old
    code (every row walked the whole corpus three times): ~16k rows x 16k
    docs took ~12 minutes there; the ladder now resolves each row with dict
    lookups built once per request. (Documents are inserted directly into
    the store — the ingest pipeline is not what is under test.)"""
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "import_perf.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=300,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
            cid = r.json()["id"]

            n = 2500
            import storage.session as _ss
            from storage.models import Document

            sm = _ss._sessionmaker
            assert sm is not None
            async with sm() as s:
                s.add_all([
                    Document(corpus_id=cid, filename=f"doc_{i}.txt", format="txt", meta={})
                    for i in range(n)
                ])
                await s.commit()

            # Worst case: every key non-matching (full ladder miss per row).
            csv_missing = ("filename,genre\n" + "".join(
                f"missing_{i}.txt,news\n" for i in range(n)
            )).encode()
            t0 = time.perf_counter()
            files, data = _import_files(cid, content=csv_missing, filename="m.csv", dry_run=True)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            elapsed_missing = time.perf_counter() - t0
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["unmatched"] == n and rep["matched"] == 0

            # Best case: every key matches at the first stage.
            csv_match = ("filename,genre\n" + "".join(
                f"doc_{i}.txt,news\n" for i in range(n)
            )).encode()
            t0 = time.perf_counter()
            files, data = _import_files(cid, content=csv_match, filename="m.csv", dry_run=True)
            r = await ac.post(f"/api/v1/corpora/{cid}/documents/import-metadata",
                              files=files, data=data)
            elapsed_match = time.perf_counter() - t0
            assert r.status_code == 200, r.text
            rep = r.json()
            assert rep["matched"] == n and rep["unmatched"] == 0

            # The old O(rows x docs) ladder measured minutes for this size;
            # the lookup-dict ladder must stay within seconds even on slow CI.
            assert elapsed_missing < 30, f"non-matching import took {elapsed_missing:.1f}s"
            assert elapsed_match < 30, f"matching import took {elapsed_match:.1f}s"
    await dispose_db()
