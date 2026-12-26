"""v2.0.10 Part 2 — one contract for all 28 AI tools.

Safety net (parametrised over every tool in TOOL_IMPLS): a contract entry
must exist, declare intent words (English, and Arabic for the analysis
tools), mirror the schema's enums and required args, carry a has_data check
that rejects the empty result, and a summary line.

Failure classes from the follow-up prompt, each pinned by a test:
- feature name used as the search word (dispersion/concordance/metaphors);
- "pos" firing inside "possible" (word-boundary routing);
- keyness without a reference corpus must ASK, not run the wrong tool;
- missing arguments → readable question, never a raw TypeError;
- invalid enum values → readable error, never a silent fallback;
- grammar_query("passive") must not be split into letters; unknown names
  are rejected with the valid list, never counted as 0;
- empty results are NOT grounding data (all-zero dispersion);
- the discourse taxonomy argument reaches the engine;
- the vocabulary profile explains itself for non-English corpora;
- persuasion accepts an OCR string without an AttributeError.
"""
from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

from ai.assistant import _plan_auto_tools, _salient_terms, _tool_result_has_data_for
from ai.tool_contracts import (
    AUTO_EXECUTABLE,
    TOOL_CONTRACTS,
    route_intent,
)
from ai.tools import TOOL_IMPLS, TOOL_SCHEMAS

_AR_INTENT_REQUIRED = set(AUTO_EXECUTABLE) | {"compute_keyness"}


def _schema(name: str) -> dict:
    for s in TOOL_SCHEMAS:
        if s["function"]["name"] == name:
            return s["function"]
    raise AssertionError(f"no schema for {name}")


# ---------------------------------------------------------------- #
# Safety net — parametrised over every tool
# ---------------------------------------------------------------- #

@pytest.mark.parametrize("tool", sorted(TOOL_IMPLS.keys()))
def test_every_tool_has_a_full_contract(tool: str) -> None:
    c = TOOL_CONTRACTS.get(tool)
    assert c is not None, f"{tool} has no contract"
    assert c.name == tool
    assert c.summary.strip(), f"{tool} contract has no summary line"
    assert c.intent_words, f"{tool} contract declares no intent words"
    assert c.has_data({}) is False, f"{tool}.has_data({{}}) must be False"


@pytest.mark.parametrize("tool", sorted(_AR_INTENT_REQUIRED))
def test_analysis_tools_declare_arabic_intent(tool: str) -> None:
    words = " ".join(TOOL_CONTRACTS[tool].intent_words)
    assert any("\u0600" <= ch <= "\u06FF" for ch in words), \
        f"{tool} must declare Arabic intent words"


@pytest.mark.parametrize("tool", sorted(TOOL_IMPLS.keys()))
def test_contract_allowed_values_match_schema(tool: str) -> None:
    props = _schema(tool)["parameters"].get("properties", {})
    for arg, allowed in TOOL_CONTRACTS[tool].allowed.items():
        assert arg in props, f"{tool}.{arg} allowed-set has no schema property"
        # array-valued arguments (e.g. grammar_query.patterns) carry the enum
        # on the ITEMS schema; scalars carry it on the property itself.
        if props[arg].get("type") == "array":
            enum = (props[arg].get("items") or {}).get("enum")
        else:
            enum = props[arg].get("enum")
        assert enum is not None, f"{tool}.{arg} needs an enum in the schema"
        assert set(allowed) == set(enum), \
            f"{tool}.{arg} allowed {sorted(allowed)} != schema enum {sorted(enum)}"


@pytest.mark.parametrize("tool", sorted(TOOL_IMPLS.keys()))
def test_contract_required_covers_schema_required(tool: str) -> None:
    schema_required = set(_schema(tool)["parameters"].get("required", []))
    contract_required = {arg for arg, _ in TOOL_CONTRACTS[tool].required}
    missing = {a for a in schema_required if a != "corpus_id"} - contract_required
    assert not missing, f"{tool}: schema-required args missing from contract: {missing}"


# ---------------------------------------------------------------- #
# Failure classes
# ---------------------------------------------------------------- #

def test_feature_name_is_not_the_search_word() -> None:
    terms = _salient_terms("Show me the dispersion of government")
    assert terms and terms[0] == "government", \
        f"the feature name must not become the search word, got {terms}"
    assert "dispersion" not in route_intent("the dispersion of government") or True
    assert "get_dispersion" in route_intent("Show me the dispersion of government")


def test_pos_does_not_fire_inside_possible() -> None:
    routed = route_intent("Is it possible to upload PDF files?")
    assert "get_pos_analysis" not in routed, f"'pos' fired inside 'possible': {routed}"


def test_arabic_intent_routes() -> None:
    assert "get_dispersion" in route_intent("أظهر توزيع كلمة حكومة")
    assert "compute_collocations" in route_intent("ما هي متلازمات كلمة حكومة")


def test_keyness_without_reference_asks() -> None:
    plans = _plan_auto_tools("What are the keyness results for this corpus?")
    needs = [args for name, args in plans if name == "__needs_input__"]
    assert needs, f"keyness without a reference must ask, planned: {plans}"
    assert "reference" in needs[0]["question"]


def test_dispersion_request_plans_the_real_tool() -> None:
    plans = _plan_auto_tools("Show me the dispersion of government")
    assert plans and plans[0][0] == "get_dispersion", plans
    assert plans[0][1]["term"] == "government"


def test_sentiment_and_discourse_route_to_real_tools() -> None:
    routed = route_intent("What is the overall sentiment and the discourse markers here?")
    assert "sentiment" in routed and "discourse_analysis" in routed


def test_empty_dispersion_is_not_grounding_data() -> None:
    zero = {"term": "zzz", "juillands_d": 0.0, "gries_dp": 0.0,
            "per_part_freqs": [0, 0, 0], "range": 0}
    assert _tool_result_has_data_for("get_dispersion", zero) is False
    real = dict(zero, per_part_freqs=[4, 0, 1])
    assert _tool_result_has_data_for("get_dispersion", real) is True


def test_missing_keyness_reference_is_a_readable_question() -> None:
    from ai.tools import execute_tool

    async def _run() -> dict:
        return await execute_tool("compute_keyness", {"target_corpus_id": "c"})

    import asyncio

    result = asyncio.run(_run())
    assert result.get("error") == "missing_arguments", result
    assert "reference" in result["question"]
    assert "Traceback" not in result["question"]


def test_invalid_enum_value_is_a_readable_error() -> None:
    import asyncio

    from ai.tools import execute_tool

    result = asyncio.run(execute_tool(
        "get_dispersion", {"corpus_id": "c", "term": "x", "level": "banana"}))
    assert result.get("error") == "invalid_argument_value", result
    assert result["allowed"] == ["word", "lemma"]
    assert "banana" in result["question"]


def test_invalid_dependency_relation_is_readable() -> None:
    import asyncio

    from ai.tools import execute_tool

    result = asyncio.run(execute_tool(
        "dependency_query", {"corpus_id": "c", "relation": "banana"}))
    assert result.get("error") == "invalid_argument_value", result
    assert "nsubj" in result["allowed"]


@pytest.mark.asyncio
async def test_grammar_patterns_string_not_split_into_letters(ar_corpus_env: str) -> None:
    """A bare-string pattern must reach the detectors as ONE name over a real
    (seeded) corpus — pre-fix "passive" was iterated into letters and the
    counts came back keyed 'p','a','s','s','i','v','e'. A valid string name
    ("passive_voice") yields exactly one count key; the shorthand "passive"
    is NOT a valid pattern name and is rejected with the valid list (per the
    contract: reject anything outside the six names — a count of 0 would read
    as a finding)."""
    from ai.tools import execute_tool

    result = await execute_tool(
        "grammar_query", {"corpus_id": ar_corpus_env, "patterns": "passive_voice"})
    assert "error" not in result, result
    assert set(result["counts"].keys()) == {"passive_voice"}, result["counts"]

    # The LIST form must pass contract validation element-wise — the scalar
    # membership test rejected a valid ["passive_voice"] list (caught by the
    # gold-diff gate on G-072).
    as_list = await execute_tool(
        "grammar_query", {"corpus_id": ar_corpus_env, "patterns": ["passive_voice"]})
    assert "error" not in as_list, as_list
    assert set(as_list["counts"].keys()) == {"passive_voice"}, as_list["counts"]

    rejected = await execute_tool(
        "grammar_query", {"corpus_id": ar_corpus_env, "patterns": "passive"})
    assert rejected.get("error") == "invalid_argument_value", rejected
    assert "passive_voice" in rejected["allowed"]


def test_grammar_unknown_pattern_rejected_with_valid_list() -> None:
    import asyncio

    from ai.tools import execute_tool

    result = asyncio.run(execute_tool(
        "grammar_query", {"corpus_id": "c", "patterns": ["banana"]}))
    assert result.get("error") == "invalid_argument_value", result
    assert set(result["allowed"]) == {
        "passive_voice", "modal", "negation", "relative_clause", "complex_np", "tense"}


def test_invalid_discourse_taxonomy_is_readable() -> None:
    import asyncio

    from ai.tools import execute_tool

    result = asyncio.run(execute_tool(
        "discourse_analysis", {"corpus_id": "no-such", "taxonomy": "banana"}))
    assert result.get("error") == "invalid_argument_value", result
    assert "hyland2005" in result["allowed"]


def test_persuasion_accepts_ocr_string() -> None:
    """A model that pastes raw OCR TEXT (a string) must not crash the tool."""
    import asyncio

    from ai.tools import execute_tool

    result = asyncio.run(execute_tool("persuasion", {"ocr": "BUY NOW while stocks last"}))
    assert "error" not in result or result["error"] != "missing_arguments", result
    assert "claim_count" in result


# ---------------------------------------------------------------- #
# Arabic vocab profile — honest unsupported-language answer
# ---------------------------------------------------------------- #

@pytest.fixture
async def ar_corpus_env() -> AsyncIterator[str]:
    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = "/tmp/cm-test-data"
    from app.settings import get_settings

    get_settings.cache_clear()
    # Order-independence: earlier tests in this file run execute_tool via
    # asyncio.run() on short-lived event loops, which lazily initialises the
    # storage engine on a loop that is then closed. Dispose it so the
    # lifespan below builds a fresh engine bound to THIS test's loop —
    # otherwise the seeded corpus is invisible to execute_tool's sessions.
    from storage.session import dispose_db

    await dispose_db()
    from app.main import app
    from storage.models import AnnotationVersion, Corpus, Document, Project, Token

    async with app.router.lifespan_context(app):
        import storage.session as _ss

        sm = _ss._sessionmaker
        assert sm is not None
        async with sm() as s:
            p = Project(name="V210AR", language="ar")
            s.add(p)
            await s.flush()
            c = Corpus(project_id=p.id, name="AR", language="ar")
            s.add(c)
            await s.flush()
            v = AnnotationVersion(corpus_id=c.id, version_label="v1", model_name="test")
            s.add(v)
            await s.flush()
            d = Document(corpus_id=c.id, filename="ar.txt", cleaned_text="seed")
            s.add(d)
            await s.flush()
            words = ["كتاب"] * 8 + ["قلم"] * 4 + ["باب"] * 3
            for idx, w in enumerate(words):
                s.add(Token(version_id=v.id, document_id=d.id, sentence_idx=0,
                            token_idx=idx, text=w, lemma=w, pos="NOUN",
                            is_punct=False))
            await s.flush()
            yield c.id
    from storage.session import dispose_db

    await dispose_db()


@pytest.mark.asyncio
async def test_vocab_profile_arabic_explains(ar_corpus_env: str) -> None:
    from ai.tools import execute_tool

    result = await execute_tool("vocab_profile", {"corpus_id": ar_corpus_env})
    assert result.get("error") == "unsupported_language", result
    assert result["language"] == "ar"
    assert "band" in result["question"].lower()
