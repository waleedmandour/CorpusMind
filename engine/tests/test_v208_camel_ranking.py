"""v2.0.8 defect A5 — CamelBackend takes analyses[0], which is unranked.

Field report: CAMeL's MaxLikelihoodAnalyzer returns analyses in an
internal order, NOT ranked by probability. The backend took analyses[0]
verbatim, so a token like ذهب could be stored as the noun ذَهَاب ("gold",
unranked first) instead of the verb ذَهَبَ ("went") that the
probability-ranked analyses prefer, and prepositions (إلى على في) could
come out as nouns.

Fix contract: rank the analyses by pos_lex_logprob (descending), tie-break
by lex_logprob (descending), then take the first. Missing/None scores rank
last, never crash.

NOTE (re-tagging): corpora tagged before this change keep the unranked
analyses in their stored versions. Re-run the Arabic analysis (re-tag the
corpus) to benefit — existing Token rows are not migrated.

The tests feed realistic CALIMA MA-shaped analysis dicts through the
ranking helper (no camel_tools install needed in CI).
"""
from __future__ import annotations

import pytest

from nlp.arabic.pipeline import rank_analyses


def _dhab_analyses() -> list[dict]:
    """ذهب: the internal order puts the noun ذَهَاب first; the verb
    ذَهَبَ carries the higher probability scores."""
    return [
        {"lex": "ذَهَاب", "stem": "ذَهَاب", "root": "ذ ه ب", "pattern": "فَعَال",
         "pos": "noun", "gen": "m", "num": "s",
         "pos_lex_logprob": -8.31, "lex_logprob": -9.02},
        {"lex": "ذَهَبَ", "stem": "ذَهَب", "root": "ذ ه ب", "pattern": "فَعَلَ",
         "pos": "verb", "per": "3", "gen": "m", "num": "s", "asp": "p", "mod": "i", "vox": "a",
         "pos_lex_logprob": -4.12, "lex_logprob": -5.30},
        {"lex": "ذَهَب", "stem": "ذَهَب", "root": "ذ ه ب", "pattern": "فَعْل",
         "pos": "noun", "gen": "m", "num": "s",
         "pos_lex_logprob": -4.20, "lex_logprob": -9.90},
    ]


@pytest.mark.parametrize("surface", ["ذهب", "إلى", "على", "في"])
def test_ranked_analysis_pos(surface: str) -> None:
    """ذهب ranks as a verb; إلى/على/في rank as prepositions — regardless of
    the internal (unranked) order the analyzer returns."""
    if surface == "ذهب":
        analyses = _dhab_analyses()
    else:
        # Prepositions: the unranked first entry is a (wrong) noun reading;
        # the prep analysis carries the real probability scores.
        lexes = {"إلى": "إِلَى", "على": "عَلَى", "في": "فِي"}
        analyses = [
            {"lex": f"نُون_{surface}", "stem": f"نُون_{surface}", "root": "",
             "pattern": "", "pos": "noun", "gen": "m", "num": "s",
             "pos_lex_logprob": -11.7, "lex_logprob": -12.4},
            {"lex": lexes[surface], "stem": lexes[surface], "root": "",
             "pattern": "", "pos": "prep",
             "pos_lex_logprob": -3.05, "lex_logprob": -2.10},
        ]
    top = rank_analyses(analyses)[0]
    expected = "verb" if surface == "ذهب" else "prep"
    assert top["pos"] == expected, (
        f"{surface} must rank as {expected} (got {top['pos']} — the old code "
        "took the unranked analyses[0])"
    )
    assert top["lex"] in (lexes[surface] if surface != "ذهب" else {"ذَهَبَ", "ذَهَب"})


def test_ranking_prefers_pos_lex_logprob_then_lex_logprob() -> None:
    """The documented order: pos_lex_logprob first, lex_logprob as the
    tie-break (ذَهَبَ beats ذَهَب on lex_logprob at equal pos_lex_logprob)."""
    analyses = _dhab_analyses()
    for a in analyses:
        if a["lex"] == "ذَهَب":
            a["pos_lex_logprob"] = -4.12  # tie with the verb
    top = rank_analyses(analyses)[0]
    assert top["lex"] == "ذَهَبَ", "lex_logprob (-5.30 > -9.90) breaks the tie"


def test_ranking_survives_missing_scores() -> None:
    """Analyses without scores rank last instead of crashing (float('-inf'))."""
    analyses = [
        {"lex": "بِدُونِ_سُكَّان", "pos": "noun"},  # no scores at all
        {"lex": "فِي", "pos": "prep", "pos_lex_logprob": None, "lex_logprob": -3.0},
        {"lex": "عَلَى", "pos": "prep", "pos_lex_logprob": -3.0, "lex_logprob": None},
    ]
    ranked = rank_analyses(analyses)
    assert ranked[0]["lex"] == "عَلَى"
    assert len(ranked) == 3  # nothing dropped
