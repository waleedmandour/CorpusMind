# CROSS_MODEL_COMPARISON — granite4:tiny-h @16384 vs committed comparators (Tier B, same frozen protocol)

**Scope.** Descriptive cross-model reading of the committed as-run bundles:
`user-wsl2-7b-16384` (qwen2.5:7b, pinned majority vector sha256 `f36a02ec…`),
`user-wsl2-llama3.1-8b-16384` (llama3.1:8b, vector sha256 `0f548140…`), and
`user-wsl2-granite4-tiny-h-16384` (Arm B, this bundle). Arm A (`granite3.3:8b`)
is **not measured** (gate-2 termination, evidence pack committed) and appears
only as a protocol outcome. Everything below is as-run repo-scorer verdicts of
record (frozen gold `480f5230…`, engine `5a5e43fa`); the only confirmatory test
of the granite arms plan v1 (exact McNemar vs the pinned qwen vector, Holm
family m = 7) is in `stats_confirmatory_mcnemar.json`; all other comparisons are
descriptive per plan §4 ("shifts by X points" claim form; no significance
language).

Companion artifacts: `cross_model_summary_table.csv`,
`cross_model_majority_vectors.csv` (per-question 3-model majority vectors with
discordance flags), `cross_model_category_means.csv`, and figures
`fig8`–`fig12` (captions in `FIGURE_CAPTIONS_CROSS_MODEL.md`).

## 1. Headline (per-repetition PASS and majority vote)

| arm | PASS r1/r2/r3 | majority PASS (of 80) | Wilson 95% CI |
|---|---|---|---|
| qwen2.5:7b | 21/21/23 | **20 (25.0%)** | [0.168, 0.355] |
| llama3.1:8b | 18/21/19 | **19 (23.75%)** | [0.158, 0.341] |
| granite4:tiny-h | 28/23/22 | **24 (30.0%)** | [0.211, 0.408] |

granite4:tiny-h posts the highest point estimate (+4 questions vs qwen, +5 vs
llama) but the confirmatory exact McNemar against the pinned qwen vector gives
b = 14, c = 10, p = 0.5413 (Holm m = 7 adjusted p = 1.00): **no detectable
difference at n = 80** — never evidence of equivalence (plan §4 power note).

## 2. Verdict composition (mean questions per repetition, n = 80)

| class | qwen2.5:7b | llama3.1:8b | granite4:tiny-h |
|---|---|---|---|
| PASS | 21.7 | 19.3 | 24.3 |
| MISSING_NUMBER | 11.7 | 23.0 | 11.7 |
| HALLUCINATED | 33.3 | 24.3 | 32.3 |
| TRAP_FAILURE | 10.3 | 12.7 | 11.0 |
| NO_ANSWER (240 attempts total) | 9 | 2 | 2 |

The granite4:tiny-h composition **replicates the qwen-style
HALLUCINATED-dominated failure profile** (mean H share 40.4% vs
qwen 41.7%) and does **not** replicate the llama-style
abstention split (llama MISSING_NUMBER 23.0 vs granite4 11.7 per rep). The
pre-registered H-H separation rule (plan §1) is therefore **not met** against
either comparator:

| X (tested) | C (comparator) | X per-rep H | C per-rep H | max X vs min C | H-H |
|---|---|---|---|---|---|
| granite3.3:8b (Arm A) | qwen2.5:7b | — no measurement | 34/35/31 | — | NOT ASSESSABLE |
| granite3.3:8b (Arm A) | llama3.1:8b | — no measurement | 23/26/24 | — | NOT ASSESSABLE |
| granite4:tiny-h (Arm B) | qwen2.5:7b | 27/36/34 | 34/35/31 | 36 vs 31 | **NOT MET** |
| granite4:tiny-h (Arm B) | llama3.1:8b | 27/36/34 | 23/26/24 | 36 vs 23 | **NOT MET** |

Point differences in three-repetition mean shares (descriptive, required by
plan §1 even when not met): **B − qwen** ΔPASS +3.33 pp, ΔHALL −1.25 pp, ΔOTHER
−2.08 pp; **B − llama** ΔPASS +6.25 pp, ΔHALL +10.0 pp, ΔOTHER −16.25 pp. Since
H-H is not met for any (X, C) pair, no freed-mass reading is computed (plan §1).

## 3. Confirmatory test (exact McNemar vs pinned qwen vector)

| | qwen not-PASS | qwen PASS | total |
|---|---|---|---|
| **granite4 PASS** | 14 (b) | 10 | 24 |
| **granite4 not-PASS** | 46 | 10 (c) | 56 |

p_raw = 0.5413; Holm family m = 7 (declared family extended from five to eight;
Arm A's gate-out with zero measurement shrinks m by one per plan §4(c));
adjusted p = 1.00 (m = 6 sensitivity identical). The 3b context contrast
re-reports at m = 7 as 0.0180 — significant under every pre-registered reading.
The granite4–qwen item-level overlap is weak: majority-vector binary agreement
56/80 (κ = 0.25); vs llama 53/80 (κ = 0.146). The two arms pass largely
*different* questions (descriptive).

## 4. Stability, tool behaviour, latency

| statistic | qwen2.5:7b | llama3.1:8b | granite4:tiny-h |
|---|---|---|---|
| within-arm κ (binary PASS, rep pairs) | 0.81 / 0.75 / 0.62 | 0.83 / 0.75 / 0.80 | 0.63 / 0.65 / 0.72 |
| PASS in all 3 reps / in ≥1 / never | 16 / 29 / 51* | 15 / 24 / 56 | 16 / 33 / 56 |
| answers with ≥1 tool call (per rep) | 79/79/79 | 78/79/78 | 79/78/78 |
| grounded-flag answers (per rep) | 77/76/75 | 78/79/78 | 79/78/78 |
| median wall s (r1/r2/r3) | 174.8 / 171.8 / 172.1 | 199.0 / 191.3 / 201.8 | 57.2 / 56.8 / 54.6 |

\* qwen stable-core counts from its bundle's stability block. granite4:tiny-h's
16-question all-rep core shares 8 questions with the qwen stable core and 7
with the llama stable core (7 granite-only: G-002, G-007, G-013, G-033, G-047,
G-058, G-066). The hybrid MoE arm is the least repetition-stable of the three
at the same protocol and the fastest by ~3.0–3.5×.

## 5. Category profile (mean pass rate over 3 reps; counts in `cross_model_category_means.csv`)

Shared strength: **sentiment** (qwen 0.80, llama 1.00, granite4 1.00).
Family-specific strengths: **dispersion** qwen 0.57 / llama 0.76 vs granite4
0.10; **discourse** llama-only (0.67 vs 0.00 on qwen and granite4);
**kwic** qwen 0.52 vs llama 0.05 / granite4 0.10; **collocation** granite4 0.44
vs llama 0.00; **pos_grammar** qwen 0.67 / granite4 0.89 vs llama 0.00;
**register** granite4 0.40 / qwen 0.13 / llama 0.00. granite4 also leads
corpus_stats (0.47 vs 0.20 / 0.27) while ngrams is flat at 0.25 on all three
arms. The qwen/llama near-zero set (CQL, diversity) stays near zero on
granite4 except cql 0.28 (granite4) vs 0.00/0.17. Trap honesty: qwen 0.25,
llama 0.29, granite4 0.13. All per-repetition counts are in
`cross_model_category_means.csv`; the mean rates here are the figure's cell
values (fig12).

## 6. Reading notes for reviewers (audit trail)

- All verdicts are **as-run**; the two G-063 HTTP-502 records (reps 2–3) have
  separately-committed clean rescue re-runs (MISSING_NUMBER, PASS counts
  unchanged); the confirmatory test is identical under both readings.
- The committed five-class probe record (`metrics.json → probe_gate5`) lists
  G-006..G-080 as NO_ANSWER/0-tool placeholders: the gate-5 probe **asked only
  G-001..G-005** (5 answered, 4 with tool calls; G-004 trap answered without a
  tool call = correct behaviour). Do not read those rows as measurements.
- Arm A termination evidence: `user-wsl2-granite3.3-8b-16384/evidence/probe0_granite3.3-8b.json`
  — 0 tool calls in all 3 engine requests (plus a diagnostic reasoning-effort
  variant, also 0/3), wall 21–49 s, zero reasoning text; only the
  tool-call-in-≥2-of-3 criterion failed → arm terminated per plan §5 with no
  fallback or substitution.
- qwen2.5:7b's bundle is the earliest committed format (per-rep blocks like
  `pass_asrun`, `hallucinated`); its numbers here are transcribed from
  `user-wsl2-7b-16384/analysis/metrics.json` and were re-verified during the
  2026-11-29 audit (composition, majority 20/80 vector, sha256 pin).
- Sources: every number traces to a committed JSON in the three bundles; the
  recomputation script asserted agreement before rendering (verdict
  compositions, majority vectors, McNemar 2×2 and exact p, κ, latency,
  tool shares, category counts).
