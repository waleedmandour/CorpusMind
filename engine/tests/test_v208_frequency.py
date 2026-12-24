"""v2.0.8 defect A2 — total_types counted after LIMIT; root/pattern unlimited.

Field report: the Frequency panel showed "N types" where N was capped by the
display limit (limit=200 in the UI), so a 5,000-type corpus reported 200
types. Root cause: the word/lemma/pos aggregation applied .limit() to the
GROUP BY query and total_types was len(rows_raw) — the post-LIMIT row count.
The root/pattern path had the inverse problem: it aggregated the whole morph
layer with NO limit at all, returning unbounded rows.

Fix contract (v2.0.8):
  - total_types counts ALL types in scope (post filters, pre-LIMIT);
  - the LIMIT applies to the returned rows for every unit, root/pattern
    included.

Tests seed ORM corpora directly (test_cql.py pattern) so no tagger runs.
"""
from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest


@pytest.fixture
async def freq_env() -> AsyncIterator[tuple[str, str]]:
    """Fresh app + two seeded corpora; yields (en_cid, ar_cid)."""
    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app  # imported AFTER env is pinned
    from storage.session import dispose_db

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import AnnotationVersion, Corpus, Document, Project, Token

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            p = Project(name="V208", language="en")
            s.add(p)
            await s.flush()

            c = Corpus(project_id=p.id, name="EN", language="en")
            s.add(c)
            await s.flush()
            v = AnnotationVersion(corpus_id=c.id, version_label="v1", model_name="test")
            s.add(v)
            await s.flush()
            d = Document(corpus_id=c.id, filename="en.txt", cleaned_text="seed")
            s.add(d)
            await s.flush()

            # 13 distinct word types: "the" x4 (most frequent) + w01..w12 x1.
            # With limit=5 the old code reported total_types=5 (len after LIMIT).
            words = ["the"] * 4 + [f"w{i:02d}" for i in range(1, 13)]
            for idx, w in enumerate(words):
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

            ca = Corpus(project_id=p.id, name="AR", language="ar")
            s.add(ca)
            await s.flush()
            va = AnnotationVersion(corpus_id=ca.id, version_label="v1", model_name="test")
            s.add(va)
            await s.flush()
            da = Document(corpus_id=ca.id, filename="ar.txt", cleaned_text="seed")
            s.add(da)
            await s.flush()

            # 12 distinct roots across 30 tokens: r01 x10 (most frequent),
            # r02 x8, r03 x6, then r04..r12 x1 each. With limit=5 the
            # root list must show exactly 5 rows while total_types stays 12.
            # Patterns alternate فاعل/مفعول so the pattern unit has 2 types.
            roots = ["r01"] * 10 + ["r02"] * 8 + ["r03"] * 6 + [f"r{i:02d}" for i in range(4, 13)]
            for idx, r in enumerate(roots):
                s.add(
                    Token(
                        version_id=va.id,
                        document_id=da.id,
                        sentence_idx=0,
                        token_idx=idx,
                        text=f"ت{idx}",
                        lemma=f"ل{idx}",
                        pos="NOUN",
                        pos_fine="noun",
                        morph=f"root={r}|stem=س{idx}|pattern={'فاعل' if idx % 2 == 0 else 'مفعول'}",
                        is_punct=False,
                    )
                )
            await s.flush()
            yield c.id, ca.id
    await dispose_db()


@pytest.mark.asyncio
async def test_word_total_types_counts_all_types_not_the_limit(freq_env) -> None:
    """limit=5 on a 13-type corpus must still report total_types=13."""
    from stats.service import compute_frequency
    from storage.session import session_scope

    en_cid, _ = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, en_cid, unit="word", limit=5)
    assert len(r.rows) == 5, "LIMIT must still cap the returned rows"
    assert r.total_types == 13, (
        f"total_types must count all types in scope, got {r.total_types} "
        "(the old code returned len(rows) after LIMIT)"
    )
    assert r.rows[0]["item"] == "the" and r.rows[0]["freq"] == 4


@pytest.mark.asyncio
async def test_lemma_and_pos_paths_count_all_types(freq_env) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    en_cid, _ = freq_env
    async with session_scope() as session:
        r_lemma = await compute_frequency(session, en_cid, unit="lemma", limit=5)
        r_pos = await compute_frequency(session, en_cid, unit="pos", limit=2)
    assert len(r_lemma.rows) == 5
    assert r_lemma.total_types == 13
    assert len(r_pos.rows) == 1  # one POS type (NOUN); limit=2 does not bind
    assert r_pos.total_types == 1


@pytest.mark.asyncio
async def test_root_unit_applies_limit(freq_env) -> None:
    """The root list must be capped by limit (it previously returned all 12)."""
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, ar_cid = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="root", limit=5)
    assert len(r.rows) == 5, (
        f"root rows must be capped by limit, got {len(r.rows)} "
        "(the old morph scan applied no limit at all)"
    )
    assert r.rows[0]["item"] == "r01" and r.rows[0]["freq"] == 10


@pytest.mark.asyncio
async def test_root_total_types_is_all_types_under_limit(freq_env) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, ar_cid = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="root", limit=5)
    assert r.total_types == 12, (
        f"root total_types must count all 12 types, got {r.total_types}"
    )


@pytest.mark.asyncio
async def test_pattern_unit_applies_limit(freq_env) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, ar_cid = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="pattern", limit=1)
    # two pattern types in scope (فاعل x17, مفعول x16); limit=1 shows one
    assert len(r.rows) == 1
    assert r.total_types == 2
