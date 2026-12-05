"""v2.0.3 rebuild regression: spaCy E088 handling via paragraph-bounded chunks.

spaCy raises E088 ("Text of length N exceeds maximum of 1000000") for any
single nlp() call above max_length — converted RTF text and other large
files died at tag time with a cryptic error. SpaCyPipeline.parse now splits
documents into paragraph-bounded chunks (MAX_CHUNK_CHARS = 900,000) and
processes them with nlp.pipe(); sentence indices stay continuous and the
document remains ONE analysis unit.

Run: python -m pytest tests/test_v203_spacy_chunking.py
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any, ClassVar, cast

import pytest

from nlp.general.pipeline import (
    MAX_CHUNK_CHARS,
    PipelineInfo,
    SpaCyPipeline,
)

# ── 1. _chunks: pure splitting logic ──────────────────────────────────── #


def test_short_text_stays_one_chunk() -> None:
    p = SpaCyPipeline()
    text = "Short corpus text.\n\nSecond paragraph."
    assert p._chunks(text) == [text]


def test_long_text_splits_on_paragraph_boundaries() -> None:
    p = SpaCyPipeline()
    # ~2.5M chars of 1000-char paragraphs → several chunks, each below the
    # E088 limit, reassembling to exactly the original text.
    paras = [f"Paragraph {i} " + "x" * 988 for i in range(2500)]
    text = "\n\n".join(paras)
    chunks = p._chunks(text)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= MAX_CHUNK_CHARS
    assert "\n\n".join(chunks) == text  # no content lost or reordered


def test_single_huge_paragraph_hard_splits_after_sentence_end() -> None:
    p = SpaCyPipeline()
    # One paragraph of ~2.2M chars made of "Sentence N. " units — no \n\n.
    body = "".join(f"Sentence {i}. " for i in range(180_000))
    chunks = p._chunks(body)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= MAX_CHUNK_CHARS
    assert "".join(chunks) == body  # every char accounted for
    # cuts land right after a sentence end where one exists
    for c in chunks[:-1]:
        assert c.endswith(". ") or len(c) == MAX_CHUNK_CHARS


# ── 2. parse: chunked documents yield continuous sentences ────────────── #


class _FakeTok:
    """Duck-typed spaCy token (only the attributes parse() reads)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lemma_ = text
        self.pos_ = "NOUN"
        self.tag_ = "NN"
        self.morph = ""
        self.dep_ = "dep"
        self.is_punct = False
        self.is_stop = False
        self.head = self  # self-referential head → head_idx = 0
        self.i = 0


class _FakeSent:
    def __init__(self, toks: list[_FakeTok]) -> None:
        self._toks = toks
        self.start = 0

    def __iter__(self) -> Iterator[_FakeTok]:
        return iter(self._toks)


class _FakeDoc:
    def __init__(self, sents: list[_FakeSent]) -> None:
        self.sents = sents


class _FakeNlp:
    """Duck-typed spaCy Language recording what parse() fed it."""

    pipe_names: ClassVar[list[str]] = ["tok2vec", "parser"]
    max_length = 1_000_000

    def __init__(self) -> None:
        self.seen_texts: list[str] = []

    def pipe(self, texts: list[str], disable: list[str] | None = None) -> Iterator[_FakeDoc]:
        for t in texts:
            if len(t) > self.max_length:
                raise ValueError(
                    f"[E088] Text of length {len(t)} exceeds maximum of {self.max_length}."
                )
        self.seen_texts.extend(texts)
        for t in texts:
            yield _FakeDoc([_FakeSent([_FakeTok(w) for w in t.split()[:5]])])


def _pipeline_with_fake_nlp() -> tuple[SpaCyPipeline, _FakeNlp]:
    p = SpaCyPipeline()
    fake = _FakeNlp()
    # SpaCyPipeline._nlp is typed as spacy Language; the fake duck-types it.
    p._nlp = cast(Any, fake)  # bypass _load() entirely
    p._info = PipelineInfo(
        backend="spacy", model_name="fake", model_version="0",
        spacy_version="test", language="en", degraded=False,
    )
    return p, fake


def test_chunked_document_yields_one_sentence_per_chunk() -> None:
    p, fake = _pipeline_with_fake_nlp()
    paras = [f"Paragraph {i} " + "y" * 990 for i in range(2200)]
    text = "\n\n".join(paras)
    sents = list(p.parse(text))
    # fake nlp emits one sentence per chunk — parse must surface them ALL
    assert len(sents) == len(fake.seen_texts)
    assert len(fake.seen_texts) > 1
    for seen in fake.seen_texts:
        assert len(seen) <= MAX_CHUNK_CHARS


def test_oversize_single_chunk_raises_actionable_error() -> None:
    p, _fake = _pipeline_with_fake_nlp()

    class _TinyNlp(_FakeNlp):
        max_length = 100  # lower than one chunk → E088 territory

    p._nlp = cast(Any, _TinyNlp())
    text = "Sentence one. " * 500  # ~7k chars, one chunk, over max_length
    with pytest.raises(ValueError, match="max_length"):
        list(p.parse(text))
