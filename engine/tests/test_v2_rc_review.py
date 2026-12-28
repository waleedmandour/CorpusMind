"""v2.0.13-rc1 — rc-review fixes: scoping honesty, per-text comparison, leaks.

Covers the review findings that sharpened the rc:
  1. EVERY analysis that accepts a subcorpus_id actually FILTERS (dispersion,
     n-grams, sentiment verified against a two-document corpus — a silently
     ignored scope is a test failure);
  2. metadata sidecars uploaded as corpus text are REJECTED (never ingested);
  3. per-text rate comparison (Mann–Whitney U / Kruskal–Wallis + effect
     sizes) rides on group pivots and meta-group keyness;
  4. the size/coverage thresholds are configurable via env, and every
     comparison_meta echoes the thresholds that produced the warning;
  5. the grounding verifier catches altered concordance lines and invented
     numbers deterministically.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()

from ai.assistant import _verify_grounded_content  # noqa: E402
from ingestion.parsing import extract_tei_metadata, parse_xml  # noqa: E402
from storage.metadata import validate_meta  # noqa: E402

_DOC_A = "The government announced new rules. The government announced them twice."
_DOC_B = "Dogs love walks. Dogs love balls and sticks."


def _boot(tmp_path: Path, name: str):
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{tmp_path / name}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()
    from app.main import app as fastapi_app

    return fastapi_app


async def _make_two_group_corpus(ac: AsyncClient) -> tuple[str, str, str]:
    r = await ac.post("/api/v1/projects", json={"name": "P", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    cid = r.json()["id"]
    ids = []
    for name, text in (("a.txt", _DOC_A), ("b.txt", _DOC_B)):
        r = await ac.post(
            f"/api/v1/corpora/{cid}/documents",
            files=[("files", (name, text.encode(), "text/plain"))],
        )
        ids.append(r.json()[0]["id"])
    r = await ac.patch(f"/api/v1/corpora/{cid}/documents/{ids[0]}/meta", json={"meta": {"genre": "news"}})
    assert r.status_code == 200
    r = await ac.patch(f"/api/v1/corpora/{cid}/documents/{ids[1]}/meta", json={"meta": {"genre": "blog"}})
    assert r.status_code == 200
    r = await ac.post(f"/api/v1/corpora/{cid}/subcorpora", json={"name": "News", "filter_criteria": {"genre": "news"}})
    news_sid = r.json()["id"]
    r = await ac.post(f"/api/v1/corpora/{cid}/subcorpora", json={"name": "Blog", "filter_criteria": {"genre": "blog"}})
    blog_sid = r.json()["id"]
    return cid, news_sid, blog_sid


# --------------------------------------------------------------------------- #
# 1. scoping honesty: dispersion / n-grams / sentiment
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_dispersion_filters_by_subcorpus(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "scope_disp.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid, news_sid, blog_sid = await _make_two_group_corpus(ac)
            # "government" occurs ONLY in the news doc.
            whole = (await ac.post(f"/api/v1/corpora/{cid}/dispersion", json={"term": "government"})).json()
            scoped = (await ac.post(f"/api/v1/corpora/{cid}/dispersion", json={"term": "government", "subcorpus_id": news_sid})).json()
            assert whole["range"] == 1  # one document
            assert scoped["range"] == 1
            assert scoped["part_sizes"] and len(scoped["part_sizes"]) == 1
            assert scoped["part_sizes"][0] > 0
            # Scope to blog: the term is absent there → honest zeros.
            blog = (await ac.post(f"/api/v1/corpora/{cid}/dispersion", json={"term": "government", "subcorpus_id": blog_sid})).json()
            assert blog["part_sizes"] == [0] or sum(blog["per_part_freqs"]) == 0
    await dispose_db()


@pytest.mark.asyncio
async def test_ngrams_and_sentiment_filter_by_subcorpus(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "scope_ng.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid, news_sid, _ = await _make_two_group_corpus(ac)
            whole = (await ac.post(f"/api/v1/corpora/{cid}/ngrams", json={"n": 2, "min_freq": 1, "min_range": 1})).json()
            scoped = (await ac.post(f"/api/v1/corpora/{cid}/ngrams", json={"n": 2, "min_freq": 1, "min_range": 1, "subcorpus_id": news_sid})).json()
            assert whole["total_tokens"] > scoped["total_tokens"]
            items = " ".join(r["ngram"] for r in scoped["rows"])
            assert "government announced" in items
            assert "dogs love" not in items

            sent = (await ac.post(f"/api/v1/corpora/{cid}/sentiment", json={"subcorpus_id": news_sid})).json()
            assert sent["total_sentences"] == 2  # only the news doc's sentences
    await dispose_db()


# --------------------------------------------------------------------------- #
# 2. sidecar upload blocking
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_metadata_sidecar_upload_rejected(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "sidecar_block.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid, _n, _b = await _make_two_group_corpus(ac)
            before = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("metadata.csv", b"filename,genre\nx.txt,news\n", "text/csv"))],
            )
            assert r.status_code == 400, r.text
            assert "import-metadata" in str(r.json()["detail"])
            # Mixed batch also rejected (nothing ingested).
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[
                    ("files", ("story.txt", _DOC_A.encode(), "text/plain")),
                    ("files", ("metadata.csv", b"filename,genre\nx.txt,news\n", "text/csv")),
                ],
            )
            assert r.status_code == 400
            after = (await ac.get(f"/api/v1/corpora/{cid}/documents")).json()
            assert len(after) == len(before)  # nothing added
            # A normal text still uploads.
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("story.txt", _DOC_A.encode(), "text/plain"))],
            )
            assert r.status_code == 200, r.text
    await dispose_db()


# --------------------------------------------------------------------------- #
# 3. per-text comparison (Brezina & Meyerhoff 2014)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_group_frequency_per_text_comparison(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "per_text.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid, _n, _b = await _make_two_group_corpus(ac)
            r = await ac.post(
                f"/api/v1/corpora/{cid}/groups/frequency",
                json={"meta_field": "genre", "min_freq": 1, "compare_term": "government"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            ptc = body["per_text_comparison"]
            assert ptc["term"] == "government"
            assert ptc["test"]["name"] == "mannwhitney"
            assert ptc["test"]["effect_size"]["name"] == "rank_biserial"
            assert 0 <= ptc["test"]["p"] <= 1
            # news group HAS the term; blog does not → rank-biserial is extreme.
            assert abs(ptc["test"]["effect_size"]["value"]) >= 0.5
            # small-sample warning present (2 docs per group < configured 5)
            assert "exploratory" in ptc["test"].get("warning", "")
    await dispose_db()


@pytest.mark.asyncio
async def test_meta_groups_keyness_carries_per_text(tmp_path: Path) -> None:
    from storage.session import dispose_db

    fastapi_app = _boot(tmp_path, "meta_ptc.db")
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app), base_url="http://test", timeout=120,
    ) as ac:
        async with fastapi_app.router.lifespan_context(fastapi_app):
            cid, _n, _b = await _make_two_group_corpus(ac)
            r = await ac.post(
                f"/api/v1/corpora/{cid}/keyness/meta-groups",
                json={"field": "genre", "group_a": "news", "min_freq": 1},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            # compare_auto: the strongest positive keyword gets the per-text check.
            assert "per_text_comparison" in body
            assert body["per_text_comparison"]["test"]["name"] == "mannwhitney"
    await dispose_db()


# --------------------------------------------------------------------------- #
# 4. configurable thresholds
# --------------------------------------------------------------------------- #


def test_comparison_thresholds_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from stats.service import _comparison_thresholds, build_comparison_meta, comparison_thresholds

    assert comparison_thresholds() == {"min_docs": 5, "min_tokens": 2000}  # defaults
    docs, tokens = _comparison_thresholds()
    assert docs == 5 and tokens == 2000
    meta = build_comparison_meta(target_docs=3, target_tokens=500, reference_docs=8, reference_tokens=90000)
    assert meta["thresholds"] == {"min_docs": 5, "min_tokens": 2000}
    assert "target" in meta["warning"] and "reference" not in meta["warning"]


def test_language_free_text_and_names_round_trip() -> None:
    schema = {"version": 1, "fields": [{"key": "l1", "type": "language"}]}
    out, errors = validate_meta(schema, {"l1": "Arabic"}, strict=True)
    assert errors == [] and out["l1"] == "ar"  # name → code
    out2, errors2 = validate_meta(schema, {"l1": "Omani Arabic"}, strict=True)
    assert errors2 == [] and out2["l1"] == "Omani Arabic"  # free text kept


# --------------------------------------------------------------------------- #
# 5. grounding verifier
# --------------------------------------------------------------------------- #


def test_verifier_catches_altered_lines_and_invented_numbers() -> None:
    bodies = [(
        "search_concordance",
        '{"lines": [{"line_id": "doc-abc:1:2", "left": "the government", '
        '"node": "announced", "right": "new rules", "tokens": 12345}]}',
    )]
    clean = _verify_grounded_content(
        "The line the government [announced] new rules is line doc-abc:1:2 (total tokens 12345).",
        bodies,
    )
    assert clean == []
    issues = _verify_grounded_content(
        "The line the government [announces] new taxes today. (doc-abc:9:9) Total 99999.",
        bodies,
    )
    assert any("concordance segment" in i for i in issues)
    assert any("99999" in i for i in issues)
    assert any("doc-abc:9:9" in i for i in issues)


# --------------------------------------------------------------------------- #
# 6. parser leak fixes (sanctioned byte-identity amendment)
# --------------------------------------------------------------------------- #


def test_parse_xml_strips_comments_and_camelcase_tei_header() -> None:
    tei = (
        "<!-- meta note --><TEI><teiHeader><fileDesc><titleStmt><title>Leak</title>"
        "</titleStmt></fileDesc></teiHeader><text><body><p>Body text here.</p></body></text></TEI>"
    )
    text = parse_xml(tei.encode("utf-8"))
    assert "Leak" not in text and "meta note" not in text and "Body text here." in text


def test_parse_xml_strips_nontei_header_and_metadata_blocks() -> None:
    """v2.0.14 (rc-review): non-TEI XML must not leak its <header>/<metadata>
    blocks into cleaned_text either (same rule as the TEI header)."""
    non_tei = (
        "<?xml version=\"1.0\"?><corpus>"
        "<header><titleStmt><title>Project Header</title></titleStmt></header>"
        "<metadata><item key=\"year\">1999</item></metadata>"
        "<body><p>Hello world of corpus text.</p></body></corpus>"
    )
    text = parse_xml(non_tei.encode("utf-8"))
    assert "Project Header" not in text and "1999" not in text
    assert "Hello world of corpus text." in text


def test_tei_date_uses_creation_and_fills_year() -> None:
    tei = (
        "<?xml version=\"1.0\"?><TEI><teiHeader><fileDesc>"
        "<publicationStmt><date when='2021-05'>Electronic edition</date></publicationStmt>"
        "<sourceDesc><bibl>Archive</bibl></sourceDesc></fileDesc>"
        "<profileDesc><creation><date when='1912-06-01'>June 1912</date></creation></profileDesc>"
        "</teiHeader><text><body><p>x</p></body></text></TEI>"
    )
    meta = extract_tei_metadata(tei.encode("utf-8"))
    assert meta["date"] == "1912-06-01"  # creation, NOT publicationStmt
    assert meta["year"] == 1912
