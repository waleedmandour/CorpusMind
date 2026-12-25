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
async def test_word_total_types_counts_all_types_not_the_limit(freq_env: tuple[str, str]) -> None:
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
async def test_lemma_and_pos_paths_count_all_types(freq_env: tuple[str, str]) -> None:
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
async def test_root_unit_applies_limit(freq_env: tuple[str, str]) -> None:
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
async def test_root_total_types_is_all_types_under_limit(freq_env: tuple[str, str]) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, ar_cid = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="root", limit=5)
    assert r.total_types == 12, (
        f"root total_types must count all 12 types, got {r.total_types}"
    )


@pytest.mark.asyncio
async def test_pattern_unit_applies_limit(freq_env: tuple[str, str]) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, ar_cid = freq_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="pattern", limit=1)
    # two pattern types in scope (فاعل x17, مفعول x16); limit=1 shows one
    assert len(r.rows) == 1
    assert r.total_types == 2


# --------------------------------------------------------------------------- #
# v2.0.8 (A3) — CAMeL "punc" vs "punct"; query-time filter for stored corpora
# --------------------------------------------------------------------------- #


@pytest.fixture
async def punct_env() -> AsyncIterator[tuple[str, str]]:
    """Arabic corpus stored as a legacy CAMeL tagging (is_punct=False on
    every token, punctuation carried only by pos_fine="punc") plus an
    English corpus for the non-Arabic guard. Yields (ar_cid, en_cid)."""
    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app
    from storage.session import dispose_db

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import AnnotationVersion, Corpus, Document, Project, Token

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            p = Project(name="V208P", language="ar")
            s.add(p)
            await s.flush()

            # Stored the way old CAMeL corpora look: pos_fine="punc" with
            # is_punct=False (the old pipeline check only matched "punct").
            ca = Corpus(project_id=p.id, name="AR legacy", language="ar")
            s.add(ca)
            await s.flush()
            va = AnnotationVersion(corpus_id=ca.id, version_label="v1", model_name="camel-test")
            s.add(va)
            await s.flush()
            da = Document(corpus_id=ca.id, filename="ar.txt", cleaned_text="seed")
            s.add(da)
            await s.flush()

            rows = [
                # text, lemma, pos(UPOS), pos_fine(CAMeL), morph
                ("كتاب", "كتاب", "NOUN", "noun", "root=ك ت ب|stem=كتاب|pattern=فاعل"),
                (".", ".", "X", "punc", ""),
                ("٥", "٥", "NUM", "digit", "root=د ج ت|stem=٥"),
                ("أربعة", "أربعة", "X", "ntws_m", "root=ر ب ع|stem=أربعة"),
            ]
            for idx, (text, lemma, pos, fine, morph) in enumerate(rows):
                s.add(
                    Token(
                        version_id=va.id,
                        document_id=da.id,
                        sentence_idx=0,
                        token_idx=idx,
                        text=text,
                        lemma=lemma,
                        pos=pos,
                        pos_fine=fine,
                        morph=morph,
                        is_punct=False,  # the stored-corpus defect
                    )
                )

            ce = Corpus(project_id=p.id, name="EN guard", language="en")
            s.add(ce)
            await s.flush()
            ve = AnnotationVersion(corpus_id=ce.id, version_label="v1", model_name="test")
            s.add(ve)
            await s.flush()
            de = Document(corpus_id=ce.id, filename="en.txt", cleaned_text="seed")
            s.add(de)
            await s.flush()
            # English corpora never carry CAMeL tags; seed an exotic pos_fine
            # to prove the query-time filter is language-gated.
            s.add(
                Token(
                    version_id=ve.id,
                    document_id=de.id,
                    sentence_idx=0,
                    token_idx=0,
                    text="odd",
                    lemma="odd",
                    pos="X",
                    pos_fine="punc",
                    is_punct=False,
                )
            )
            await s.flush()
            yield ca.id, ce.id
    await dispose_db()


@pytest.mark.asyncio
async def test_arabic_pipeline_accepts_camel_punc_pos() -> None:
    """CAMeL returns pos="punc" (CALIMA MA tagset) — the pipeline checked
    only "punct", so is_punct never fired for CAMeL taggings."""
    from nlp.arabic.pipeline import ArabicAnalysis, ArabicPipeline, ArabicToken

    class StubBackend:
        def analyze(self, text: str, *, dediacritize: bool = False) -> ArabicAnalysis:
            return ArabicAnalysis(
                text=text,
                tokens=[
                    ArabicToken(
                        text="؟", lemma="؟", root="", pattern="", pos="punc",
                        stem="؟", buckwalter="?", dediacritized="؟",
                    ),
                    ArabicToken(
                        text="ذهب", lemma="ذَهَبَ", root="ذ ه ب", pattern="فَعَلَ",
                        pos="verb", stem="ذهب", buckwalter="Xhb", dediacritized="ذهب",
                    ),
                ],
                detected_dialect="msa",
                backend="stub",
            )

    p = ArabicPipeline(backend_name="camel")
    p._backend = StubBackend()  # type: ignore[assignment]
    parsed = list(p.parse("؟ ذهب"))
    assert len(parsed) == 1
    tokens = parsed[0].tokens
    assert tokens[0].is_punct is True, 'pos="punc" must set is_punct'
    assert tokens[0].pos == "PUNCT", '"punc" must map to the UD PUNCT tag'
    assert tokens[1].is_punct is False


@pytest.mark.asyncio
async def test_stored_arabic_punct_excluded_from_word_frequency(punct_env: tuple[str, str]) -> None:
    """Stored corpora keep is_punct=False, so the SQL filter never fired;
    Arabic punctuation must be excluded at query time (include_punct=False)."""
    from stats.service import compute_frequency
    from storage.session import session_scope

    ar_cid, _ = punct_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="word", limit=10)
    items = {row["item"] for row in r.rows}
    assert "." not in items, "stored Arabic punctuation must be filtered at query time"
    assert "كتاب" in items
    assert "أربعة" in items  # digit-words are real tokens at word level
    assert r.total_tokens == 3, "total_tokens must exclude the stored punct token too"
    # opt-in: include_punct=True restores it
    async with session_scope() as session:
        r_incl = await compute_frequency(session, ar_cid, unit="word", limit=10, include_punct=True)
    assert "." in {row["item"] for row in r_incl.rows}


@pytest.mark.asyncio
async def test_stored_arabic_punct_excluded_from_pos_frequency(punct_env: tuple[str, str]) -> None:
    from stats.service import compute_frequency
    from storage.session import session_scope

    ar_cid, _ = punct_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="pos", limit=10)
    # the stored punct token maps to UPOS "X"; it must not be counted
    x_rows = [row for row in r.rows if row["item"] == "X"]
    assert not x_rows or x_rows[0]["freq"] == 1, (
        "only the ntws token may carry UPOS X once the stored punct token is filtered"
    )


@pytest.mark.asyncio
async def test_stored_arabic_punct_digit_ntws_excluded_from_roots(punct_env: tuple[str, str]) -> None:
    """Root/pattern lists are word morphology: PUNC, DIGIT and NTWS tokens
    must never contribute components, even when they carry a morph layer."""
    from stats.service import compute_frequency
    from storage.session import session_scope

    ar_cid, _ = punct_env
    async with session_scope() as session:
        r = await compute_frequency(session, ar_cid, unit="root", limit=10)
    items = {row["item"] for row in r.rows}
    assert items == {"ك ت ب"}, f"only the noun root may remain, got {items}"
    assert r.total_tokens == 1


@pytest.mark.asyncio
async def test_query_time_punct_filter_is_language_gated(punct_env: tuple[str, str]) -> None:
    """Do not change non-Arabic results: an English token with an exotic
    pos_fine="punc" keeps its old behaviour."""
    from stats.service import compute_frequency
    from storage.session import session_scope

    _, en_cid = punct_env
    async with session_scope() as session:
        r = await compute_frequency(session, en_cid, unit="word", limit=10)
    assert "odd" in {row["item"] for row in r.rows}
    assert r.total_tokens == 1
