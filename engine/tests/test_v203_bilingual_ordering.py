"""v2.0.3 rebuild regression: bilingual alignment must pair documents by
FILENAME order, not by database id.

Document.id is uuid4().hex[:16] regenerated at every ingest, so ordering the
two sides of a parallel corpus by id paired sentence k of AR doc X with
sentence k of EN doc Y even when the files correspond by name. This test
pins the ids so the id order is deliberately OPPOSITE to the filename order
on each side — deterministic, unlike a live-uuid test.

With the old code:
  side A by id: b_ar ("Bravo"), a_ar ("Alpha")   — a_ar's id sorts last
  side B by id: a_en ("Alpha"), b_en ("Bravo")   — a_en's id sorts first
  lockstep pairing → ("Bravo" ↔ "Alpha"), ("Alpha" ↔ "Bravo")  ✗
With filename ordering both sides read a↔b and every pair matches.

Run: python -m pytest tests/test_v203_bilingual_ordering.py
"""
from __future__ import annotations

import pytest


async def _seed_parallel_corpus() -> tuple[str, str]:
    """Seed two single-version corpora with two documents per side.

    The pinned ids make the id order deliberately OPPOSITE to the filename
    order on each side — but they are still unique per run (uuid body + a
    forced first hex digit), so reruns never collide in the shared test DB:

    Side A: a_ar.txt → id starting 'f' (sorts LAST)
            b_ar.txt → id starting '0' (sorts FIRST)
    Side B: a_en.txt → id starting '0' (sorts FIRST)
            b_en.txt → id starting 'f' (sorts LAST)

    Returns (side_a_corpus_id, side_b_corpus_id).
    """
    import uuid

    from storage.models import AnnotationVersion, Corpus, Document, Project, Token
    from storage.session import init_db, session_scope

    def pinned(prefix: str) -> str:
        # first hex digit forces the sort half, 15 uuid digits keep it unique
        return prefix + uuid.uuid4().hex[:15]

    await init_db()
    async with session_scope() as s:
        p = Project(name="P-bilingual-order", language="en")
        s.add(p)
        await s.flush()
        c1 = Corpus(project_id=p.id, name="Side A", language="en")
        c2 = Corpus(project_id=p.id, name="Side B", language="en")
        s.add_all([c1, c2])
        await s.flush()
        v1 = AnnotationVersion(
            corpus_id=c1.id, version_label="v1",
            model_name="spacy:en_core_web_sm", model_version="0.0.0",
        )
        v2 = AnnotationVersion(
            corpus_id=c2.id, version_label="v1",
            model_name="spacy:en_core_web_sm", model_version="0.0.0",
        )
        s.add_all([v1, v2])
        await s.flush()
        docs = [
            Document(id=pinned("f"), corpus_id=c1.id, filename="a_ar.txt",
                     cleaned_text="Alpha sentence one."),
            Document(id=pinned("0"), corpus_id=c1.id, filename="b_ar.txt",
                     cleaned_text="Bravo sentence two."),
            Document(id=pinned("0"), corpus_id=c2.id, filename="a_en.txt",
                     cleaned_text="Alpha sentence one."),
            Document(id=pinned("f"), corpus_id=c2.id, filename="b_en.txt",
                     cleaned_text="Bravo sentence two."),
        ]
        s.add_all(docs)
        await s.flush()
        for v, d in ((v1, docs[0]), (v1, docs[1]), (v2, docs[2]), (v2, docs[3])):
            for tok_idx, tok in enumerate(d.cleaned_text.split()):
                s.add(Token(
                    version_id=v.id, document_id=d.id,
                    sentence_idx=0, token_idx=tok_idx,
                    text=tok, lemma=tok, pos="NOUN",
                ))
        await s.flush()
        return c1.id, c2.id


@pytest.mark.asyncio
async def test_get_sentences_orders_by_filename_not_id() -> None:
    from nlp.arabic.bilingual import _get_sentences
    from storage.session import dispose_db, session_scope

    c1, _c2 = await _seed_parallel_corpus()
    try:
        async with session_scope() as session:
            sents = await _get_sentences(session, c1)
        # Filename order: a_ar.txt first even though its id sorts last.
        assert sents[0][2] == "Alpha sentence one."
        assert sents[1][2] == "Bravo sentence two."
        assert sents[0][0].startswith("f")  # the id-sorted order would be reversed
        assert sents[1][0].startswith("0")
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_alignment_pairs_documents_by_filename() -> None:
    from nlp.arabic.bilingual import align_parallel_corpora
    from storage.session import dispose_db, session_scope

    c1, c2 = await _seed_parallel_corpus()
    try:
        async with session_scope() as session:
            result = await align_parallel_corpora(session, c1, c2)
        assert result.ar_doc_count == 2
        assert result.en_doc_count == 2
        # Lockstep pairing: position k on both sides must be the SAME text.
        assert result.pairs[0].ar_sentence == "Alpha sentence one."
        assert result.pairs[0].en_sentence == "Alpha sentence one."
        assert result.pairs[1].ar_sentence == "Bravo sentence two."
        assert result.pairs[1].en_sentence == "Bravo sentence two."
    finally:
        await dispose_db()
