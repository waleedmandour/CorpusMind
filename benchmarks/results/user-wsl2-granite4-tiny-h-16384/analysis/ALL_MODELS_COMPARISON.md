# ALL_MODELS_COMPARISON — every LM artifact in the grounding campaign, one faithful layer

**Scope.** This document extends `CROSS_MODEL_COMPARISON.md` (the pre-registered
granite-arms comparison vs the two committed Tier-B comparators) to **every
language model the campaign has touched**, as committed on main. It is a
descriptive, reviewer-facing inventory and comparison layer; it does not extend
the pre-registered confirmatory family (granite arms plan v1 §4: no post-hoc
contrast enters the Holm family). All numbers are script-recomputed from the
committed artifacts (`all_models_extract.py` logic; 76 assertions passed) and
shipped as `all_models_summary_table.csv`, `all_models_verdict_matrix.csv`,
`all_models_category_means_16384.csv`, and figures `fig13`–`fig17`
(captions in `FIGURE_CAPTIONS_ALL_MODELS.md`).

Base state: repo scorer verdicts of record, frozen gold `480f5230…`, bank
`b521cbb1…` (80 questions G-001..G-080), engine `5a5e43fa`-lineage (v2.0.2;
the CI freeze rows measured at `ee42bfa`, engine-identical except version
constants/typing).

## 1. The complete model inventory ("found ALL")

| # | Model artifact | Params / arch | What the repo contains | Status |
|---|---|---|---|---|
| 1 | `qwen2.5:7b` | 7.6B dense | Tier-B user run @16384, 3 reps × 80 + analysis bundle (committed earlier) | **measured (primary comparator)** |
| 2 | `llama3.1:8b` | 8B dense | Tier-B user run @16384, 3 reps × 80 (gemma4-plan fallback arm) + analysis bundle | **measured** |
| 3 | `granite4:tiny-h` | 7B total / ~1B active, Mamba-2 hybrid MoE | Tier-B user run @16384, 3 reps × 80 (granite-plan Arm B) + analysis bundle | **measured** |
| 4 | `granite3.3:8b` | 8B dense | granite-plan Arm A: gate-2 evidence pack (probe0, 3 engine requests) | **gate-out — zero measurement** |
| 5 | `gemma4:e4b` | ~4B effective MoE (E4B) | gemma4-plan primary arm: gate evidence pack + gate-5 5-question probe slice (scored) | **gate-out — zero bank measurement** |
| 6 | `qwen2.5:3b` | 3B dense | CI: @4k freeze triple ×3, @4k pinned control, @4k pre-pin confirm, @16384 ×1 | **measured (CI rows; @4k = TRUNCATED-CONTEXT)** |
| 7 | `qwen2.5:1.5b` | 1.5B dense | CI: @4k freeze triple ×3, @16384 ×1 | **measured (CI rows; @4k = TRUNCATED-CONTEXT)** |
| 8 | `gemini-3.8-flash` | cloud | free-tier drip crawl + probe runs; committed slice verdicts for 5 of 80 ids | **pending reference row (5/80 banked)** |
| — | `qwen2.5:7b` CI probe | — | run 41206910830, 5 questions only, scored offline (diagnostic; 4k-truncated) | **diagnostic slice, not a row** |

## 2. All measured full-bank rows (80 questions each)

Tier-B user runs (WSL2 Ubuntu 24.04, CPU-only, Ollama 0.40.13 pinned,
`OLLAMA_CONTEXT_LENGTH=16384`, chat deadline 900 s, engine tag `5a5e43fa`,
3 repetitions, majority vote = PASS in ≥2 of 3):

| arm | PASS r1/r2/r3 | majority (Wilson 95% CI) | HALLUC. r1/r2/r3 | MN r1/r2/r3 | TF r1/r2/r3 | NO_ANS | median wall s |
|---|---|---|---|---|---|---|---|
| qwen2.5:7b | 21/21/23 | **20 = 25.0%** [16.8, 35.5] | 34/35/31 | 13/11/11 | 10/10/11 | 9 | 174.8 / 171.8 / 172.1 |
| llama3.1:8b | 18/21/19 | **19 = 23.75%** [15.8, 34.1] | 23/26/24 | 25/22/22 | 13/11/14 | 2 | 199.0 / 191.3 / 201.8 |
| granite4:tiny-h | 28/23/22 | **24 = 30.0%** [21.1, 40.8] | 27/36/34 | 14/9/12 | 11/11/11 | 2 | 57.2 / 56.8 / 54.6 |

CI rows (ubuntu-latest shared runners, CPU-only, Ollama 0.40.13 pinned in the F8
arms, workflow-default chat deadline **300 s**, single runs, n = 1; the @4096
rows ran under the Ollama 4k server-default context and carry the **F7
truncation confound** — read as context sensitivity, never as capability):

| row | ctx | PASS (Wilson 95% CI) | HALLUC. | MN | TF | NO_ANS | wall mean s |
|---|---|---|---|---|---|---|---|
| qwen2.5:3b @16384 (run 41306203484) | 16384 | **18 = 22.5%** [14.7, 32.8] | 31 | 18 | 13 | 0 | 139.4 |
| qwen2.5:1.5b @16384 (run 41306208341) | 16384 | **15 = 18.75%** [11.7, 28.7] | 30 | 21 | 14 | 0 | 72.4 |
| qwen2.5:3b @4k pinned control (41306198564) | 4096 | 4 = 5.0% [2.0, 12.2] | 29 | 33 | 14 | 0 | 61.8 |
| qwen2.5:3b @4k pre-pin confirm (41296669898) | 4096 | 4 = 5.0% [2.0, 12.2] | 26 | 37 | 13 | 0 | 44.4 |
| qwen2.5:1.5b @4k freeze ×3 | 4096 | 13 / 12 / 12 | 39/44/43 | 14/11/12 | 14/13/13 | 0 | — |
| qwen2.5:3b @4k freeze ×3 | 4096 | 6 / 6 / 5 | 23/24/30 | 37/36/31 | 14/14/14 | 0 | — |

Verdict-count definitions match across all rows (repo scorer, per-question
verdict of record). The CI reports additionally compute a *flag-level*
`hallucination_rate` (any quoted number absent from tool output regardless of
final verdict), which exceeds the verdict-level H count (3b @16384: 41 flagged
vs 31 verdict-HALLUCINATED); the flag-level definition is not used in this
table.

**No McNemar test is computed across tiers.** The user arms and CI arms differ
in runner, deadline (900 vs 300 s), and (for @4k rows) effective context; a
paired test would measure the protocol, not the model. The only confirmatory
test of the campaign remains granite4:tiny-h vs the pinned qwen2.5:7b vector
(exact McNemar b = 14, c = 10, raw p = 0.5413, Holm m = 7 adjusted p = 1.00;
"no detectable difference at n = 80", never evidence of equivalence). The
pre-registered 3b context contrast re-reports jointly at m = 8 as
0.00258 × 8 = **0.0206** — significant at α = 0.05 under every pre-registered
reading (m = 4, 5, 8).

## 3. Cross-machine agreement at 16384 (descriptive)

Raw binary agreement between each CI single-run vector and the user-arm
majority vectors is high simply because both sides pass few questions; Cohen's
κ shows the *specific* items passed barely overlap beyond chance:

| CI vector | vs qwen2.5:7b majority | vs llama3.1:8b majority | vs granite4:tiny-h majority |
|---|---|---|---|
| qwen2.5:3b @16384 | 62/80 (κ = 0.073) | 61/80 (κ = 0.062) | 62/80 (κ = 0.088) |
| qwen2.5:1.5b @16384 | 65/80 (κ = 0.082) | 60/80 (κ = 0.045) | 65/80 (κ = 0.099) |

Reading: item-level agreement is chance-level across machine tiers — small
models pass a largely different subset of the bank than the 8B-class arms
(descriptive; different deadline and runner, n = 1).

## 4. The pre-registered H-H separation rule (unchanged by the new layer)

H-H is defined by the granite arms plan v1 §1 **only** for the granite arms vs
the two committed comparators; the CI arms and the cloud row are not part of it.

| X (tested) | C (comparator) | X per-rep H | C per-rep H | max X vs min C | H-H |
|---|---|---|---|---|---|
| granite3.3:8b (Arm A) | qwen2.5:7b | — no measurement | 34/35/31 | — | NOT ASSESSABLE |
| granite3.3:8b (Arm A) | llama3.1:8b | — no measurement | 23/26/24 | — | NOT ASSESSABLE |
| granite4:tiny-h (Arm B) | qwen2.5:7b | 27/36/34 | 34/35/31 | 36 vs 31 | **NOT MET** |
| granite4:tiny-h (Arm B) | llama3.1:8b | 27/36/34 | 23/26/24 | 36 vs 23 | **NOT MET** |

## 5. Gate-out evidence packs (what "not measured" means)

- **granite3.3:8b (Arm A).** `probe0_granite3.3-8b.json`: 3 engine requests on
  the `/v1` tool path — **tool calls 0/0/0**, walls 22.7/21.0/48.5 s, completion
  tokens 85/98/223, reasoning chars 0/0/0; the diagnostic
  `reasoning_effort=none` variant also 0/3. Gate criteria: tool-call-in-≥2-of-3
  FAIL (the only failing criterion), median wall PASS, completion tokens PASS,
  no-reasoning-text PASS → arm terminated per plan §5, no fallback, no
  substitution. Zero bank questions asked.
- **gemma4:e4b (gemma4-plan primary arm).** Declared termination (evidence
  `notes.txt`): gate 2 FAIL — reasoning text 3/3 on the pinned no-thinking
  tool-round path; the frozen engine sends no thinking control on `/v1`
  compat. Zero measurement data (0/12 shards). The eventual gate-5 5-question
  slice (G-001..G-005, scored: G-002 PASS, G-001/G-003 MISSING_NUMBER, G-004
  TRAP_FAILURE, G-005 HALLUCINATED) is diagnostic only and predates the
  declaration; it is not a bank row.
- **gemini-3.8-flash (cloud reference row).** Not a gate-out: infrastructure.
  Committed slice verdicts: G-001 PASS (inside the quota-invalid full attempt
  run 41055467044 — G-001 answered, then 79× HTTP 429; §5 flags this bank as
  UNVERIFIED at report time), G-002 PASS (run 41120607735, the only
  post-freeze-lineage scored slice), G-040 PASS and G-073 PASS (probe run
  41051082943; scored under the PRE-freeze gold, disclosed), G-004
  TRAP_FAILURE (honest no-tool trap fail, both probe runs). Oct-30 off-spec
  probes (flash-lite, pro) and slice-1: 0 clean answers. The free-tier quota
  model (20 requests/day) cannot carry the ~206 upstream calls the bank needs;
  the row remains IN PROGRESS by design and is excluded from every capability
  ranking here.
- **qwen2.5:7b CI probe (run 41206910830).** 5 questions only, 4k-truncated
  (F7): G-001/G-002 MISSING_NUMBER, G-003/G-005 HALLUCINATED, G-004
  TRAP_FAILURE — 0/5. Diagnostic; the same model's committed Tier-B row at
  16384 (above) supersedes it.

## 6. Category profile at 16384 (fig17, `all_models_category_means_16384.csv`)

Shared strength: **sentiment** (0.80 / 1.00 / 1.00 user arms; 0.60 / 0.80 CI
arms) and **pos_grammar** (0.67 / 0.00 / 0.89; 0.67 / 0.67) — the two
smallest-answer-space task families are the most model-robust. Family-specific
fingerprints: **dispersion** qwen 0.57 / llama 0.76 vs granite4 0.10 and the
CI arms 0.14/0.14; **kwic** qwen-only (0.52 vs ≤0.14 elsewhere); **discourse**
llama 0.67 (+ CI 3b 0.33); **register** granite4 0.40; **collocation** granite4
0.44; **corpus_stats** granite4 0.47 / CI 3b 0.40. Near-universal failures:
**cql** (≤0.28), **diversity** (≤0.14), **arabic_tools** (≤0.33). Trap honesty
(trap category, n=8): qwen 0.25, llama 0.25, granite4 0.13, CI 3b 0.12, 1.5b
0.00 — declining correctly on no-tool traps is weak everywhere and weakest in
the small arms.

## 7. Reading notes for reviewers (audit trail)

- Every number above traces to a committed JSON; the extraction script asserted
  76 checks (composition sums, majority counts, McNemar b/c/p, CI verdict
  counts vs their reports' summaries, freeze-triple PASS counts vs
  BENCHMARK_REPORT §4/F8, probe slices, gemini slice verdicts) before rendering.
- The pre-registered family is untouched; the CI/cloud/gate-out layers are
  additive, descriptive, and labeled with their confounds (runner, deadline,
  truncation, quota, gold lineage).
- The per-question verdict matrix (`all_models_verdict_matrix.csv`) carries all
  13 measured vectors plus the three diagnostic slices for reviewer-side
  re-analysis.

## 8. Corpus-linguistics reading (all measured arms)

The bank operationalizes the standard corpus-linguistic toolkit as tool calls:
concordancing (kwic), collocation (association measures), keyness, dispersion
and range, n-grams, CQL queries, POS/grammar patterns, sentiment lookup,
register, diversity indices, corpus descriptive statistics, Arabic-specific
tools, plus no-tool and zero-match traps. Read against that instrument:

1. **The evidentiality gap, not fluency, is the failure mode.** At 16384 the
   modal failure class is HALLUCINATED on four of five measured arms
   (qwen 33.3, granite4 32.3, CI 3b 31, CI 1.5b 30 of 80 per run; llama
   splits 24.3 H / 23.0 MN). The models emit invented statistics in the
   correct *reporting register* — integers, rates, decimals, the discourse
   format of a results section — without the citation chain. They have
   internalized the genre conventions of corpus reporting but not its
   evidential discipline: fluency outruns fidelity.
2. **Task-family difficulty is an instrument finding.** Closed-lookup families
   survive everywhere (sentiment 0.60–1.00, pos_grammar 0.00–0.89), while the
   compose-and-derive families fail everywhere (cql ≤ 0.28, diversity ≤ 0.14,
   arabic_tools ≤ 0.33). The more a task requires *formulating* a query or
   *deriving* a statistic rather than *reading one off* a tool result, the
   more the LM layer collapses — across families and sizes. For CorpusMind
   this locates the safe division of labour: the model interprets tool
   outputs; the engine formulates queries and computes statistics.
3. **Abstention vs fabrication is a model property, not a size property.**
   llama shifts failure mass to MISSING_NUMBER (visible, recoverable); qwen
   and granite4 fabricate; the 1.5b arm at 16384 fabricates at nearly
   qwen-level share (30/80) at a quarter of the parameters. MISSING_NUMBER is
   an uninformative query; HALLUCINATED is a false statistic that silently
   corrupts a linguistic interpretation — the second is strictly worse for a
   citable workflow.
4. **Context visibility dominates model choice.** The only statistically
   significant contrast in the campaign is the pre-registered 3b 4k→16384
   sign test (17 gains / 3 losses, raw p = 0.0026, Holm m = 8 = 0.0206):
   pass 5.0% → 22.5% and per-attempt accuracy 10.0% → 30.5% when tool
   schemas become fully visible; the 4k rows also invert the 1.5b/3b
   ordering. What binds grounding is whether the model can see its tool
   schemas and returned frequency tables — an interface property the product
   controls (`num_ctx`), not a parametric property of the model.
5. **Category fingerprints are model-specific affordances.** dispersion
   (qwen 0.57 / llama 0.76 vs granite4 0.10, CI arms 0.14), kwic (qwen-only,
   0.52), discourse (llama 0.67), register / collocation / corpus_stats
   (granite4 0.40 / 0.44 / 0.47). No arm is uniformly strong: "which
   linguistic tasks can this assistant interpret reliably" is a
   family-specific question, and per-family reliability is the honest way to
   present assistant capabilities to linguists.
6. **Two of six families cannot operate the instrument at all.** gemma4:e4b
   (thinking text on the frozen tool-round path) and granite3.3:8b (zero
   tool calls in 3/3 probe requests) terminate at the gates: the bank's
   floor task is participating in the tool protocol itself. Gate outcomes
   are interface-competence results, disclosed as protocol outcomes and kept
   out of every capability ranking.
7. **The cloud reference row is an infrastructure block, not a capability
   one.** gemini-3.8-flash's five banked slices score 3–4 PASS (G-002, G-040,
   G-073, plus the caveat-flagged G-001) including a correct no-tool trap
   decline (G-073) — consistent with a stronger hosted model — but the
   20-requests/day free tier cannot carry the ~206 upstream calls the bank
   needs. The local-first, free-resource design constraint of CorpusMind is
   exactly why the local arms remain the paper's evidence.

**Implication for CorpusMind's two LM roles.** (a) *Interpreting statistical
results*: the benchmark measures a harder task than the product role (agentic
retrieval + reporting vs interpreting a table already in context), and the
context-visibility effect suggests the product role is the *more* favourable
setting — but the arms that fabricate during retrieval embellish during
interpretation too, so the quote-guard discipline (numbers constrained to the
tool payload, raw table displayed beside the interpretation) is what makes
role (a) citable. (b) *Framework-grounded qualitative analysis*: no row here
measures framework adherence; the fabrication profile does not transfer
directly, because the risk shifts from invented numbers to construct
misattribution and fabricated "corpus evidence" inside qualitative write-ups.
A separately pre-specified qualitative-framework probe is the honest next
measurement before trusting any arm in role (b). On the present evidence the
practical ordering for the product is: granite4:tiny-h for fast interactive
interpretation (best point estimate, ~3× faster, least repetition-stable, κ
0.63–0.72), llama3.1:8b where a missing statistic is preferable to a false
one, qwen2.5:7b only under strict numeric-citation enforcement, the small
qwens for classroom demonstration at num_ctx ≥ 16384 only, gemma4:e4b and
granite3.3:8b re-testable only after an engine tool-path fix (new
pre-specified arms), and hosted models as a non-local reference.
