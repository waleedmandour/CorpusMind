"""v2.0.11 hotfix — failing tests FIRST (verification of the six reported
inconsistencies). Every test here pins REAL observed behaviour:

1. compute_collocations passed _colloc_cache_key 14 positional args against
   a 14-parameter signature: the diacritics bool landed on pos_include,
   pos_include→pos_exclude, pos_exclude→stopword_set, stopword_set→
   node_vocalized. Consequences: a vocalised Arabic lemma query crashes
   (TypeError: iterating a bool) and the cache key never distinguishes
   vocalised/unvocalised nodes.
2. Contract has_data checks read keys the tools never emit
   (frequency→"rows" vs real "top_items"; pos→"rows" vs real
   "distribution_top"; overview→_ROW_KEYS vs nested text_side/vision_side),
   and get_frequency's allowed unit set blocks root/pattern although
   compute_frequency supports both.
3. The pass-2 failure fallback collects role="tool" messages only — but the
   no-tool-support path relays results as USER messages ("Corpus tool
   results (computed for you by the engine ...") — data lost on failure.
4. "bigrams"/"trigrams" never match the singular intent words
   (word-boundary regex); Arabic sentiment ("حلل مشاعر …") never matches
   the article-prefixed "المشاعر"; "أين تظهر كلمة X" is not an intent word;
   the planner literally searched query='أعطني'.
5. _resolve_collocation_node ranks the UI node ABOVE the typed word.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ai.assistant import _plan_auto_tools, _resolve_collocation_node, _salient_terms
from ai.tool_contracts import TOOL_CONTRACTS, _word_matches
from ai.tools import TOOL_IMPLS


# ---------------------------------------------------------------- #
# Shared seeded corpus (richer than the legacy fixture: repeated
# sentences so collocation windows have co-occurrences).
# ---------------------------------------------------------------- #

@pytest.fixture
async def hotfix_corpus_env() -> str:
    import os

    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-v213"
    from app.settings import get_settings

    get_settings.cache_clear()
    from storage.session import dispose_db

    await dispose_db()
    from app.main import app

    from storage.models import AnnotationVersion, Corpus, Document, Project, Token

    async with app.router.lifespan_context(app):
        import storage.session as _ss

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            project = Project(name="hotfix", language="ar")
            s.add(project)
            await s.flush()
            corpus = Corpus(project_id=project.id, name="hotfix-corpus", language="ar")
            s.add(corpus)
            await s.flush()
            doc = Document(corpus_id=corpus.id, filename="hotfix.txt", cleaned_text="seed")
            s.add(doc)
            await s.flush()
            version = AnnotationVersion(
                corpus_id=corpus.id, version_label="v1", model_name="test",
                token_count=32, type_count=18, sentence_count=8)
            s.add(version)
            await s.flush()
            # Two sentences, repeated 4x so collocation windows co-occur.
            # Sentence A: vocalised lemma حُكُومَة + noun/adj neighbors
            # Sentence B: verb + object (a VERB collocate the pos filter
            # must be able to exclude).
            sent_a = [
                ("الحُكُومَة", "حُكُومَة", "NOUN"),
                ("الجَديدَة", "جَديد", "ADJ"),
                ("في", "في", "ADP"),
                ("العِراق", "عِراق", "PROPN"),
            ]
            sent_b = [
                ("قالَت", "قال", "VERB"),
                ("إنَّ", "إنّ", "SCONJ"),
                # UNVOCALIZED lemma here: the vocalised exact query must hit
                # sentence A only, the ar_strip query both sentences.
                ("الحُكُومَة", "حكومة", "NOUN"),
                ("تَعملُ", "عَمِل", "VERB"),
            ]
            idx = 0
            for rep in range(4):
                for sent_i, sent in enumerate((sent_a, sent_b)):
                    for text, lemma, pos in sent:
                        s.add(Token(
                            version_id=version.id, document_id=doc.id,
                            token_idx=idx, sentence_idx=rep * 2 + sent_i,
                            text=text, lemma=lemma, pos=pos, is_punct=False,
                        ))
                        idx += 1
            await s.commit()
            yield corpus.id
    from storage.session import dispose_db

    await dispose_db()


# ---------------------------------------------------------------- #
# Claim 1 — cache key shift + missing node_vocalized
# ---------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_vocalised_lemma_with_pos_and_stopwords(hotfix_corpus_env: str) -> None:
    """A vocalised Arabic lemma query WITH a pos filter AND a stopword list
    must return rows (it crashed: pos_include=True → iterating a bool)."""
    from ai.tools import execute_tool

    result = await execute_tool("compute_collocations", {
        "corpus_id": hotfix_corpus_env, "node": "حُكُومَة", "level": "lemma",
        "window": 2, "min_freq": 1, "pos_exclude": ["VERB"],
        "stopword_list_id": "builtin:ar",
    })
    assert "error" not in result, result
    assert result.get("top_collocates"), result


@pytest.mark.asyncio
async def test_cache_key_distinguishes_vocalised_and_unvocalised(
    hotfix_corpus_env: str,
) -> None:
    """حُكُومَة (vocalised, exact lemma) and حكومة (unvocalised, diacritic-
    stripped) are DIFFERENT queries — the second must not be served from the
    first's cache entry (stopword_set used to land on node_vocalized, so the
    keys collided)."""
    from ai.tools import execute_tool

    args = {"corpus_id": hotfix_corpus_env, "level": "lemma", "window": 2,
            "min_freq": 1, "stopword_list_id": "builtin:ar"}
    voc = await execute_tool(
        "compute_collocations", {**args, "node": "حُكُومَة"})
    unv = await execute_tool(
        "compute_collocations", {**args, "node": "حكومة"})
    assert "error" not in voc and "error" not in unv, (voc, unv)
    voc_fx = {r["collocate"]: r["fx"] for r in voc.get("top_collocates", [])}
    unv_fx = {r["collocate"]: r["fx"] for r in unv.get("top_collocates", [])}
    # حُكُومَة matches the stored vocalised lemma exactly (sentence A only:
    # 4 co-occurrences with الجَديدَة); حكومة matches ALL حُكُومَة lemmas
    # diacritic-stripped (sentences A AND B: 8). fx must differ.
    assert voc_fx != unv_fx, (voc_fx, unv_fx)


@pytest.mark.asyncio
async def test_pos_filter_reaches_the_scan(hotfix_corpus_env: str) -> None:
    """pos_exclude=["VERB"] must actually exclude the VERB collocate قالَت
    (the shift made pos_exclude land on stopword_set's slot)."""
    from ai.tools import execute_tool

    result = await execute_tool("compute_collocations", {
        "corpus_id": hotfix_corpus_env, "node": "قالَت", "level": "word",
        "window": 2, "min_freq": 1, "pos_exclude": ["VERB"],
    })
    assert "error" not in result, result
    collocates = {r["collocate"] for r in result.get("top_collocates", [])}
    assert "تَعملُ" not in collocates, collocates
    assert "إنَّ" in collocates, collocates


# ---------------------------------------------------------------- #
# Claim 2 — contracts vs REAL tool output
# ---------------------------------------------------------------- #

def test_frequency_contract_allows_root_and_pattern() -> None:
    allowed = TOOL_CONTRACTS["get_frequency"].allowed["unit"]
    assert {"root", "pattern"} <= set(allowed), allowed


# Real payload keys, captured from the actual TOOL_IMPLS returns.
_PAYLOAD_KEYS = {
    "get_corpus_overview": None,          # nested: text_side/vision_side
    "get_frequency": "top_items",
    "search_concordance": "lines",
    "compute_collocations": "top_collocates",
    "get_dispersion": "per_part_freqs",
    "get_ngrams": "top_ngrams",
    "get_pos_analysis": "distribution_top",
    "grammar_query": "patterns",
    "dependency_query": "top_pairs",
}

# Required args beyond corpus_id, per tool (the contract asks for them).
_TOOL_ARGS = {
    "search_concordance": {"query": "الحُكُومَة"},
    "compute_collocations": {"node": "الحُكُومَة", "min_freq": 1},
    "get_dispersion": {"term": "الحُكُومَة"},
    "get_ngrams": {"n": 2, "min_freq": 1},
    "grammar_query": {"patterns": ["passive_voice"]},
    "dependency_query": {"relation": "nsubj"},
}

# Tools whose real result is legitimately empty on this seed (no passive
# constructions / no dependency-parse heads in the fixture).
_EXPECTED_EMPTY = {"grammar_query", "dependency_query"}


@pytest.mark.parametrize("tool", sorted(_PAYLOAD_KEYS))
@pytest.mark.asyncio
async def test_contract_has_data_against_real_output(
    tool: str, hotfix_corpus_env: str,
) -> None:
    """For a real, error-free result the contract's has_data must agree with
    the tool's actual payload key — currently three contracts read keys the
    tools never emit, so has_data is ALWAYS False."""
    from ai.tools import execute_tool

    contract = TOOL_CONTRACTS[tool]
    result = await execute_tool(
        tool, {"corpus_id": hotfix_corpus_env, **_TOOL_ARGS.get(tool, {})})
    assert "error" not in result, (tool, result)
    if tool == "get_corpus_overview":
        expected = (result["text_side"]["token_count"] > 0
                    or result["vision_side"]["image_count"] > 0)
    else:
        expected = bool(result.get(_PAYLOAD_KEYS[tool]))
    assert expected is (tool not in _EXPECTED_EMPTY), (tool, result)
    assert contract.has_data(result) is expected, (tool, result)


@pytest.mark.asyncio
async def test_frequency_root_and_pattern_units_real_output(
    hotfix_corpus_env: str,
) -> None:
    """root and pattern units must produce real rows through the tool path
    (the schema/contract must accept them)."""
    from ai.tools import execute_tool

    for unit in ("root", "pattern"):
        result = await execute_tool(
            "get_frequency", {"corpus_id": hotfix_corpus_env, "unit": unit})
        assert "error" not in result, (unit, result)
        assert isinstance(result.get("top_items"), list)


# ---------------------------------------------------------------- #
# Claim 3 — the fallback must also collect user-relayed results
# ---------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_fallback_collects_user_relayed_tool_results(
    hotfix_corpus_env: str,
) -> None:
    """A provider WITHOUT tool support relays results as user messages
    ("Corpus tool results (computed for you by the engine …"); when the
    synthesis call fails, the fallback must return them, not raise."""
    import os

    from ai.providers import ChatResponse as ProviderChatResponse
    from app.main import app
    from app.settings import get_settings

    get_settings.cache_clear()

    class _NoToolsPass2Fails:
        name = "ollama"

        async def health(self) -> bool:
            return True

        async def supports_tools(self, model: str | None = None) -> bool:
            return False

        async def chat(self, messages: list[Any], **kwargs: Any) -> ProviderChatResponse:
            if not getattr(self, "_called", False):
                self._called = True
                return ProviderChatResponse(
                    content="ok", model="m", provider=self.name, raw={})
            raise RuntimeError("simulated synthesis failure")

    async def _fake_execute_tool(name: str, args: dict[str, object]) -> dict[str, object]:
        return {"unit": "word", "total_tokens": 32,
                "top_items": [{"item": "الحُكُومَة", "freq": 8, "per_million": 250000}]}

    async with app.router.lifespan_context(app):
        import storage.session as _ss
        from storage.models import Conversation

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            convo = Conversation(provider="ollama", model="m")
            s.add(convo)
            await s.commit()
            convo_id = convo.id

        import ai.assistant as assistant_mod
        asst = assistant_mod.Assistant(
            _NoToolsPass2Fails(), model="m", corpus_id=hotfix_corpus_env)
        orig = assistant_mod.execute_tool
        assistant_mod.execute_tool = _fake_execute_tool
        try:
            turn = await asst.answer(convo_id, "what are the most frequent words?")
        finally:
            assistant_mod.execute_tool = orig

        assert "nothing below is model-written" in turn.content
        # the relayed user message carries no tool name — the section is
        # labelled honestly as relayed tool results
        assert "tool results" in turn.content
        assert "الحُكُومَة" in turn.content


# ---------------------------------------------------------------- #
# Claim 4 — routing
# ---------------------------------------------------------------- #

@pytest.mark.parametrize("word,text", [
    ("bigrams", "bigrams of 'climate'"),
    ("trigrams", "the trigrams here"),
    ("ngrams", "list the ngrams"),
])
def test_ngram_intent_words_match_plurals(word: str, text: str) -> None:
    assert _word_matches(word, text.lower()), (word, text)


def test_plan_routes_bigrams_to_get_ngrams() -> None:
    plan = _plan_auto_tools("bigrams of 'climate'")
    assert plan and plan[0][0] == "get_ngrams", plan
    # n is optional: the tool's default is 2; the planner need not set it.
    assert plan[0][1].get("n", 2) == 2, plan


def test_plan_routes_arabic_sentiment() -> None:
    plan = _plan_auto_tools("حلل مشاعر هذا النص")
    assert plan and plan[0][0] == "sentiment", plan


def test_plan_routes_arabic_concordance_where_appears() -> None:
    plan = _plan_auto_tools("أين تظهر كلمة العدالة؟")
    assert plan and plan[0][0] == "search_concordance", plan
    assert plan[0][1].get("query") == "العدالة", plan


def test_planner_never_searches_aftani() -> None:
    plan = _plan_auto_tools("أعطني سياق كلمة الحكومة")
    assert plan and plan[0][0] == "search_concordance", plan
    query = plan[0][1].get("query", "")
    assert query == "الحكومة", plan
    assert "أعطني" not in query and "كلمة" not in query, plan


def test_arabic_request_words_are_never_terms() -> None:
    for w in ("أعطني", "أرني", "ابحث", "استخرج", "حلل", "أين", "كلمة"):
        assert w not in _salient_terms(f"أعطني سياق كلمة العدالة وأرني {w}"), w


# ---------------------------------------------------------------- #
# Claim 5 — a typed word beats the on-screen word
# ---------------------------------------------------------------- #

def test_typed_word_beats_the_on_screen_word() -> None:
    """The message's typed/quoted term must outrank the analysis panel's
    current node (was: UI node rank 1)."""
    assert _resolve_collocation_node(
        "collocations of government", ui_node="policy") == "government"
    assert _resolve_collocation_node(
        "متلازمات كلمة \"التنمية\"", ui_node="الحكومة") == "التنمية"


def test_on_screen_word_fills_when_nothing_typed() -> None:
    """With no term in the message, the panel's node still applies."""
    assert _resolve_collocation_node("collocates please", ui_node="policy") == "policy"
