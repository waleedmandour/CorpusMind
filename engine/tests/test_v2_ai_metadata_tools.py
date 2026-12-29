"""v2.0.13-rc1 — AI assistant METADATA/COVERAGE tool tests (Workstream F).

§11 of the build prompt: each new tool executes against a seeded corpus;
contracts validate on the real outputs; the subcorpus-scoped keyness tool
resolves saved ids (and answers a readable question for an unknown id);
get_corpus_overview carries ``metadata_side``; the injected corpus snapshot
carries the metadata digest lines. OCR tools run over a caption-seeded image
set (no OCR engine needed — captions are searched alongside OCR text).
"""
from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

_DOC_TEXT = "The government announced a new policy. Researchers analysed the data carefully."


def _boot(tmp_path: Path, name: str) -> Any:
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, format="PNG")
    return buf.getvalue()


async def _seed_grouped_corpus(ac: AsyncClient, tmp_name: str) -> str:
    """Project + corpus + 3 documents tagged news/news/academic with years."""
    r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": tmp_name, "language": "en"})
    cid = r.json()["id"]
    dids: list[str] = []
    for fname in ("a.txt", "b.txt", "c.txt"):
        r = await ac.post(
            f"/api/v1/corpora/{cid}/documents",
            files=[("files", (fname, _DOC_TEXT.encode(), "text/plain"))],
        )
        assert r.status_code == 200, r.text
        dids.append(r.json()[0]["id"])
    metas = [
        {"genre": "news", "year": 2021},
        {"genre": "news", "year": 2022},
        {"genre": "academic", "year": 2019},
    ]
    for did, meta in zip(dids, metas, strict=True):
        r = await ac.patch(f"/api/v1/corpora/{cid}/documents/{did}/meta", json={"meta": meta})
        assert r.status_code == 200, r.text
    return cid


# --------------------------------------------------------------------------- #
# Metadata / analysis tools over a seeded corpus
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_metadata_tools_execute_against_seeded_corpus(tmp_path: Path) -> None:
    from ai.tools import execute_tool
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "ai_tools.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed_grouped_corpus(ac, "Tools")

            # 1. get_metadata_schema — fields + coverage summary.
            r = await execute_tool("get_metadata_schema", {"corpus_id": cid})
            assert "error" not in r
            keys = {f["key"] for f in r["fields"]}
            assert {"genre", "year", "proficiency"} <= keys
            genre = next(f for f in r["fields"] if f["key"] == "genre")
            assert genre["coverage_pct"] == 100  # every doc carries genre

            # 2. get_metadata_distribution — value counts incl. per-value docs.
            r = await execute_tool("get_metadata_distribution", {"corpus_id": cid, "field": "genre"})
            assert "error" not in r
            values = {v["value"]: v for v in r["values"]}
            assert values["news"]["documents"] == 2
            assert values["academic"]["documents"] == 1

            # 3. list_documents with the D6 criteria language.
            r = await execute_tool("list_documents", {"corpus_id": cid, "meta_filter": {"genre": "news"}})
            assert len(r["documents"]) == 2
            assert all(d["meta"].get("genre") == "news" for d in r["documents"])
            assert all(str(d["document_id"]) for d in r["documents"])  # cite doc:<id>
            r = await execute_tool(
                "list_documents", {"corpus_id": cid, "meta_filter": {"genre_in": ["news", "academic"]}}
            )
            assert len(r["documents"]) == 3
            r = await execute_tool("list_documents", {"corpus_id": cid, "meta_filter": {"year_exists": True}})
            assert len(r["documents"]) == 3

            # 4. group_frequency — pivot with per-group sizes (E1).
            r = await execute_tool("group_frequency", {"corpus_id": cid, "meta_field": "genre"})
            assert "error" not in r
            assert r["query"]["meta_field"] == "genre"
            group_names = [g["name"] for g in r["groups"]]
            assert "news" in group_names and "academic" in group_names
            sizes = {g["name"]: g for g in r["groups"]}
            assert sizes["news"]["documents"] == 2

            # 5. get_readability — per-document panel wrapped.
            r = await execute_tool("get_readability", {"corpus_id": cid})
            assert "error" not in r
            assert int(r["documents"]) == 3

            # 6. list_subcorpora — saved filters with resolved sizes.
            r = await ac.post(
                f"/api/v1/corpora/{cid}/subcorpora",
                json={"name": "News-only", "filter_criteria": {"genre": "news"}},
            )
            assert r.status_code == 200, r.text
            r = await execute_tool("list_subcorpora", {"corpus_id": cid})
            names = {s["name"]: s for s in r["subcorpora"]}
            assert names["News-only"]["docs"] == 2
    await dispose_db()


@pytest.mark.asyncio
async def test_overview_metadata_side_and_snapshot_digest(tmp_path: Path) -> None:
    from ai.assistant import _corpus_snapshot
    from ai.tools import execute_tool
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "overview.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed_grouped_corpus(ac, "Overview")

            # F-impl-3: get_corpus_overview reports a metadata_side.
            r = await execute_tool("get_corpus_overview", {"corpus_id": cid})
            ms = r.get("metadata_side") or {}
            fields = {f["key"]: f for f in ms.get("schema_fields", [])}
            assert fields["genre"]["coverage_pct"] == 100
            assert fields["proficiency"]["coverage_pct"] == 0  # untagged field visible

            # F-impl-3: the injected snapshot carries the metadata digest.
            snap = await _corpus_snapshot(cid)
            assert snap, "snapshot must not be empty"
            assert "genre" in snap and "coverage" in snap.lower()

            # F-impl-7: the live metadata context block for a named field.
            from ai.assistant import _metadata_context

            ctx = await _metadata_context(cid, "group the documents by genre — how many are news?")
            assert ctx, "the question names genre — live context must be fetched"
            assert "news" in ctx.lower()
    await dispose_db()


@pytest.mark.asyncio
async def test_subcorpus_scoped_keyness_resolves_ids(tmp_path: Path) -> None:
    from ai.tools import execute_tool
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "keyness_scope.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed_grouped_corpus(ac, "Scoped")
            r = await ac.post(
                f"/api/v1/corpora/{cid}/subcorpora",
                json={"name": "News-only", "filter_criteria": {"genre": "news"}},
            )
            news_sid = r.json()["id"]

            # F-impl-2: the keyness tool resolves a saved target scope (E2:
            # comparison_meta rides along with both sides' sizes).
            r = await execute_tool(
                "compute_keyness",
                {"target_corpus_id": cid, "reference_corpus_id": cid,
                 "target_subcorpus_id": news_sid},
            )
            assert "error" not in r
            cm = r.get("comparison_meta") or {}
            assert cm.get("target", {}).get("docs") == 2

            # Unknown subcorpus id → readable question, never a bare 404.
            r = await execute_tool(
                "compute_keyness",
                {"target_corpus_id": cid, "reference_corpus_id": cid,
                 "target_subcorpus_id": "does-not-exist"},
            )
            assert r.get("error") == "invalid_argument_value"
            assert "list_subcorpora" in str(r.get("question", ""))
    await dispose_db()


@pytest.mark.asyncio
async def test_ocr_tools_run_over_caption_seeded_set(tmp_path: Path) -> None:
    from ai.tools import execute_tool
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "ocr_tools.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed_grouped_corpus(ac, "Lens")
            r = await ac.post(f"/api/v1/corpora/{cid}/image-sets", json={"name": "S"})
            iset_id = r.json()["id"]
            r = await ac.post(
                f"/api/v1/image-sets/{iset_id}/images",
                files=[("files", ("poster.png", _png_bytes(), "image/png"))],
            )
            assert r.status_code == 200, r.text
            img_id = r.json()["uploaded"][0]["id"]
            r = await ac.patch(f"/api/v1/images/{img_id}", json={"caption": "Government policy poster"})
            assert r.status_code == 200, r.text

            # F-impl-1.7: OCR tools wrap the Lens endpoints; captions are
            # searched alongside OCR text, so no OCR engine is needed here.
            r = await execute_tool("ocr_search", {"image_set_id": iset_id, "query": "policy"})
            assert "error" not in r
            assert len(r["hits"]) == 1
            assert r["hits"][0]["match"] == "policy"

            r = await execute_tool("ocr_frequency", {"image_set_id": iset_id})
            assert "error" not in r
            items = {row["word"]: row["count"] for row in r["frequency"]}
            assert items.get("policy") == 1
    await dispose_db()


@pytest.mark.asyncio
async def test_tool_contracts_validate_on_real_outputs(tmp_path: Path) -> None:
    """The new contracts' has_data() must agree with what the tools actually
    return — a real payload counts as data, an error dict never does."""
    from ai.tool_contracts import TOOL_CONTRACTS
    from ai.tools import execute_tool
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "contracts.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid = await _seed_grouped_corpus(ac, "Contracts")
            r = await ac.post(
                f"/api/v1/corpora/{cid}/subcorpora",
                json={"name": "News-only", "filter_criteria": {"genre": "news"}},
            )
            assert r.status_code == 200, r.text

            for tool, args in (
                ("get_metadata_schema", {"corpus_id": cid}),
                ("get_metadata_distribution", {"corpus_id": cid, "field": "genre"}),
                ("list_documents", {"corpus_id": cid}),
                ("group_frequency", {"corpus_id": cid, "meta_field": "genre"}),
                ("get_readability", {"corpus_id": cid}),
                ("learner_caf", {"corpus_id": cid}),
                ("list_subcorpora", {"corpus_id": cid}),
            ):
                result = await execute_tool(tool, args)
                assert TOOL_CONTRACTS[tool].has_data(result), f"{tool} output must count as data"

            # An error payload never counts as data (B6 badge semantics) —
            # an unknown corpus answers an error dict, not a distribution.
            r = await execute_tool("get_metadata_distribution", {"corpus_id": "no-such-corpus", "field": "genre"})
            assert not TOOL_CONTRACTS["get_metadata_distribution"].has_data(r)
    await dispose_db()


# --------------------------------------------------------------------------- #
# v2.0.14-rc2 follow-up (CI source-guard fix): _match_meta_documents row
# shapes. The corpus-overview tool passes BARE meta dicts, not tuples — the
# old tail-positional lookup (row[-1]) crashed it with KeyError(0) whenever a
# corpus had a non-CQL subcorpus, and scripts/ci_source_guards.sh (guard 1)
# rightly flagged the positional access. Rows are now unpacked by shape.
# --------------------------------------------------------------------------- #

from ai.tools import _match_meta_documents  # noqa: E402


def test_match_meta_documents_tuple_shapes_still_match() -> None:
    rows3 = [("d1", "a.txt", {"genre": "news"}), ("d2", "b.txt", {"genre": "blog"})]
    rows2 = [("d1", {"genre": "news"}), ("d2", {"genre": "blog"})]
    assert _match_meta_documents({"genre": "news"}, rows3) == ["d1"]
    assert _match_meta_documents({"genre": "news"}, rows2) == ["d1"]
    assert _match_meta_documents({"genre": "blog"}, rows3) == ["d2"]
    # empty criteria and CQL-kind criteria never match here (caller handles CQL)
    assert _match_meta_documents({}, rows3) == []
    assert _match_meta_documents({"kind": "cql", "query": "w"}, rows3) == []


def test_match_meta_documents_year_range_membership_exists() -> None:
    rows = [("d1", "a.txt", {"year": 2015, "genre": "news"}),
            ("d2", "b.txt", {"year": 2020, "genre": "news"})]
    assert _match_meta_documents({"year_min": 2016, "genre_in": ["news"]}, rows) == ["d2"]
    assert _match_meta_documents({"year_max": 2016}, rows) == ["d1"]
    assert _match_meta_documents({"genre_exists": True}, rows) == ["d1", "d2"]
    assert _match_meta_documents({"author_exists": False}, rows) == ["d1", "d2"]


def test_match_meta_documents_bare_meta_dicts_no_longer_crash() -> None:
    """The corpus-overview caller passes bare meta dicts (a latent KeyError(0)
    with the old row[-1] lookup when a corpus had a non-CQL subcorpus)."""
    rows = [{"genre": "news"}, {"genre": "blog"}, {"genre": "news", "year": 2020}]
    matched = _match_meta_documents({"genre": "news"}, rows)
    assert len(matched) == 2
    assert all(m.startswith("row-") for m in matched)
    assert _match_meta_documents({"year_min": 2019}, rows) == ["row-2"]


def test_match_meta_documents_wrong_shape_raises_loudly() -> None:
    """A wrong-shape row must fail loudly, not silently misread meta."""
    with pytest.raises(ValueError):
        _match_meta_documents({"genre": "news"}, [("d1",)])
    with pytest.raises(ValueError):
        _match_meta_documents({"genre": "news"}, [("d1", "a.txt", {"genre": "news"}, "extra")])
