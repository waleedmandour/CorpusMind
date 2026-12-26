"""v2.0.10 Part 1 — lemma-level collocation + Arabic lemma-search fixes.

Item 1 (field report): at LEMMA level the collocation scan re-found node
positions by SURFACE text and keyed collocates by SURFACE text, while the
marginals (fx/fy) came from the LEMMA vocabulary — so an inflected node
("say" with surface "said") had 10 lemma concordance hits and 0 collocates,
and inflected collocates vanished ("plays"/"played" have no lemma-vocab row
under their surface keys).

Item 2 (field report): Arabic lemmas are stored WITH diacritics (حُكُومَة),
so an unvocalized query (حكومة) found 0 concordance/collocation/dispersion
hits at lemma level. Fix: an unvocalized lemma query ignores diacritics on
BOTH sides (SQL mirror of the Python _fold); a vocalized query matches
exactly. Applied to collocations, concordance and dispersion (the network
delegates to compute_collocations).

Corpora here are SEEDED DIRECTLY (text + lemma controlled per token), so the
tests are deterministic and need no tagger, no camel pack, no spaCy.
"""
from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

@pytest.fixture
async def lemma_env() -> AsyncIterator[tuple[str, str]]:
    """Fresh app + two seeded corpora (en, ar) with controlled text/lemma.

    EN (3 sentences, no punctuation tokens):
      S0: The child plays in the park.
      S1: The children play in the garden.
      S2: A child played near the river.
    spaCy-style lemmas: children→child, plays/play/played→play.

    AR (3 sentences, camel-style vocalized lemmas, unvocalized surfaces):
      S0: الحكومة الجديدة تسعى إلى إصلاح الاقتصاد
      S1: الحكومة تعمل بجد
      S2: في الحكومة الجديدة
    The lemma حُكُومَة (vocalized) appears 3×; surfaces are unvocalized.
    """
    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app  # imported AFTER env is pinned
    from storage.session import dispose_db

    from storage.models import AnnotationVersion, Corpus, Document, Project, Token

    async with app.router.lifespan_context(app):
        import storage.session as _ss

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            p = Project(name="V210", language="en")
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

            en_sentences = [
                [("The", "the", "DET"), ("child", "child", "NOUN"), ("plays", "play", "VERB"),
                 ("in", "in", "ADP"), ("the", "the", "DET"), ("park", "park", "NOUN")],
                [("The", "the", "DET"), ("children", "child", "NOUN"), ("play", "play", "VERB"),
                 ("in", "in", "ADP"), ("the", "the", "DET"), ("garden", "garden", "NOUN")],
                [("A", "a", "DET"), ("child", "child", "NOUN"), ("played", "play", "VERB"),
                 ("near", "near", "ADP"), ("the", "the", "DET"), ("river", "river", "NOUN")],
            ]
            idx = 0
            for sent_i, sent in enumerate(en_sentences):
                for tok_i, (text, lemma, pos) in enumerate(sent):
                    s.add(Token(version_id=v.id, document_id=d.id, sentence_idx=sent_i,
                                token_idx=tok_i, text=text, lemma=lemma, pos=pos,
                                is_punct=False))
                    idx += 1

            ca = Corpus(project_id=p.id, name="AR", language="ar")
            s.add(ca)
            await s.flush()
            va = AnnotationVersion(corpus_id=ca.id, version_label="v1", model_name="test")
            s.add(va)
            await s.flush()
            da = Document(corpus_id=ca.id, filename="ar.txt", cleaned_text="seed")
            s.add(da)
            await s.flush()

            VOC_GOV = "حُكُومَة"       # vocalized lemma (harakat over ح ك م ة)
            ar_sentences = [
                [("حكومة", VOC_GOV, "NOUN"), ("جديدة", "جَدِيدَة", "ADJ"),
                 ("تسعى", "سَعَى", "VERB"), ("إلى", "إِلَى", "ADP"),
                 ("إصلاح", "إِصْلَاح", "NOUN"), ("الاقتصاد", "اِقْتِصَاد", "NOUN")],
                [("حكومة", VOC_GOV, "NOUN"), ("تعمل", "عَمِلَتْ", "VERB"),
                 ("بجد", "جَدّ", "ADV")],
                [("في", "فِي", "ADP"), ("حكومة", VOC_GOV, "NOUN"),
                 ("جديدة", "جَدِيدَة", "ADJ")],
            ]
            for sent_i, sent in enumerate(ar_sentences):
                for tok_i, (text, lemma, pos) in enumerate(sent):
                    s.add(Token(version_id=va.id, document_id=da.id, sentence_idx=sent_i,
                                token_idx=tok_i, text=text, lemma=lemma, pos=pos,
                                is_punct=False))
            await s.flush()
            yield c.id, ca.id
    await dispose_db()


# ------------------------------------------------------------------ #
# Item 1 — English lemma-level collocations
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_lemma_node_finds_inflected_collocates(lemma_env) -> None:
    """node="play" at lemma level must find its inflected surfaces AND the
    child-family collocates; today the play-family rows vanish (surface keys
    have no lemma-vocab marginal)."""
    from stats.service import compute_collocations
    from storage.session import session_scope

    en_cid, _ = lemma_env
    async with session_scope() as session:
        r = await compute_collocations(session, en_cid, "play", level="lemma",
                                       window=5, min_freq=1)
    surf = {row["collocate"] for row in r.rows}
    assert any(s in {"child", "children"} for s in surf), \
        f"child-family collocate missing at lemma level; got {sorted(surf)}"


@pytest.mark.asyncio
async def test_lemma_collocates_grouped_under_one_lemma(lemma_env) -> None:
    """At lemma level child/children are ONE candidate (keyed by lemma), with
    the more frequent surface as display and O summed over ALL lemma-matched
    node sentences. Today the scan re-matches the node by surface text, so
    the node sentence with "children" is skipped (O undercounted)."""
    from stats.service import compute_collocations
    from storage.session import session_scope

    en_cid, _ = lemma_env
    async with session_scope() as session:
        r = await compute_collocations(session, en_cid, "play", level="lemma",
                                       window=5, min_freq=1)
    rows = [row for row in r.rows if row["collocate"] in {"child", "children"}]
    assert len(rows) == 1, f"child-family must be ONE lemma row; got {rows}"
    row = rows[0]
    # node 'play' (lemma) occurs 3x — plays/play/played, one per sentence —
    # and the child-family co-occurs in ALL 3 sentences → raw O = 3, capped
    # a = min(3, fx=3, fy=3) = 3. Pre-fix this row's O was undercounted
    # (the scan re-matched the node by surface text and skipped S1).
    assert row["O"] == 3, f"O must count all 3 lemma-matched sentences, got {row['O']}"
    assert row["fy"] == 3, f"fy must come from the lemma vocab (child-family x3), got {row['fy']}"


@pytest.mark.asyncio
async def test_lemma_inflected_node_gets_collocates(lemma_env) -> None:
    """node="child" at lemma level: the 'play' family (plays/play/played) is
    ONE lemma row — today inflected collocates vanish because their surface
    keys have no lemma marginal (fy=0 → dropped)."""
    from stats.service import compute_collocations
    from storage.session import session_scope

    en_cid, _ = lemma_env
    async with session_scope() as session:
        r = await compute_collocations(session, en_cid, "child", level="lemma",
                                       window=5, min_freq=1)
    rows = [row for row in r.rows if row["collocate"] in {"plays", "play", "played"}]
    assert len(rows) == 1, (
        f"play-family must be ONE lemma-keyed row (O=3 over the 3 sentences), "
        f"got {rows}")
    if rows:
        assert rows[0]["O"] == 3
        assert rows[0]["fy"] == 3


@pytest.mark.asyncio
async def test_word_level_output_unchanged(lemma_env) -> None:
    """Regression guard: word-level output is byte-identical to the pre-fix
    behaviour (surface keys, surface marginals). Values hand-derived from the
    seeded corpus: N=18 real tokens, fx(child)=2, the×5, each other word ×1.
    Word-level node "child" (surface match: S0+S2) → window ±5 collocates:
    S0 {the×2, plays, in, park}, S2 {a, played, near, the, river} → O(the)=3.
    8 candidates, each surface its own row."""
    from stats.service import compute_collocations
    from storage.session import session_scope

    en_cid, _ = lemma_env
    async with session_scope() as session:
        r = await compute_collocations(session, en_cid, "child", level="word",
                                       window=5, min_freq=1)
    by_surf = {row["collocate"]: row for row in r.rows}
    assert len(r.rows) == 8, f"expected 8 surface rows, got {len(r.rows)}"
    assert by_surf["the"]["O"] == 2 and by_surf["the"]["fy"] == 5
    # O is the v2.0.9-capped count a = min(o, fx, fy) = min(3, 2, 5) = 2.
    assert by_surf["plays"]["O"] == 1 and by_surf["plays"]["fy"] == 1
    assert by_surf["played"]["O"] == 1 and by_surf["played"]["fy"] == 1
    assert by_surf["plays"] is not by_surf["played"]


# ------------------------------------------------------------------ #
# Item 2 — Arabic unvocalized lemma queries
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_arabic_lemma_concordance_unvocalized_query(lemma_env) -> None:
    """q="حكومة" (no harakat) at lemma level must match the vocalized lemma
    حُكُومَة — today: 0 hits (exact lower() match against a vocalized lemma)."""
    from stats.service import search_concordance
    from storage.session import session_scope

    _, ar_cid = lemma_env
    async with session_scope() as session:
        r = await search_concordance(session, ar_cid, "حكومة", level="lemma")
    assert r.total == 3, f"unvocalized lemma query must find all 3, got {r.total}"


@pytest.mark.asyncio
async def test_arabic_lemma_concordance_vocalized_query_exact(lemma_env) -> None:
    """A vocalized query matches exactly (the 3 حُكُومَة tokens; a differently
    vocalized lemma would not match — none seeded here)."""
    from stats.service import search_concordance
    from storage.session import session_scope

    _, ar_cid = lemma_env
    async with session_scope() as session:
        r = await search_concordance(session, ar_cid, "حُكُومَة", level="lemma")
    assert r.total == 3, f"vocalized query must match its exact lemma, got {r.total}"


@pytest.mark.asyncio
async def test_arabic_lemma_collocations_unvocalized_node(lemma_env) -> None:
    """Collocations node="حكومة" (unvocalized) at lemma level must find the
    vocalized lemma's sentences — today: no node sentences → 0 rows."""
    from stats.service import compute_collocations
    from storage.session import session_scope

    _, ar_cid = lemma_env
    async with session_scope() as session:
        r = await compute_collocations(session, ar_cid, "حكومة", level="lemma",
                                       window=5, min_freq=1)
    assert r.rows, "unvocalized Arabic lemma node must find collocates"
    gov_rows = [row for row in r.rows if row["collocate"] in {"جديدة", "جَدِيدَة"}]
    assert len(gov_rows) == 1 and gov_rows[0]["O"] == 2


@pytest.mark.asyncio
async def test_arabic_lemma_dispersion_unvocalized_term(lemma_env) -> None:
    """Dispersion "حكومة" at lemma level must see the 3 tokens — today the
    exact lower() match finds none and every measure is 0."""
    from stats.service import compute_dispersion
    from storage.session import session_scope

    _, ar_cid = lemma_env
    async with session_scope() as session:
        r = await compute_dispersion(session, ar_cid, "حكومة", level="lemma")
    assert sum(r.per_part_freqs) == 3, (
        f"unvocalized lemma dispersion must count 3 tokens, got {r.per_part_freqs}")
    assert r.range == 1
