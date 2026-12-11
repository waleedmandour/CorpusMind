"""v2.0.8 — corpus-cleaning feature audit fixes, pinned by regression tests.

The A-to-Z audit of the cleaning feature (clean_text unit ops + the
POST /corpora/{cid}/clean route + the recompile interaction) found seven
real defects. This file pins each fix:

1. Parity: cleaning stored whitespace-only token rows ingest/recompile never
   store (spaCy emits one token per newline; blank fallback tokenizers emit
   raw whitespace). Those rows pass _is_real_token (pos='X', is_punct=False)
   and polluted frequency/KWIC with blank entries.
2. Honest counts: clean/ingest now count STORED rows, so corpus.stats,
   the version row, the clean response and the actual DB rows agree.
3. Degraded honesty: the v_cleaned version row and pipeline_recipe now carry
   the same :degraded-blank marker ingest/recompile write, so the next
   upload REUSES the version instead of creating a phantom second version
   holding only the new document's tokens.
4. Tagset preservation: the recipe is merged, not replaced — the user's
   per-corpus tagset choice no longer silently reverts to 'upos'.
5. strip_zwnj / strip_direction_marks are real request fields (strip_zwnj
   existed in CleaningOptions since v1.2.11 but was silently dropped by the
   request model; bidi controls from Word/RTF conversions had no option at
   all).
6. remove_punctuation covers Arabic sentence punctuation (، ؛ ؟ ۔);
   stopword removal is case-insensitive and punctuation-stripped; both
   linguistic filters preserve line structure.
7. Recompile prunes superseded annotation versions after a fully-successful
   re-run (they were pure duplicates — each recompile doubled the token
   table; field report: a 2M-token corpus grew past 5M rows).
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from ingestion.cleaning import CleaningOptions, clean_text

_DB_PATH = "/tmp/cm-clean-tests/clean-test.db"


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    """Fresh app + FILE-backed DB per test (the :memory: URL keeps its rows
    inside the app's pooled connection, which direct sqlite3 reads cannot
    see — same reasoning as test_ingest_write_lock.py)."""
    global _DB_PATH
    _DB_PATH = str(tmp_path / "clean-test.db")
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")

    from app.settings import get_settings
    get_settings.cache_clear()
    from storage.session import _engine, dispose_db
    getattr(_engine, "clear", lambda: None)()

    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        async with app.router.lifespan_context(app):
            yield ac
    await dispose_db()


def _rows(query: str) -> list[sqlite3.Row]:
    con = sqlite3.connect(_DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        return list(con.execute(query).fetchall())
    finally:
        con.close()


# --------------------------------------------------------------------------- #
# Unit level: clean_text operations
# --------------------------------------------------------------------------- #


def test_direction_marks_stripped_only_when_opted_in() -> None:
    text = "a\u200eb\u200fc\u202ad\u202be\u2066f\u2067g\u202ch"
    default = clean_text(text, CleaningOptions())
    assert "\u200e" in default and "\u202a" in default and "\u2066" in default
    stripped = clean_text(text, CleaningOptions(strip_direction_marks=True))
    for mark in "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069":
        assert mark not in stripped
    assert stripped == "abcdefgh"


def test_strip_zwnj_still_available_unit_level() -> None:
    out = clean_text("کتاب\u200cها", CleaningOptions(strip_zwnj=True))
    assert "\u200c" not in out
    # default keeps ZWNJ (meaningful inside Persian/Urdu words)
    assert "\u200c" in clean_text("کتاب\u200cها", CleaningOptions())


def test_remove_punctuation_covers_arabic_punctuation() -> None:
    out = clean_text("كتاب، وقال؛ ماذا؟ انتهى۔", CleaningOptions(remove_punctuation=True))
    for punct in "\u060C\u061B\u061F\u06D4":
        assert punct not in out


def test_remove_stopwords_case_insensitive_and_structure_preserving() -> None:
    text = "The cat is on the mat.\n\nThe dog is here."
    out = clean_text(text, CleaningOptions(remove_stopwords=True))
    words = out.lower().split()
    assert "the" not in words and "is" not in words
    # paragraph boundary survives (previously the whole document flattened
    # into one line, destroying sentence/paragraph-scoped stats)
    assert "\n\n" in out
    # punctuation-stripped match: "mat." matched as "mat"
    assert "mat." in out


def test_filter_short_tokens_preserves_lines() -> None:
    text = "a bb ccc\n\nd 4444 e"
    out = clean_text(text, CleaningOptions(min_token_length=2))
    assert "\n\n" in out
    assert "a" not in out.split() and "bb" in out.split()


def test_clean_text_idempotent() -> None:
    opts = CleaningOptions(
        remove_punctuation=True, lowercase=True, remove_stopwords=True,
        strip_direction_marks=True, min_token_length=2,
    )
    text = "The Cat, sat!\n\nOn the mat — visit https://a.b/c\u200f ok\u200cay"
    assert clean_text(clean_text(text, opts), opts) == clean_text(text, opts)


# --------------------------------------------------------------------------- #
# API level: the clean route end-to-end
# --------------------------------------------------------------------------- #


async def _mk_corpus(client: AsyncClient, name: str, lang: str = "en") -> str:
    r = await client.post("/api/v1/projects", json={"name": name + "-proj", "language": lang})
    pid = r.json()["id"]
    r = await client.post(f"/api/v1/projects/{pid}/corpora", json={"name": name, "language": lang})
    return str(r.json()["id"])


async def _upload(client: AsyncClient, cid: str, fname: str, text: str) -> None:
    r = await client.post(
        f"/api/v1/corpora/{cid}/documents",
        files={"files": (fname, text.encode("utf-8"), "text/plain")},
    )
    assert r.status_code == 200, r.text[:300]


@pytest.mark.asyncio
async def test_clean_parity_no_whitespace_rows_and_honest_counts(client: AsyncClient) -> None:
    cid = await _mk_corpus(client, "Parity")
    # Two lines — the tokenizer emits a whitespace token for the newline.
    await _upload(client, cid, "a.txt", "The cat sat.\nIt purred softly!")

    where = f"av.corpus_id='{cid}'"
    rows = _rows(
        f"SELECT t.text FROM tokens t JOIN annotation_versions av ON t.version_id=av.id WHERE {where}"
    )
    # Ingest honesty: stats already count only STORED rows.
    stats = json.loads(_rows(f"SELECT stats FROM corpora WHERE id='{cid}'")[0]["stats"])
    assert stats["token_count"] == len(rows)
    assert all(r["text"].strip() for r in rows)

    r = await client.post(f"/api/v1/corpora/{cid}/clean", json={"lowercase": True})
    assert r.status_code == 200, r.text[:300]
    body = r.json()

    rows2 = _rows(
        f"SELECT t.text FROM tokens t JOIN annotation_versions av ON t.version_id=av.id WHERE {where}"
    )
    # Parity: cleaning never stores whitespace-only rows (it used to — spaCy
    # emits one token per newline, and blank fallbacks emit raw whitespace).
    assert all(r["text"].strip() for r in rows2)
    # Honest counts: response == version row == corpus stats == DB rows.
    assert body["new_token_count"] == len(rows2)
    ver = _rows(f"SELECT token_count FROM annotation_versions WHERE corpus_id='{cid}'")[0]
    assert ver["token_count"] == len(rows2)
    stats2 = json.loads(_rows(f"SELECT stats FROM corpora WHERE id='{cid}'")[0]["stats"])
    assert stats2["token_count"] == len(rows2)


@pytest.mark.asyncio
async def test_clean_records_degraded_and_preserves_tagset(client: AsyncClient) -> None:
    cid = await _mk_corpus(client, "Honest")
    await _upload(client, cid, "a.txt", "Alpha beta gamma. Alpha again!")
    r = await client.patch(f"/api/v1/corpora/{cid}/tagset", json={"tagset": "ptb"})
    assert r.status_code == 200, r.text[:200]

    r = await client.post(f"/api/v1/corpora/{cid}/clean", json={})
    assert r.status_code == 200, r.text[:300]

    cor = (await client.get(f"/api/v1/corpora/{cid}")).json()
    recipe = cor["pipeline_recipe"]
    # Tagset preservation: the recipe is merged, not replaced wholesale.
    assert recipe.get("tagset") == "ptb"
    # Degraded honesty (sandbox/CI: en_core_web_sm may be absent → blank
    # pipeline). When the pipeline is degraded the recipe and the version
    # row must say so; when a real model IS installed both stay honest.
    versions = _rows(f"SELECT model_name FROM annotation_versions WHERE corpus_id='{cid}'")
    assert len(versions) == 1
    if recipe.get("degraded"):
        assert versions[0]["model_name"].endswith(":degraded-blank")
    else:
        assert not versions[0]["model_name"].endswith(":degraded-blank")


@pytest.mark.asyncio
async def test_strip_zwnj_and_direction_marks_via_api(client: AsyncClient) -> None:
    cid = await _mk_corpus(client, "Invisible")
    await _upload(client, cid, "a.txt", "co\u200coperate word\u200fnext\u202aok")

    r = await client.post(
        f"/api/v1/corpora/{cid}/clean",
        json={"strip_zwnj": True, "strip_direction_marks": True},
    )
    assert r.status_code == 200, r.text[:300]

    doc = _rows(f"SELECT cleaned_text FROM documents WHERE corpus_id='{cid}'")[0]["cleaned_text"]
    assert "\u200c" not in doc
    for mark in "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069":
        assert mark not in doc
    assert "cooperate" in doc


@pytest.mark.asyncio
async def test_clean_version_reused_by_next_upload(client: AsyncClient) -> None:
    """The audit's S7 visibility trap: after a clean, the next upload used to
    mismatch the recipe (degraded suffix dropped by clean) and create a
    second version holding ONLY the new document's tokens, while corpus.stats
    still reported the full total."""
    cid = await _mk_corpus(client, "Trap")
    await _upload(client, cid, "a.txt", "One two three. Four five six.")
    r = await client.post(f"/api/v1/corpora/{cid}/clean", json={"lowercase": True})
    assert r.status_code == 200, r.text[:300]

    await _upload(client, cid, "b.txt", "Fresh document words here!")
    versions = _rows(
        f"SELECT version_label, model_name, token_count FROM annotation_versions "
        f"WHERE corpus_id='{cid}' ORDER BY created_at"
    )
    # The clean-created version matches the ingest label → reused, not duplicated.
    assert len(versions) == 1
    stats = json.loads(_rows(f"SELECT stats FROM corpora WHERE id='{cid}'")[0]["stats"])
    assert stats["token_count"] == versions[0]["token_count"]


@pytest.mark.asyncio
async def test_recompile_prunes_superseded_versions(client: AsyncClient) -> None:
    """Recompile used to keep every old version forever — each recompile
    doubled the corpus's token rows (field report: 2M tokens → 5M+ rows)."""
    cid = await _mk_corpus(client, "Prune")
    await _upload(client, cid, "a.txt", "Alpha beta. Gamma delta.")
    await _upload(client, cid, "b.txt", "Epsilon zeta. Eta theta.")

    r1 = await client.post(f"/api/v1/corpora/{cid}/recompile")
    assert r1.status_code == 200
    assert r1.json()["success"] is True

    r2 = await client.post(f"/api/v1/corpora/{cid}/recompile")
    assert r2.status_code == 200
    assert r2.json()["success"] is True
    # The first recompile's version was pruned by the second (full success).
    assert r2.json()["pruned_versions"] >= 1

    versions = _rows(f"SELECT id FROM annotation_versions WHERE corpus_id='{cid}'")
    assert len(versions) == 1
    rows = _rows(
        f"SELECT t.id FROM tokens t JOIN annotation_versions av ON t.version_id=av.id "
        f"WHERE av.corpus_id='{cid}'"
    )
    stats = json.loads(_rows(f"SELECT stats FROM corpora WHERE id='{cid}'")[0]["stats"])
    assert stats["token_count"] == len(rows)
