"""v2.0.3 rebuild regression: spaCy E088 handling via paragraph-bounded chunks.

spaCy raises E088 ("Text of length N exceeds maximum of 1000000") for any
single nlp() call above max_length — converted RTF text and other large
files died at tag time with a cryptic error. SpaCyPipeline.parse now splits
documents into paragraph-bounded chunks (MAX_CHUNK_CHARS = 300,000) and
processes them with nlp.pipe(..., batch_size=1); sentence indices stay
continuous and the document remains ONE analysis unit.

batch_size=1 is a hardening fix: spaCy's default pipe() batching sums peak
memory across queued chunks, so large documents OOM-killed the engine
sidecar. With batch_size=1, peak RSS stays at the single-chunk level no
matter how many chunks a document needs.

Run: python -m pytest tests/test_v203_spacy_chunking.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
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
        self.pipe_calls: list[dict[str, Any]] = []

    def pipe(
        self, texts: list[str], disable: list[str] | None = None, **kwargs: Any
    ) -> Iterator[_FakeDoc]:
        for t in texts:
            if len(t) > self.max_length:
                raise ValueError(
                    f"[E088] Text of length {len(t)} exceeds maximum of {self.max_length}."
                )
        self.pipe_calls.append({"n_texts": len(texts), "disable": disable, **kwargs})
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


# ── 3. post-2.0.3-tag hardening: batch_size=1 + memory-bound chunks ───── #


def test_pipe_is_called_with_batch_size_one() -> None:
    """parse() must pin nlp.pipe batching to one chunk at a time.

    Default batching lets spaCy process several chunks concurrently, which
    sums their peak RSS — the OOM behind the 1.3M-char field report.
    """
    p, fake = _pipeline_with_fake_nlp()
    paras = [f"Paragraph {i} " + "y" * 990 for i in range(2200)]
    text = "\n\n".join(paras)  # > MAX_CHUNK_CHARS → multi-chunk
    list(p.parse(text))
    assert len(fake.pipe_calls) == 1  # exactly one pipe() call for the doc
    call = fake.pipe_calls[0]
    assert call["batch_size"] == 1
    assert call["n_texts"] > 1  # sanity: the document really was chunked


def test_text_at_limit_is_not_chunked() -> None:
    """A document of exactly MAX_CHUNK_CHARS chars is a single spaCy unit."""
    p = SpaCyPipeline()
    text = "w" * MAX_CHUNK_CHARS
    assert p._chunks(text) == [text]


def test_text_just_over_limit_is_chunked_within_limit() -> None:
    """One char past the limit must split — and stay within the bound."""
    p = SpaCyPipeline()
    text = "w" * (MAX_CHUNK_CHARS + 1)  # no "\\n", no ". " → hard split path
    chunks = p._chunks(text)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= MAX_CHUNK_CHARS
    assert "".join(chunks) == text


def test_sentence_stream_continuous_across_chunk_seams() -> None:
    """Sentences must surface in chunk order with no drops or duplicates.

    The storage layer numbers sentences by enumerate(parse()) output
    (ingestion/service.py), so any seam discontinuity here would create
    duplicated or gapped sentence_idx values in the DB.
    """

    class _MultiSentNlp(_FakeNlp):
        """Emits 3 sentences per chunk, each tagged with its origin."""

        def pipe(
            self, texts: list[str], disable: list[str] | None = None, **kwargs: Any
        ) -> Iterator[_FakeDoc]:
            self.pipe_calls.append({"n_texts": len(texts), "disable": disable, **kwargs})
            self.seen_texts.extend(texts)
            for ci, _t in enumerate(texts):
                sents = []
                for si in range(3):
                    toks = [_FakeTok(f"c{ci}s{si}w{w}") for w in range(2)]
                    sents.append(_FakeSent(toks))
                yield _FakeDoc(sents)

    p = SpaCyPipeline()
    fake = _MultiSentNlp()
    p._nlp = cast(Any, fake)
    p._info = PipelineInfo(
        backend="spacy", model_name="fake", model_version="0",
        spacy_version="test", language="en", degraded=False,
    )
    paras = [f"Paragraph {i} " + "z" * 990 for i in range(1600)]
    text = "\n\n".join(paras)  # ~1.6M chars → several chunks
    sents = list(p.parse(text))
    assert len(fake.seen_texts) > 2
    assert len(sents) == len(fake.seen_texts) * 3  # every sentence surfaced
    # The sentence stream must follow chunk order strictly: for sentence k
    # within a chunk, token names ascend with no resets except per sentence.
    order: list[tuple[int, int]] = []
    for sent in sents:
        names = [t.text for t in sent.tokens]
        ci = int(names[0].split("s")[0][1:])
        si = int(names[0].split("s")[1].split("w")[0])
        order.append((ci, si))
    expected = [(ci, si) for ci in range(len(fake.seen_texts)) for si in range(3)]
    assert order == expected  # no dropped / duplicated / reordered sentences


# ── 4. memory-scaling regression (slow; opt-in via env) ─────────────────── #


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("CORPUSMIND_RUN_MEMORY_CHECK") != "1",
    reason="memory-scaling regression is slow (~2 min); set CORPUSMIND_RUN_MEMORY_CHECK=1 "
           "or run scripts/memory_scaling_check.py --compare directly",
)
def test_memory_scaling_scale_invariance(tmp_path: Path) -> None:
    """Peak RSS of a ~1.5M-char ingest must stay under 1.6x a ~300k ingest.

    Delegates to scripts/memory_scaling_check.py (each measurement in its
    own subprocess pair so RUSAGE_CHILDREN is unambiguous).
    """
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "scripts" / "memory_scaling_check.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--compare", "--json-dir", str(tmp_path)],
        capture_output=True, text=True, timeout=1800, cwd=repo_root,
    )
    assert proc.returncode == 0, (
        f"memory-scaling check failed\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
