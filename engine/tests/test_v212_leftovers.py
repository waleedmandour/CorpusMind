"""v2.0.10 (Part 4) — the three backlog leftovers:

(a) Model failure AFTER tools ran -> the tool results come back as markdown
    tables (with an honest header), never as a bare error that throws the
    computed data away.
(b) Legacy Arabic corpora (ingested before the punctuation fix) hold «», …
    etc. as is_punct=False tokens — they must never return as collocates or
    frequency rows.
(c) "What is keyness?" is a concept question: the model explains it; no tool
    runs.
"""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from ai.assistant import (
    Assistant,
    _result_body_to_markdown,
    _tool_results_tables_fallback,
)
from ai.providers import ChatResponse as ProviderChatResponse
from ai.tool_contracts import is_concept_question

# ---------------------------------------------------------------- #
# (a) failure-fallback tables
# ---------------------------------------------------------------- #

def test_rows_result_renders_as_markdown_table() -> None:
    body = json.dumps({
        "node": "government", "window": 5,
        "top_collocates": [{"collocate": "policy", "O": 4, "fx": 12, "fy": 9}],
    })
    md = _result_body_to_markdown(body)
    assert md.startswith("node: government")  # scalar line first
    assert "| collocate | O | fx | fy |" in md
    assert "| policy | 4 | 12 | 9 |" in md


def test_non_row_result_renders_as_fenced_json() -> None:
    md = _result_body_to_markdown(json.dumps({"error": "x", "detail": [1, 2]}))
    assert md.startswith("```json")
    assert '"error"' in md


def test_fallback_contains_honest_header_and_sections() -> None:
    out = _tool_results_tables_fallback([
        ("get_frequency", json.dumps(
            {"rows": [{"item": "the", "freq": 12, "per_million": 5000}]})),
        ("get_dispersion", json.dumps(
            {"term": "the", "rows": [{"doc": "d1", "count": 12}]})),
    ])
    assert "nothing below is model-written" in out
    assert "**get_frequency**" in out and "**get_dispersion**" in out
    assert "| the | 12 | 5000 |" in out


def test_fallback_escapes_pipes_and_bounds_cells() -> None:
    body = json.dumps({"rows": [{"item": "a|b", "freq": 1}]})
    md = _result_body_to_markdown(body)
    assert "a\\|b" in md, "pipe characters must not break the table"


@pytest.mark.asyncio
async def test_model_failure_after_tool_success_returns_tables() -> None:
    """Pass 2 (the final synthesis call) fails -> the turn still returns the
    tool result as a table, grounded, instead of raising."""
    import os

    os.environ.setdefault("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    os.environ.setdefault("CORPUSMIND_DATA_DIR", "/tmp/cm-test-v212a")
    from app.settings import get_settings

    get_settings.cache_clear()
    from app.main import app

    class _Pass2FailsProvider:
        name = "ollama"

        def __init__(self) -> None:
            self._n = 0

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return True

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            self._n += 1
            if self._n == 1:
                return ProviderChatResponse(
                    content="", model="fake-chat-model", provider=self.name,
                    raw={"choices": [{"message": {"tool_calls": [{
                        "function": {
                            "name": "get_frequency",
                            "arguments": json.dumps({"corpus_id": "cid-real"}),
                        },
                    }]}}]},
                )
            raise RuntimeError("simulated model failure")

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        assert name == "get_frequency"
        return {"unit": "word", "total_tokens": 100,
                "rows": [{"item": "policy", "freq": 4, "per_million": 40000}]}

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="fake-chat-model")
            s.add(convo)
            await s.commit()
            convo_id = convo.id

        import ai.assistant as assistant_mod
        asst = Assistant(cast(Any, _Pass2FailsProvider()),
                         model="fake-chat-model", corpus_id="cid-real")
        orig = assistant_mod.execute_tool
        assistant_mod.execute_tool = _fake_execute_tool
        try:
            turn = await asst.answer(convo_id, "what are the most frequent words?")
        finally:
            assistant_mod.execute_tool = orig

        assert "nothing below is model-written" in turn.content
        assert "**get_frequency**" in turn.content
        assert "| policy | 4 | 40000 |" in turn.content
        assert turn.grounded is True, "the tools DID produce data"


# ---------------------------------------------------------------- #
# (b) legacy-corpora punctuation tokens
# ---------------------------------------------------------------- #

@pytest.fixture
async def legacy_corpus_env() -> str:
    """A seeded corpus whose tokens include «», … as is_punct=False rows —
    exactly what pre-fix ingestion wrote."""
    import os

    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    from storage.session import dispose_db

    await dispose_db()
    from app.main import app
    from storage.models import (
        AnnotationVersion,
        Corpus,
        Document,
        Project,
        Token,
    )

    async with app.router.lifespan_context(app):
        import storage.session as _ss

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            project = Project(name="legacy-ar", language="ar")
            s.add(project)
            await s.flush()
            corpus = Corpus(project_id=project.id, name="legacy", language="ar")
            s.add(corpus)
            await s.flush()
            doc = Document(corpus_id=corpus.id, filename="legacy.txt",
                           cleaned_text="seed")
            s.add(doc)
            await s.flush()
            version = AnnotationVersion(
                corpus_id=corpus.id, version_label="legacy", model_name="legacy-ingest")
            s.add(version)
            await s.flush()
            # one real sentence + the legacy junk tokens, all is_punct=False
            rows = [
                ("الحكومة", "حكومة", "NOUN"), ("الجديدة", "جديد", "ADJ"),
                ("«", "«", "PUNCT"), ("»", "»", "PUNCT"), ("…", "…", "PUNCT"),
                ("قالت", "قال", "VERB"),
            ]
            for i, (text, lemma, pos) in enumerate(rows):
                s.add(Token(
                    version_id=version.id, document_id=doc.id,
                    token_idx=i, sentence_idx=0 if i < 3 else 1,
                    text=text, lemma=lemma, pos=pos, is_punct=False,
                ))
            await s.commit()
            yield corpus.id
    from storage.session import dispose_db

    await dispose_db()


@pytest.mark.asyncio
async def test_legacy_quote_tokens_are_not_frequency_rows(legacy_corpus_env: str) -> None:
    from ai.tools import execute_tool

    result = await execute_tool(
        "get_frequency", {"corpus_id": legacy_corpus_env, "unit": "word"})
    items = {r["item"] for r in result["top_items"]}
    assert "«" not in items and "»" not in items and "…" not in items, result["top_items"]
    assert "الحكومة" in items


@pytest.mark.asyncio
async def test_legacy_quote_tokens_are_not_collocates(legacy_corpus_env: str) -> None:
    from ai.tools import execute_tool

    result = await execute_tool(
        "compute_collocations",
        {"corpus_id": legacy_corpus_env, "node": "الحكومة", "level": "word"})
    collocates = {r["collocate"] for r in result.get("top_collocates", [])}
    assert "«" not in collocates and "»" not in collocates and "…" not in collocates, \
        result.get("top_collocates")


# ---------------------------------------------------------------- #
# (c) concept questions
# ---------------------------------------------------------------- #

@pytest.mark.parametrize("message, expected", [
    ("What is keyness?", True),
    ("what is dispersion?", True),
    ("ما معنى اللفظانية؟", True),
    ("What is a corpus?", True),
    # compute requests must keep their tools
    ("what are the most frequent words?", False),
    ("What is the dispersion of 'government'?", False),
    ("what is keyness versus the reference corpus", False),
    ("show me the dispersion of government", False),
    ("ما هو التفريق؟", False),
])
def test_concept_question_classifier(message: str, expected: bool) -> None:
    assert is_concept_question(message) is expected, message


def test_plan_auto_tools_explains_concepts_without_running() -> None:
    from ai.assistant import _plan_auto_tools

    assert _plan_auto_tools("What is keyness?") == [], \
        "a definition question must not auto-run the keyness tool"
    assert any(name == "get_dispersion"
               for name, _ in _plan_auto_tools("what is the dispersion of 'government'?")), \
        "a data question about dispersion still runs the tool"
