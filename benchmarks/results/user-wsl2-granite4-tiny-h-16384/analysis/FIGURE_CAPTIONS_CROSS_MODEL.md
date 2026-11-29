# Figure captions — cross-model comparison set (manuscript-ready)

All five figures are generated exclusively from the committed as-run bundles
(`user-wsl2-7b-16384`, `user-wsl2-llama3.1-8b-16384`,
`user-wsl2-granite4-tiny-h-16384`); PNG (150 dpi) and PDF versions provided,
matching the bundle's fig1–fig7 conventions. Captions are written for direct
reuse in the manuscript.

**Figure 8 (`fig8_hh_separation`).** Pre-registered H-H separation rule (granite
arms plan v1 §1): per-repetition HALLUCINATED counts for the two committed
comparators and the tested arm. granite4:tiny-h's maximum (36, rep 2) is not
strictly below the qwen2.5:7b minimum (31) or the llama3.1:8b minimum (23), so
H-H is **not met** against either comparator; Arm A (granite3.3:8b) is not
assessable (gate-2 termination, no measurement). Descriptive rule: no p-value;
a tie would not be separation.

**Figure 9 (`fig9_composition_cross_model`).** Five-class verdict composition
per repetition (n = 80) for the three measured Tier B arms. granite4:tiny-h
replicates the qwen2.5:7b HALLUCINATED-dominated profile (27/36/34 vs 34/35/31)
whereas llama3.1:8b splits failure mass toward MISSING_NUMBER (25/22/22) — the
abstention-shift contrast that motivates the plan's five-class scorer.

**Figure 10 (`fig10_mcnemar_discordance`).** Confirmatory exact McNemar of the
granite4:tiny-h majority vector against the pinned qwen2.5:7b majority vector
(sha256 f36a02ec…): 10 both-PASS, b = 14 granite4-only, c = 10 qwen-only,
46 neither; p = 0.5413 two-sided, Holm-adjusted at the gate-out family m = 7
(p_adj = 1.00). Reading per plan §4: no detectable difference at n = 80, never
evidence of equivalence.

**Figure 11 (`fig11_latency_cross_model`).** Median wall-clock time per
question, three repetitions, same machine/protocol: granite4:tiny-h
54.6–57.2 s versus 171.8–201.8 s for the dense 7–8B arms — roughly a third of
the serving cost, consistent with the ~1B-active hybrid MoE footprint.

**Figure 12 (`fig12_category_cross_model`).** Mean per-category pass rate over
three repetitions (rows sorted by cross-arm mean). Shared sentiment strength;
dispersion and kwic are qwen/llama territory (granite4:tiny-h 0.10 and 0.10);
discourse is llama-only; collocation, pos_grammar and register favour
granite4:tiny-h over llama; CQL and diversity stay near zero except granite4's
cql 0.28. Counts per repetition in `cross_model_category_means.csv`.
