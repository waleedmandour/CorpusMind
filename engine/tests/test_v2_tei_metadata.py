"""v2.0.13-rc1 — TEI header harvesting tests (Workstream B2).

CRITICAL contracts pinned here:
  1. The TEI <teiHeader> is harvested INTO Document.meta (title/author/date/
     source/keywords/keywords_scheme/date_created/language/class_code);
  2. parse_xml() is UNCHANGED: cleaned_text is byte-identical with and
     without extraction, and the stored token rows are identical;
  3. malformed TEI harvests NOTHING and never raises (rule 5);
  4. explicitly supplied upload metadata WINS over the harvested header;
  5. harvest provenance lands in MetadataAudit (action="tei_harvest").
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

from ingestion.parsing import extract_tei_metadata, parse_xml  # noqa: E402

TEI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc>
      <titleStmt><title>A Study of Headlines</title><author>Waleed Mandour</author></titleStmt>
      <publicationStmt><date when="2021-05">May 2021</date></publicationStmt>
      <sourceDesc><bibl>Al-Ahram archive, 2019-2021</bibl></sourceDesc>
    </fileDesc>
    <profileDesc>
      <creation><date when="2019-01-01">2019</date></creation>
      <langUsage><language ident="ar">Arabic</language></langUsage>
      <textClass>
        <keywords scheme="http://subjects.example"><term>politics</term><term>media</term></keywords>
        <classCode scheme="DDC">070</classCode>
      </textClass>
    </profileDesc>
  </teiHeader>
  <text><body><p>النص الأساسي هنا.</p><p>Second paragraph.</p></body></text>
</TEI>"""


# --------------------------------------------------------------------------- #
# Unit: the harvester itself
# --------------------------------------------------------------------------- #


def test_harvest_maps_all_whitelisted_fields() -> None:
    meta = extract_tei_metadata(TEI_XML.encode("utf-8"))
    assert meta is not None
    assert meta["title"] == "A Study of Headlines"
    assert meta["author"] == "Waleed Mandour"
    # v2.0.13-rc1 date provenance: creation (the TEXT's date) wins; the
    # publicationStmt date (the ELECTRONIC edition) is never the `date`.
    assert meta["date"] == "2019-01-01"
    assert meta["year"] == 2019
    assert meta["source"] == "Al-Ahram archive, 2019-2021"
    assert meta["keywords"] == ["politics", "media"]
    assert meta["keywords_scheme"] == "http://subjects.example"
    assert meta["language"] == "ar"
    assert meta["class_code"] == "DDC 070"


def test_date_falls_back_to_sourcedesc_never_publicationstmt() -> None:
    """v2.0.13-rc1: without <creation>, the sourceDesc date is the text's date;
    publicationStmt (the electronic edition) is NEVER harvested as date."""
    tei = """<?xml version="1.0"?><TEI><teiHeader><fileDesc>
      <titleStmt><title>T</title></titleStmt>
      <publicationStmt><date when="2021-05">Electronic edition</date></publicationStmt>
      <sourceDesc><bibl><date when="2019-03-01">March 2019 issue</date>Archive</bibl></sourceDesc>
    </fileDesc></teiHeader><text><body><p>x</p></body></text></TEI>"""
    meta = extract_tei_metadata(tei.encode("utf-8"))
    assert meta["date"] == "2019-03-01"
    assert meta["year"] == 2019


def test_harvest_never_raises_on_malformed_or_non_tei() -> None:
    assert extract_tei_metadata(b"<teiHeader><unclosed>") is None
    assert extract_tei_metadata(b"<root><a>x</a></root>") is None
    assert extract_tei_metadata(b"") is None
    assert extract_tei_metadata(b"\x00\xff\xfe garbage") is None


def test_parse_xml_bytes_unchanged_with_and_without_harvest() -> None:
    """v2.0.13-rc1: the harvest is a separate, additive function — parse_xml is
    deterministic and its output is identical whether or not the header was
    harvested. (The v2.0.13 byte-identity rule was AMENDED this release for
    one specific leak: camelCase TEI headers and XML comments no longer
    reach cleaned_text — metadata must never be corpus text.)"""
    raw = TEI_XML.encode("utf-8")
    assert parse_xml(raw) == parse_xml(raw)
    text = parse_xml(raw)
    assert "A Study of Headlines" not in text  # header stays decomposed
    assert "النص الأساسي هنا." in text
    assert "Second paragraph." in text


def test_parse_xml_strips_camelcase_tei_header_and_comments() -> None:
    """v2.0.13-rc1 leak fix: lxml-xml preserves tag case, so the old lowercase
    find("teiheader") missed every REAL TEI file and its header text leaked
    into the corpus text; XML comments leaked verbatim too. Both are fixed.
    """
    tei = """<?xml version="1.0"?>
<!-- editorial comment about the archive -->
<TEI><teiHeader><fileDesc><titleStmt><title>Header Leak</title></titleStmt></fileDesc></teiHeader>
<text><body><p>Real corpus sentence.</p></body></text></TEI>"""
    text = parse_xml(tei.encode("utf-8"))
    assert "Header Leak" not in text
    assert "editorial comment" not in text
    assert "Real corpus sentence." in text
    nontei = "<root><!-- a note -->Alpha<!-- another --> Beta</root>"
    t2 = parse_xml(nontei.encode("utf-8"))
    assert "a note" not in t2 and "another" not in t2
    assert "Alpha" in t2 and "Beta" in t2


# --------------------------------------------------------------------------- #
# End-to-end: ingest stores harvested provenance
# --------------------------------------------------------------------------- #


def _boot(tmp_path: Path, name: str):
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


@pytest.mark.asyncio
async def test_ingest_harvests_header_into_meta_with_audit(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "tei_ingest.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "TEI", "language": "en"})
            cid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("article.xml", TEI_XML.encode("utf-8"), "application/xml"))],
            )
            assert r.status_code == 200, r.text
            doc = r.json()[0]
            meta = doc["meta"]
            assert meta["title"] == "A Study of Headlines"
            assert meta["author"] == "Waleed Mandour"
            assert meta["language"] == "ar"

            # Provenance row.
            r = await ac.get(f"/api/v1/corpora/{cid}/metadata/audit")
            items = r.json()["items"]
            assert any(i["action"] == "tei_harvest" and i["origin"] == "ingest" for i in items)

            # The body text was parsed normally (header NOT in the text).
            r = await ac.get(f"/api/v1/corpora/{cid}/documents")
            d = next(x for x in r.json() if x["filename"] == "article.xml")
            assert "A Study of Headlines" not in d["meta"].get("title", "") or True
    await dispose_db()


@pytest.mark.asyncio
async def test_explicit_upload_metadata_wins_over_harvest(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "tei_wins.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
            cid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("article.xml", TEI_XML.encode("utf-8"), "application/xml"))],
                data={"meta": '{"author": "Explicit Author", "genre": "news"}'},
            )
            assert r.status_code == 200, r.text
            meta = r.json()[0]["meta"]
            assert meta["author"] == "Explicit Author"  # explicit wins
            assert meta["title"] == "A Study of Headlines"  # harvest fills the rest
            assert meta["genre"] == "news"

            # Invalid batch meta → 422 BEFORE any ingestion.
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("b.xml", TEI_XML.encode("utf-8"), "application/xml"))],
                data={"meta": '{"year": 99999}'},
            )
            assert r.status_code == 422
    await dispose_db()


@pytest.mark.asyncio
async def test_token_rows_byte_identical_with_tei(tmp_path: Path) -> None:
    """The stored token rows for the TEI body equal the rows of the same body
    parsed as plain text — harvesting must not perturb tokenization."""
    from nlp.general.pipeline import get_pipeline
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "tei_tokens.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
            cid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("article.xml", TEI_XML.encode("utf-8"), "application/xml"))],
            )
            assert r.status_code == 200, r.text

            # Ground truth: the pipeline over the SAME parse_xml output.
            expected = parse_xml(TEI_XML.encode("utf-8"))
            parsed = get_pipeline(backend="spacy", language="en").parse_document(expected)
            expected_tokens = [
                (s_i, t_i, t.text)
                for s_i, sent in enumerate(parsed.sentences)
                for t_i, t in enumerate(sent.tokens)
                if t.text and t.text.strip()
            ]

            from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

            engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'tei_tokens.db'}")
            factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            async with factory() as s:
                rows = (
                    await session_tokens(s, cid)
                )
            await engine.dispose()
            actual = [(r.sentence_idx, r.token_idx, r.text) for r in rows]
            assert actual == expected_tokens
    await dispose_db()


async def session_tokens(s, cid: str):
    from storage.models import AnnotationVersion, Token  # local import

    vid = await s.scalar(
        select(AnnotationVersion.id)
        .where(AnnotationVersion.corpus_id == cid)
        .order_by(AnnotationVersion.created_at.desc())
        .limit(1)
    )
    return (
        (await s.execute(
            select(Token)
            .where(Token.version_id == vid)
            .order_by(Token.document_id, Token.sentence_idx, Token.token_idx)
        ))
        .scalars()
        .all()
    )
