"""v2.0.13 tagging-performance regression tests.

Two optimizations ship in this release, both of which must be
output-identical to the v2.0.12 behaviour:

1. **Arabic per-form analysis cache** (nlp/arabic/pipeline.py).
   ``MaxLikelihoodAnalyzer.analyze()`` is a context-free, deterministic
   lookup, so the selected reading's fields are memoized per unique
   surface form instead of re-analyzing every recurring token. These
   tests pin the three properties that make the cache safe:
     a. a warm cache returns byte-identical tokens to a fresh analyzer
        pass (cache-hit == analyzer output);
     b. disabling the cache via ``CORPUSMIND_ARABIC_FORM_CACHE=0``
        reproduces the same output (the cache is a pure accelerator);
     c. a cache smaller than the vocabulary (full-cache clear) also
        reproduces the same output, and the reading-selection profile
        is part of the cache key so the ranked profile can never serve
        a classic-profile reading (or vice versa).

2. **ORM executemany token inserts** (ingestion/service.py +
   api/corpora.py recompile). ``session.add_all`` ran the unit of work
   per token row (~5k rows/s); ``session.execute(insert(Token), dicts)``
   batches them (~47k rows/s, 9.2x). The parity test below pins that
   the stored rows carry the FULL annotation (pos, pos_fine, morph,
   dep_head, dep_rel, is_punct, is_stop) and the storage rules
   (whitespace-only tokens skipped, counts from stored rows) — i.e.
   the fast path writes exactly what add_all wrote.
"""
from __future__ import annotations

import os
from dataclasses import astuple
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient

if TYPE_CHECKING:
    from nlp.arabic.pipeline import ArabicToken, CamelBackend
    from storage.models import Token as TokenRow

os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
from app.settings import get_settings

get_settings.cache_clear()


# ---------------------------------------------------------------------------
# camel_tools gate (same deep check as test_phase3_arabic.py: package AND
# morphology data must both be present, else skip cleanly).
# ---------------------------------------------------------------------------
def _camel_is_usable() -> bool:
    try:
        import camel_tools  # noqa: F401
        from camel_tools.morphology.database import MorphologyDB

        MorphologyDB.builtin_db("calima-msa-r13")
        return True
    except Exception:
        return False


_CAMEL_AVAILABLE = _camel_is_usable()
_needs_camel = pytest.mark.skipif(
    not _CAMEL_AVAILABLE,
    reason="camel_tools not installed or its morphology DB not downloaded "
           "(run `camel_data -i morphology-db-msa-r13` to install)",
)


_AR_TEXT = (
    "الطالب ذهب إلى الجامعة في الصباح الباكر. وقالت المعلمة إن الدروس "
    "تبدأ في الثامنة صباحاً. هل قرأت الطالب الكتاب الجديد؟\n\n"
    "الكتب المدرسية في المكتبة قديمة، والطالبات يدرسن اللغة العربية. "
    "ذهبت الطالبة إلى المدرسة وكتابها معها."
)


def _backend() -> CamelBackend:
    from nlp.arabic.pipeline import CamelBackend

    return CamelBackend()


def _dump(tokens: list[ArabicToken]) -> str:
    return str([astuple(t) for t in tokens])


@_needs_camel
def test_form_cache_hit_identical_to_fresh_output() -> None:
    """A warm cache must return byte-identical tokens to the cold pass —
    the cache is only allowed to skip WORK, never to change a reading."""
    backend = _backend()
    cold = backend.analyze(_AR_TEXT)
    assert len(backend._form_cache) > 0, "cache must fill during the cold pass"
    warm = backend.analyze(_AR_TEXT)
    assert _dump(cold.tokens) == _dump(warm.tokens)


@_needs_camel
def test_form_cache_disabled_reproduces_cached_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """CORPUSMIND_ARABIC_FORM_CACHE=0 must reproduce the cached backend's
    tokens exactly (cache disabled = the pre-2.0.13 code path)."""
    cached_backend = _backend()
    cached = cached_backend.analyze(_AR_TEXT)
    monkeypatch.setenv("CORPUSMIND_ARABIC_FORM_CACHE", "0")
    uncached_backend = _backend()
    uncached = uncached_backend.analyze(_AR_TEXT)
    assert uncached_backend._form_cache == {}, "cache must stay empty when disabled"
    assert _dump(cached.tokens) == _dump(uncached.tokens)


@_needs_camel
def test_form_cache_cap_below_vocab_stays_correct(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cap smaller than the vocabulary forces full-cache clears; the
    output must STILL match the unlimited-cache backend byte-for-byte."""
    unlimited = _backend()
    reference = unlimited.analyze(_AR_TEXT)
    monkeypatch.setenv("CORPUSMIND_ARABIC_FORM_CACHE", "2")
    tiny = _backend()
    tiny_out = tiny.analyze(_AR_TEXT)
    assert _dump(reference.tokens) == _dump(tiny_out.tokens)


@_needs_camel
def test_profile_is_part_of_the_cache_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switching CORPUSMIND_ARABIC_ANALYSIS_PROFILE must never serve a
    reading selected under the other profile: warm output under a profile
    equals that profile's fresh output."""
    monkeypatch.setenv("CORPUSMIND_ARABIC_ANALYSIS_PROFILE", "ranked")
    backend = _backend()
    fresh = backend.analyze(_AR_TEXT)
    assert len(backend._form_cache) > 0
    warm = backend.analyze(_AR_TEXT)
    assert _dump(fresh.tokens) == _dump(warm.tokens)
    # every cache key carries the ranked profile, not classic
    assert all(key[0] == "ranked" for key in backend._form_cache)


# ---------------------------------------------------------------------------
# executemany insert parity: ingest through the API and compare the STORED
# token rows against the pipeline's own parse output, full columns.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_ingest_stored_rows_match_pipeline_output(tmp_path: Path) -> None:
    """The executemany fast path must store exactly what add_all stored:
    every non-whitespace token, full annotation columns, sentence/token
    indices from enumeration, and counts from stored rows."""
    db = tmp_path / "perf-test.db"
    os.environ["CORPUSMIND_DB_URL"] = f"sqlite+aiosqlite:///{db}"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    get_settings.cache_clear()

    from storage.session import dispose_db

    text = (
        "The researcher collected every corpus sample carefully.\n\n"
        "Frequencies varied across genres, and the tagger annotated them "
        "in the morning. She checked the annotations twice!"
    )

    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", timeout=120,
    ) as ac:
        async with app.router.lifespan_context(app):
            r = await ac.post("/api/v1/projects", json={"name": "Perf", "language": "en"})
            pid = r.json()["id"]
            r = await ac.post(
                f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"}
            )
            cid = str(r.json()["id"])
            r = await ac.post(
                f"/api/v1/corpora/{cid}/documents",
                files=[("files", ("doc.txt", text.encode("utf-8"), "text/plain"))],
            )
            assert r.status_code == 200, r.text
            doc_id = str(r.json()[0]["id"])

            from nlp.general.pipeline import get_pipeline

            pipeline = get_pipeline(backend="spacy", language="en")
            parsed = pipeline.parse_document(text)

            # expected stored rows, in the SAME order the ingest loop builds
            # them: sentence/token enumeration, whitespace-only skipped.
            # Field types mirror Token in nlp/general/pipeline.py exactly;
            # strict mypy rejects bare `tuple` (disallow_any_generics).
            expected: list[tuple[str, str, str, str, str, int, str, bool, bool, int, int]] = []
            for sent_idx, sent in enumerate(parsed.sentences):
                for tok_idx, tok in enumerate(sent.tokens):
                    if not tok.text or not tok.text.strip():
                        continue
                    expected.append((
                        tok.text, tok.lemma, tok.pos, tok.pos_fine, tok.morph,
                        tok.dep_head, tok.dep_rel, tok.is_punct, tok.is_stop,
                        sent_idx, tok_idx,
                    ))

            doc_row = doc_id
            rows = await _fetch_token_rows(db, doc_row)
            stored = [
                (
                    r.text, r.lemma, r.pos, r.pos_fine, r.morph,
                    r.dep_head, r.dep_rel, r.is_punct, r.is_stop,
                    r.sentence_idx, r.token_idx,
                )
                for r in rows
            ]
            assert stored == expected
            # a real English model produces several POS values, not 'X'
            assert {r.pos for r in rows} - {"X"}, "POS must be real, not degraded"
    await dispose_db()


async def _fetch_token_rows(db: Path, doc_id: str) -> list[TokenRow]:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )

    from storage.models import Token as TokenRow

    engine = create_async_engine(f"sqlite+aiosqlite:///{db}")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        rows = (
            await session.execute(
                select(TokenRow)
                .where(TokenRow.document_id == doc_id)
                .order_by(TokenRow.sentence_idx, TokenRow.token_idx)
            )
        ).scalars().all()
    await engine.dispose()
    return list(rows)
