# Figure captions — granite4:tiny-h @16384 analysis bundle (manuscript-ready)

All figures are generated from `metrics.json` / `per_question.csv` /
`g4t_majority_vector.json` in this folder, which are computed from the committed
as-run artifacts (repo-scorer verdicts of record, frozen gold `480f5230…`). PNG
(150 dpi) and PDF versions are provided. Captions are written for direct reuse
in the manuscript.

**Figure 1.** Verdict composition per repetition (`fig1_verdict_composition`).
Five-class composition of the 80 grounding questions in each of the three
repetitions of the granite4:tiny-h @16384 arm (repo scorer, as-run). PASS
28/23/22; MISSING_NUMBER 14/9/12; HALLUCINATED 27/36/34; TRAP_FAILURE 11/11/11;
NO_ANSWER 0/1/1 (the G-063 transport errors in reps 2–3).

**Figure 2.** PASS rates with Wilson 95% CIs (`fig2_pass_rate`). Per-repetition
PASS rates 35.0% / 28.7% / 27.5% and the majority-vote rate (PASS in ≥2 of 3)
30.0% (24/80), all on n = 80 paired questions. Dashed line: the pinned
qwen2.5:7b majority (20/80), the comparator of the plan §4 confirmatory test.

**Figure 3.** Per-question verdict map across repetitions
(`fig3_verdict_heatmap`). Each row is one of the 80 questions, columns are
repetitions; colour gives the five-class verdict. Reading aid for stability:
16 questions are PASS in all three repetitions; 56 are never PASS.

**Figure 4.** Per-category PASS rates (`fig4_category_pass`). Stable strengths
(sentiment 5/5 in every rep; pos_grammar 3/2/3 of 3) against flat and
near-zero categories (discourse 0/3 in every rep; trap 2/0/1 of 8 — the only
category with honest-trap passes in reps 1 and 3; dispersion 2/0/0 of 7;
kwic 1/0/1 of 7; arabic_tools 2/1/1 of 4), with keyness, cql, diversity and
corpus_stats unstable across reps.

**Figure 5.** Per-question wall time, answered questions only
(`fig5_latency`). Medians 57.2 / 56.8 / 54.6 s — roughly a third of the
llama3.1:8b arm's 191–202 s on the same machine and protocol, consistent with
the 1B-active hybrid MoE serving footprint. The two G-063 transport misses
(walls 1134.0 s and 1134.5 s before the HTTP 502) are excluded as NO_ANSWER
and appear as absent points. CPU-only serving at the pinned
Ollama 0.40.13 / 16384 context.

**Figure 6.** Repetition stability (`fig6_reproducibility`). Five-class
identical-verdict rates 75.0% / 72.5% / 78.8%; binary PASS agreement
83.8% / 85.0% / 88.8%; Cohen's κ (binary) 0.63 / 0.65 / 0.72 for rep pairs
r1–r2 / r1–r3 / r2–r3 — lower than the committed arms (llama 0.75–0.83).

**Figure 7.** PASS rate across arms, descriptive (`fig7_arm_comparison`). The
three granite4:tiny-h @16k repetitions and their majority (24/80) against the
pinned qwen2.5:7b @16k majority (20/80), the llama3.1:8b @16k majority (19/80)
and the three CI arms (qwen2.5:3b @4k 4/80; qwen2.5:3b @16k 18/80;
qwen2.5:1.5b @16k 15/80; n=1 each, 300 s CI deadline). No significance language
attaches to the non-pinned pairs; the confirmatory comparison is Figure 2 /
`stats_confirmatory_mcnemar.json`.
