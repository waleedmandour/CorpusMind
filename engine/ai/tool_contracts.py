"""One contract for every AI tool (v2.0.10 Part 2 of the follow-up prompt).

The follow-up prompt's finding: the 28 tools were patched one by one and the
auto-planner routed on scattered substring keyword lists — so feature names
were used as search words ("the dispersion of government" searched
"dispersion"), requests for tools the auto-planner did not know fell through
to the corpus overview ("wrong tool, presented as grounded"), "pos" matched
inside "possible", invalid enum values silently fell back, empty results
counted as grounding data, and missing arguments surfaced as raw TypeErrors.

This module is the SINGLE registry each tool declares:

- ``intent_words``    — English AND Arabic triggers (word-boundary matched;
- ``required``        — every required argument and where each comes from
                        (message → panel context → ask the user);
- ``allowed``         — the values each enum argument may take; the executor
                        validates and answers with a readable error instead
                        of silently falling back;
- ``has_data``        — whether a tool result carries real data (an empty
                        result is a real answer but NOT grounding);
- ``summary``         — the one-line format the model should report;
- ``notes``           — what the tool cannot do (say so instead of faking).

The assistant's auto-planner and term extractor read intent words from here;
``execute_tool`` enforces ``allowed`` and converts missing-argument
TypeErrors into readable questions.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

_ROW_KEYS = ("top_collocates", "rows", "lines", "top_items", "top_ngrams",
             "positive_keywords", "negative_keywords", "per_part_freqs",
             "distribution_top", "counts", "image_sets", "candidates")


def _default_has_data(result: object) -> bool:
    if not isinstance(result, dict) or not result or "error" in result:
        return False
    return any(bool(result.get(k)) for k in _ROW_KEYS)


def _rows_has_data(key: str) -> Callable[[object], bool]:
    def _check(result: object) -> bool:
        if not isinstance(result, dict) or "error" in result:
            return False
        return bool(result.get(key))
    return _check


def _dispersion_has_data(result: object) -> bool:
    if not isinstance(result, dict) or "error" in result:
        return False
    freqs = result.get("per_part_freqs") or []
    try:
        return any(float(f) > 0 for f in freqs)
    except (TypeError, ValueError):
        return False


def _grammar_has_data(result: object) -> bool:
    if not isinstance(result, dict) or "error" in result:
        return False
    counts = result.get("counts") or {}
    return isinstance(counts, dict) and sum(
        int(v) for v in counts.values() if isinstance(v, (int, float))
    ) > 0


def _no_error(result: object) -> bool:
    return isinstance(result, dict) and "error" not in result


def _claims_has_data(result: object) -> bool:
    if not isinstance(result, dict) or "error" in result:
        return False
    return int(result.get("claim_count") or 0) > 0


@dataclass(frozen=True)
class ToolContract:
    """Declarative contract for one AI tool (see module docstring)."""
    name: str
    intent_words: tuple[str, ...] = ()
    required: tuple[tuple[str, tuple[str, ...]], ...] = ()
    allowed: dict[str, tuple[str, ...]] = field(default_factory=dict)
    has_data: Callable[[object], bool] = _default_has_data
    summary: str = ""
    notes: str = ""
    # v2.0.10 (Part 3): the analysis panel that publishes this tool's
    # transient context (feature, corpus id, submitted settings) and the
    # context keys passed through as same-named tool arguments. The message's
    # own values always win; the panel only fills arguments the model left
    # out. Each entry is validated against the tool wrapper's signature by
    # test_v211_panel_context.py, so a renamed argument fails the suite.
    # v2.0.10 (Part 3): the analysis panel that publishes this tool's
    # transient context (feature, corpus id, submitted settings) and the
    # context keys passed through as same-named tool arguments. The message's
    # own values always win; the panel only fills arguments the model left
    # out. Each entry is validated against the tool wrapper's signature by
    # test_v211_panel_context.py, so a renamed argument fails the suite.
    panel_feature: str = ""
    panel_params: tuple[str, ...] = ()


# Dependency relations: a broad UD set — anything outside it answers with a
# readable error instead of an empty result that reads as a finding.
VALID_DEPENDENCY_RELATIONS = (
    "nsubj", "obj", "iobj", "obl", "amod", "nmod", "advmod", "acl", "aux",
    "aux:pass", "cop", "mark", "case", "cc", "conj", "xcomp", "ccomp",
    "compound", "det", "expl", "parataxis",
)

# Discourse taxonomies — mirror compute_discourse_analysis.
VALID_TAXONOMIES = ("hyland2005", "hallidayhasan1976", "martinwhite2005", "usas")

# Grammar detectors — the six valid pattern names (mirrors
# discourse.service.GRAMMAR_DETECTORS; imported lazily by the tool wrapper).

TOOL_CONTRACTS: dict[str, ToolContract] = {
    # ---- corpus statistics ------------------------------------------------
    "get_corpus_overview": ToolContract(
        name="get_corpus_overview",
        intent_words=("overview", "describe the corpus", "what is in the corpus",
                      "summarize the corpus", "نظرة عامة", "ملخص", "ما في هذا المجموعة"),
        # v2.0.11 hotfix: the default has_data scans _ROW_KEYS, which the
        # overview's nested text_side/vision_side shape never satisfies at
        # top level — an overview of a corpus WITH data reported "no data".
        has_data=lambda r: (
            isinstance(r, dict) and "error" not in r
            and (int((r.get("text_side") or {}).get("token_count") or 0) > 0
                 or int((r.get("vision_side") or {}).get("image_count") or 0) > 0)
        ),
        summary="Documents, token/type/sentence totals and image coverage.",
    ),
    "get_frequency": ToolContract(
        name="get_frequency",
        intent_words=("frequency", "most common", "top words", "word list",
                      "frequent", "تكرار", "الأكثر شيوعا", "قائمة الكلمات"),
        # v2.0.11 hotfix: compute_frequency supports root and pattern (the
        # Arabic morph layer) — the contract blocked them. has_data read
        # "rows", a key the tool never emits (real key: top_items), so a
        # data-bearing result always reported "no data".
        allowed={"unit": ("word", "lemma", "pos", "root", "pattern")},
        has_data=_rows_has_data("top_items"),
        summary="Ranked list with raw counts and per-million rates.",
    ),
    "search_concordance": ToolContract(
        name="search_concordance",
        intent_words=("concordance", "kwic", "occurrences", "appearances",
                      "contexts of", "examples of", "instances of", "hits of",
                      "where does", "where appears", "سياق", "أمثلة", "مواضع",
                      "حالات", "أين تظهر", "أين ترد"),
        required=(("query", ("message", "panel", "ask")),),
        allowed={"level": ("word", "lemma", "pos")},
        has_data=_rows_has_data("lines"),
        summary="KWIC lines with line_id citations.",
    ),
    "search_cql": ToolContract(
        name="search_cql",
        intent_words=("cql", "corpus query", "pattern query", "position query",
                      "استعلام"),
        required=(("query", ("message", "ask")),),
        has_data=_rows_has_data("lines"),
        summary="CQL-lite matches with line citations.",
    ),
    "compute_collocations": ToolContract(
        name="compute_collocations",
        # word-boundary matching needs every inflected form spelled out —
        # the old substring "collocat" also matched "collocates", which the
        # exact words missed (caught by test_plan_auto_tools_intents).
        intent_words=("collocation", "collocations", "collocate", "collocates",
                      "collocating", "co-occurrence",
                      "متلازمات", "التلازمات", "تلازمات"),
        required=(("node", ("message", "panel", "ask")),),
        allowed={"level": ("word", "lemma")},
        has_data=_rows_has_data("top_collocates"),
        summary="MI, t-score, log-likelihood, Dice, ΔP per collocate + window.",
    ),
    "compute_keyness": ToolContract(
        name="compute_keyness",
        intent_words=("keyness", "keyword", "keywords", "distinctive",
                      "الكلمات المفتاحية", "اللفظانية"),
        required=(("target_corpus_id", ("message", "panel", "ask")),
                  ("reference_corpus_id", ("panel", "message", "ask"))),
        has_data=_rows_has_data("positive_keywords"),
        summary="Positive/negative keywords: significance + effect size.",
        notes=("Needs a reference corpus: take it from the analysis panel's "
               "reference selector, or ask the user. Bundled reference word "
               "lists are not keyed to arbitrary corpora and are not a "
               "substitute for a user-chosen reference."),
    ),
    "get_dispersion": ToolContract(
        name="get_dispersion",
        intent_words=("dispersion", "distribution", "spread of", "spread across",
                      "توزيع", "انتشار"),
        required=(("term", ("message", "panel", "ask")),),
        allowed={"level": ("word", "lemma")},
        has_data=_dispersion_has_data,
        summary="Juilland's D, Gries' DP, range across corpus parts.",
        notes=("A term that does not occur scores D=0/DP=0 — report that as "
               "absence, never as a dispersion finding."),
    ),
    "get_ngrams": ToolContract(
        name="get_ngrams",
        # v2.0.11 hotfix: the word-boundary matcher never fired on the
        # plurals ("bigrams of 'climate'" routed to overview+frequency).
        intent_words=("n-gram", "ngram", "bigram", "bigrams", "trigram",
                      "trigrams", "fourgrams", "ngrams", "lexical bundle",
                      "المقتطفات", "الثنائيات", "الثلاثيات"),
        # no unit allowed-set: compute_ngrams works on words only — declaring
        # a unit would let the model pass one and get a TypeError.
        has_data=_rows_has_data("top_ngrams"),
        summary="Ranked n-grams with frequencies.",
    ),
    "get_pos_analysis": ToolContract(
        name="get_pos_analysis",
        intent_words=("part of speech", "pos tags", "grammatical categories",
                      "word classes", "أجزاء الكلام", "التصنيف النحوي"),
        # v2.0.11 hotfix: has_data read "rows" — the real key is
        # distribution_top.
        has_data=_rows_has_data("distribution_top"),
        summary="POS distribution and bigrams.",
    ),
    "grammar_query": ToolContract(
        name="grammar_query",
        intent_words=("passive voice", "passives", "modal verbs", "negation",
                      "relative clause", "noun phrase", "tense", "grammar pattern",
                      "المبني للمجهول", "الأفعال الناقصة", "النفي", "الأسلوب النحوي"),
        allowed={"patterns": ("passive_voice", "modal", "negation",
                              "relative_clause", "complex_np", "tense")},
        has_data=_grammar_has_data,
        summary="Counts + examples per grammar pattern (valid names only).",
        notes=("patterns accepts ONLY: passive_voice, modal, negation, "
               "relative_clause, complex_np, tense — anything else is "
               "rejected with the valid list, never counted as 0."),
    ),
    "dependency_query": ToolContract(
        name="dependency_query",
        intent_words=("dependency", "subjects of", "objects of", "valency",
                      "verb government", "التبعية", "أفعال متعدية"),
        allowed={"relation": VALID_DEPENDENCY_RELATIONS},
        has_data=_rows_has_data("top_pairs"),
        summary="Most frequent governor→dependent pairs for one UD relation.",
    ),
    "discourse_analysis": ToolContract(
        name="discourse_analysis",
        intent_words=("discourse", "metadiscourse", "discourse markers",
                      "connectors", "التماسك", "الروابط الخطابية", "الخطاب"),
        allowed={"taxonomy": VALID_TAXONOMIES},
        has_data=_rows_has_data("categories"),
        summary="Marker frequencies under the chosen taxonomy.",
    ),
    "vocab_profile": ToolContract(
        name="vocab_profile",
        intent_words=("vocabulary profile", "vocab profile", "word bands",
                      "academic words", "rare words", "lexical profile",
                      "الحصيلة المعجمية", "الكلمات الأكاديمية", "ملف المفردات"),
        has_data=_rows_has_data("bands"),
        summary="Band coverage + rare/academic word counts.",
        notes=("English corpora only — the band lists are English; for an "
               "Arabic corpus the tool explains that and does not fake bands."),
    ),
    "sentiment": ToolContract(
        name="sentiment",
        # v2.0.11 hotfix: Arabic matches by substring, so the
        # article-prefixed forms never matched the bare words users write
        # ("حلل مشاعر هذا النص" fell back to overview+frequency).
        intent_words=("sentiment", "tone", "emotional", "polarity",
                      "المشاعر", "النبرة", "العاطفة",
                      "مشاعر", "نبرة", "عاطفة", "تحليل الاتجاه"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(r.get("total_sentences") or 0) > 0,
        summary="Positive/negative/neutral sentence shares + mean score.",
    ),
    "metaphor_candidates": ToolContract(
        name="metaphor_candidates",
        intent_words=("metaphor", "metaphors", "figurative", "مجاز", "استعارة"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(r.get("candidate_count") or 0) > 0,
        summary="MIPVU candidates (human verification required).",
        notes=("Candidates only — never presented as confirmed metaphors."),
    ),
    "framing": ToolContract(
        name="framing",
        intent_words=("framing", "entman", "أطر", "التأطير"),
        has_data=_claims_has_data,
        summary="Entman 4-function framing claims over cached image analysis.",
        notes=("Reads the CACHED Lens analysis: pass image_set_id or image_id "
               "— the engine loads colours/composition/OCR itself."),
    ),
    "persuasion": ToolContract(
        name="persuasion",
        intent_words=("persuasion", "rhetoric", "الإقناع", "البلاغة"),
        has_data=_claims_has_data,
        summary="Aristotle + Toulmin claims over cached image analysis.",
        notes="Same cached-analysis loading as framing.",
    ),
    "visual_grammar": ToolContract(
        name="visual_grammar",
        intent_words=("visual grammar", "image composition", "قراءة بصرية"),
        has_data=_claims_has_data,
        summary="Kress & van Leeuwen claims over cached image analysis.",
        notes="Same cached-analysis loading as framing.",
    ),
    "social_semiotic": ToolContract(
        name="social_semiotic",
        intent_words=("social semiotic", "semiotic", "السيميائية"),
        has_data=_claims_has_data,
        summary="Social-semiotic claims over cached image analysis.",
        notes="Same cached-analysis loading as framing.",
    ),
    "cda": ToolContract(
        name="cda",
        intent_words=("critical discourse", "cda", "fairclough",
                      "التحليل النقدي للخطاب"),
        has_data=_claims_has_data,
        summary="CDA claims over cached image analysis.",
        notes="Same cached-analysis loading as framing.",
    ),
    "list_image_sets": ToolContract(
        name="list_image_sets",
        intent_words=("image sets", "list images", "مجموعات الصور", "الصور"),
        has_data=_rows_has_data("image_sets"),
        summary="Image sets in the corpus with counts.",
    ),
    "get_image_set_summary": ToolContract(
        name="get_image_set_summary",
        intent_words=("image set summary", "summarize images", "وصف الصور"),
        required=(("image_set_id", ("message", "panel", "ask")),),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(r.get("image_count") or 0) > 0,
        summary="Cached-analysis digest: coverage, themes, OCR word list.",
    ),
    # ---- Arabic text tools (analyse PASTED text, not the corpus) -----------
    "arabic_morphology": ToolContract(
        name="arabic_morphology",
        intent_words=("morpholog", "analyze this arabic", "صرف", "تحليل هذه"),
        required=(("text", ("message", "ask")),),
        summary="Per-token POS/lemma/root for PASTED text.",
        notes=("Analyses the text PASTED IN THE MESSAGE — not the corpus. "
               "When the user means the corpus, fetch corpus text first and "
               "say what was analysed."),
    ),
    "arabic_roots": ToolContract(
        name="arabic_roots",
        intent_words=("root of", "roots of", "جذر", "الجذور"),
        required=(("text", ("message", "ask")),),
        summary="Roots/patterns for PASTED text.",
        notes="Analyses the text pasted in the message — not the corpus.",
    ),
    "arabic_dialect_id": ToolContract(
        name="arabic_dialect_id",
        intent_words=("dialect", "لهجة", "اللهجة"),
        required=(("text", ("message", "ask")),),
        summary="Dialect distribution for PASTED text.",
        notes="Analyses the text pasted in the message — not the corpus.",
    ),
    "arabic_register": ToolContract(
        name="arabic_register",
        intent_words=("register", "سجل", "الأسلوب"),
        required=(("text", ("message", "ask")),),
        summary="MSA/classical/register classification for PASTED text.",
        notes="Analyses the text pasted in the message — not the corpus.",
    ),
    "arabic_transliterate": ToolContract(
        name="arabic_transliterate",
        intent_words=("transliterate", "buckwalter", "نقل حرفي"),
        required=(("text", ("message", "ask")),),
        summary="Buckwalter transliteration of PASTED text.",
        notes="Analyses the text pasted in the message — not the corpus.",
    ),
    "ping": ToolContract(
        name="ping",
        intent_words=("ping", "are you up", "حالة المحرك"),
        summary="Engine health probe.",
    ),
    # ------------------------------------------------------------- #
    # v2.0.13-rc1 (F-impl-1): metadata / learner / OCR / subcorpus
    # ------------------------------------------------------------- #
    "get_metadata_schema": ToolContract(
        name="get_metadata_schema",
        intent_words=("metadata", "schema", "coverage", "what metadata",
                      "how complete", "البيانات الوصفية", "التغطية", "المخطط"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("fields")),
        summary="Profile fields (EN/AR labels, types, enums) + coverage %.",
        notes=("coverage_pct is DATA COMPLETENESS — never compare groups "
               "built from a field below 60% coverage without saying so."),
    ),
    "get_metadata_distribution": ToolContract(
        name="get_metadata_distribution",
        intent_words=("genre", "register", "group by", "grouped by",
                      "value counts", "cefr", "proficiency", "l1",
                      "النوع", "السجل", "حسب"),
        required=(("field", ("message", "ask")),),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and (bool(r.get("values")) or int((r.get("uncategorised") or {}).get("documents") or 0) > 0),
        summary="Per-value document/token sizes + coverage for one field.",
        notes=("Call this BEFORE any group comparison: state group sizes "
               "(documents + tokens), keep '(uncategorised)' visible, and "
               "refuse comparisons from fields below 60% coverage or groups "
               "below 5 docs / 2,000 tokens."),
    ),
    "list_documents": ToolContract(
        name="list_documents",
        intent_words=("which documents", "list documents", "document list",
                      "documents in", "أي المستندات", "قائمة الملفات"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("documents")),
        summary="Documents + metadata + token counts (cite doc:<id>).",
        notes=("meta_filter uses the subcorpus criteria language: "
               "{\"genre\": \"news\"}, {\"genre_in\": [...]}, "
               "{\"year_exists\": true|false}, {\"year_min\"}/{\"year_max\"}."),
    ),
    "group_frequency": ToolContract(
        name="group_frequency",
        intent_words=("pivot", "per genre", "by genre", "per year", "by year",
                      "frequency by", "حسب النوع", "حسب السنة", "التوزيع التكراري"),
        required=(("meta_field", ("message", "ask")),),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("groups")),
        summary="Grouped frequency pivot with per-group sizes.",
        notes=("Report group sizes (documents + tokens) next to every "
               "proportion — unequal sizes change reliability, not direction."),
    ),
    "get_readability": ToolContract(
        name="get_readability",
        intent_words=("readability", "flesch", "lix", "rix", "reading ease",
                      "reading level", "قابلية القراءة", "صعوبة النص"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(r.get("documents") or 0) > 0,
        summary="Flesch (EN only, higher=easier) + LIX/RIX (higher=harder).",
        notes=("Report the per-document spread, not just the mean. Flesch "
               "needs English text; for other languages only LIX/RIX appear."),
    ),
    "learner_caf": ToolContract(
        name="learner_caf",
        intent_words=("caf", "learner", "accuracy", "fluency", "complexity",
                      "learner corpus", "المتعلم", "الطلاقة", "الدقة"),
        allowed={"group_by": ("none", "l1", "proficiency")},
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(((r.get("overall") or {}).get("tokens") if isinstance(r.get("overall"), dict) else 0) or 0) > 0,
        summary="CAF battery + optional learner-facet grouping.",
        notes=("Accuracy figures are heuristic proxies — the result carries "
               "formula citations; restate them and never reduce CAF to one score."),
    ),
    "ocr_search": ToolContract(
        name="ocr_search",
        intent_words=("ocr", "text in image", "image text", "التعرف الضوئي"),
        required=(("image_set_id", ("message", "panel", "ask")),
                  ("query", ("message", "ask"))),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and int(r.get("hit_count") or 0) > 0,
        summary="KWIC-style hits over an image set's OCR text.",
        notes=("OCR text contains recognition errors — treat low-frequency "
               "OCR terms as hypotheses and verify against the hit lines."),
    ),
    "ocr_frequency": ToolContract(
        name="ocr_frequency",
        intent_words=("ocr frequency", "ocr words", "ocr word list", "كلمات الصور"),
        required=(("image_set_id", ("message", "panel", "ask")),),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("frequency")),
        summary="Surface-form word list over OCR text (approximate).",
        notes=("OCR errors distort frequencies (typos split counts)."),
    ),
    "ocr_keyness": ToolContract(
        name="ocr_keyness",
        intent_words=("ocr keyness", "ocr keywords", "compare image sets"),
        required=(("target_set_id", ("message", "panel", "ask")),
                  ("reference_set_id", ("message", "panel", "ask"))),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("rows")),
        summary="Set-vs-set OCR keywords (log-likelihood).",
        notes=("OCR errors inflate type counts — verify top keywords with "
               "ocr_search before claiming."),
    ),
    "list_subcorpora": ToolContract(
        name="list_subcorpora",
        intent_words=("subcorpus", "subcorpora", "saved filter", "المجموعات الفرعية", "المجموعة الفرعية"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("subcorpora")),
        summary="Saved filters with resolved document/token counts.",
        notes=("Use the returned ids as subcorpus_id on scoped tools; CQL "
               "subcorpora re-resolve at analysis time."),
    ),
    # ------------------------------------------------------------- #
    # v2.0.13-rc1: vector KWIC, network, document stats, semantic, learner
    # ------------------------------------------------------------- #
    "search_concordance_vector": ToolContract(
        name="search_concordance_vector",
        intent_words=("vector kwic", "semantic search", "semantically similar", "similar sentences"),
        required=(("query", ("message", "panel", "ask")),),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("lines")),
        summary="Embedding re-ranked KWIC / top-k similar sentences.",
        notes=("Needs a running Ollama embedding model — on failure fall "
               "back to search_concordance. Similarity is a cosine, never a "
               "frequency; cite line_ids verbatim."),
    ),
    "collocation_network": ToolContract(
        name="collocation_network",
        intent_words=("collocation network", "network of collocates", "graph of collocates"),
        required=(("node", ("message", "panel", "ask")),),
        has_data=lambda r: bool(
            isinstance(r, dict) and "error" not in r
            and (r.get("nodes") or r.get("edges") or r.get("collocates"))
        ),
        summary="Strongest collocates as a network for one node.",
        notes="Same computation as the panel's network tab.",
    ),
    "get_document_stats": ToolContract(
        name="get_document_stats",
        intent_words=("document statistics", "per document", "per-document", "text lengths", "document stats", "إحصائيات المستندات", "إحصاءات النصوص", "طول النصوص"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("items")),
        summary="Per-text tokens/types/sentences/TTR/LIX/RIX.",
        notes=("Report the per-document spread — aggregates hide between-text "
               "variation (Brezina & Meyerhoff 2014)."),
    ),
    "semantic_analysis": ToolContract(
        name="semantic_analysis",
        intent_words=("semantic analysis", "semantic fields", "usas", "semantic domains", "الحقول الدلالية"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("distribution")),
        summary="USAS top-level semantic distribution (lexicon-based).",
        notes=("Lexicon lookup, NOT the licensed CLAWS/USAS tagger — report "
               "unmatched_percent alongside every claim."),
    ),
    "learner_errors": ToolContract(
        name="learner_errors",
        intent_words=("learner errors", "error candidates", "mistakes", "أخطاء المتعلمين"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and bool(r.get("candidates")),
        summary="Rule-based error CANDIDATES (human verification required).",
        notes=("Candidates only — never present them as confirmed errors; "
               "rules ship for English and Arabic."),
    ),
    "learner_cia": ToolContract(
        name="learner_cia",
        intent_words=("cia", "contrastive interlanguage", "granger"),
        has_data=lambda r: isinstance(r, dict) and "error" not in r
        and (bool(r.get("keyness")) or bool(r.get("deltas"))),
        summary="Learner L2 vs reference keyness + CAF deltas (Granger 1998).",
        notes="Give a reference corpus id, bundled list name, or compare corpus — never guessed.",
    ),
}

# --------------------------------------------------------------------- #
# v2.0.10 (Part 3): panel context registry. Each analysis panel publishes
# a transient context (feature + corpus id + submitted settings); these
# entries say which panel feeds which tool and which context keys map to
# same-named tool arguments. The assistant's _apply_panel_context fills
# MISSING arguments from the matching panel; message-typed values win.
_PANEL_FEATURES = {
    "search_concordance": ("concordance", ("query", "window")),
    "compute_collocations": ("collocations", ("node", "level", "window",
                                              "span_left", "span_right",
                                              "min_freq", "stopword_list_id",
                                              "pos_exclude", "normalize_arabic")),
    "get_dispersion": ("dispersion", ("term", "level")),
    "get_frequency": ("frequency", ("unit",)),
    "get_ngrams": ("ngrams", ("n", "min_freq", "min_range")),
    "compute_keyness": ("keyness", ("reference_corpus_id",)),
    "discourse_analysis": ("discourse", ("taxonomy",)),
    # v2.0.11 hotfix: the remaining analysis panels publish too.
    "get_pos_analysis": ("pos", ("n",)),
    "grammar_query": ("grammar", ("patterns",)),
    "dependency_query": ("dependency", ("relation",)),
}
for _pname, (_pfeat, _pparams) in _PANEL_FEATURES.items():
    TOOL_CONTRACTS[_pname] = replace(
        TOOL_CONTRACTS[_pname], panel_feature=_pfeat, panel_params=_pparams)


# Tools the auto-planner may execute on intent alone (corpus-backed, no
# reference needed, no per-image objects needed). Keyness is intentionally
# NOT here: it needs a reference corpus (panel/ask), never auto-executed.
# v2.0.13-rc1: the metadata/learner/OCR reads join the list — group_frequency
# is auto-executable only when the planner could resolve a meta_field (see
# assistant._plan_auto_tools); ocr_* need set ids the planner cannot guess.
AUTO_EXECUTABLE = (
    "search_concordance", "get_frequency", "compute_collocations",
    "get_dispersion", "get_ngrams", "get_pos_analysis", "grammar_query",
    "dependency_query", "discourse_analysis", "vocab_profile", "sentiment",
    "metaphor_candidates", "get_corpus_overview",
    "get_metadata_schema", "get_metadata_distribution", "list_documents",
    "group_frequency", "get_readability", "learner_caf", "list_subcorpora",
    "get_document_stats", "semantic_analysis", "learner_errors",
)


def intent_word_set() -> set[str]:
    """Every intent word across all contracts — the term extractor must never
    return a feature name as a search word ("the dispersion of government"
    searches "government", not "dispersion"). Multi-word keywords contribute
    only GLUE components ("of" in "spread of") — a content word inside a
    phrase keyword ("government" in "verb government") stays a valid search
    term."""
    glue = {"of", "the", "a", "for", "to", "in", "on", "and", "is", "are"}
    words: set[str] = set()
    for c in TOOL_CONTRACTS.values():
        for w in c.intent_words:
            words.add(w.lower())
            words.update(part for part in w.lower().split() if part in glue or len(part) <= 2)
    return words


def _word_matches(keyword: str, text_lower: str) -> bool:
    """Word-boundary match for Latin keywords, substring for Arabic (which
    has no word-boundary escapes and longer unambiguous words). "pos" can
    never fire inside "possible" again."""
    if any("\u0600" <= ch <= "\u06FF" for ch in keyword):
        return keyword in text_lower
    if " " in keyword:
        return keyword in text_lower
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text_lower) is not None


# --------------------------------------------------------------------- #
# v2.0.10 (Part 4): concept questions. "What is keyness?" asks for the
# CONCEPT, not for engine numbers — auto-running the tool would answer a
# different question. A message counts as a concept question when it starts
# with a definition prefix and carries NO data term (its salient content is
# only feature words, or nothing at all). "What is the dispersion of
# 'government'?" is NOT a concept question: it names a term.
_CONCEPT_PREFIXES = (
    "what is ", "what are ", "what does ", "what's ", "which is ",
    "ما هو ", "ما هي ", "ما معنى ", "تعريف ",
)


def is_concept_question(user_text: str) -> bool:
    lowered = user_text.strip().lower()
    if not any(lowered.startswith(pref) for pref in _CONCEPT_PREFIXES):
        return False
    # A compute request disguised as a question ("what are the most frequent
    # words?") is NOT a concept question — these markers ask for numbers.
    _COMPUTE_MARKERS = ("most", "top ", "show ", "list ", "compute",
                        "calculat", "rank", "'")
    if any(marker in lowered for marker in _COMPUTE_MARKERS):
        return False
    # The question must be ABOUT a feature: some tool's intent word names
    # the concept ("keyness", "dispersion", اللفظانية).
    iw = intent_word_set()
    if not any(word in lowered for word in iw):
        return False
    from ai.assistant import _salient_terms  # local import: no cycle at import time

    # Term check on the REMAINDER after the prefix: Arabic question nouns
    # ("معنى") are not in the salient-term stopword list, so testing the
    # whole message would keep "what does X mean?" from ever matching.
    remainder = lowered
    for pref in _CONCEPT_PREFIXES:
        if remainder.startswith(pref):
            remainder = remainder[len(pref):]
            break
    terms = _salient_terms(remainder)
    data_terms = [t for t in terms if t not in iw]
    return not data_terms


def route_intent(user_text: str) -> list[str]:
    """Ordered tool names whose intent words appear in the message (word-
    boundary matched). Order follows TOOL_CONTRACTS declaration order."""
    text = user_text.lower()
    hits: list[str] = []
    for name, contract in TOOL_CONTRACTS.items():
        if not contract.intent_words:
            continue
        if any(_word_matches(w.lower(), text) for w in contract.intent_words):
            hits.append(name)
    return hits


def missing_args_question(tool: str, missing: list[str]) -> dict:
    """A readable question for missing arguments (never a raw TypeError)."""
    contract = TOOL_CONTRACTS.get(tool)
    notes = contract.notes if contract else ""
    return {
        "error": "missing_arguments",
        "tool": tool,
        "missing": missing,
        "question": (
            f"Cannot run {tool} yet — missing required information: "
            f"{', '.join(missing)}. Ask the user for it (or read it from the "
            f"analysis panel context) instead of guessing."
        ) + (f" {notes}" if notes else ""),
    }


def invalid_value_error(tool: str, arg: str, value: object, allowed: tuple[str, ...]) -> dict:
    """A readable error for a value outside the contract's allowed set —
    instead of a silent fallback that pretends the user asked for it."""
    return {
        "error": "invalid_argument_value",
        "tool": tool,
        "argument": arg,
        "value": str(value),
        "allowed": list(allowed),
        "question": (
            f"{tool}: {arg}={value!r} is not supported. Supported values: "
            f"{', '.join(allowed)}."
        ),
    }
