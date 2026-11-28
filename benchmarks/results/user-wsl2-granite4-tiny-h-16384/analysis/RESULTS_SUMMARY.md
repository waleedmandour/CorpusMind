# RESULTS_SUMMARY — user-run Tier B co-primary arm: granite4:tiny-h @16384 (WSL2), three repetitions

**Scope.** Faithful analysis of the committed artifacts under
`benchmarks/results/user-wsl2-granite4-tiny-h-16384/` (12 shards = 3 reps × 20 disjoint
questions, union G-001..G-080 per rep; 2 rescue records; 5-question probe; gate-3 probe
(G-076); logs; gate evidence). Every verdict below was produced by the **repo scorer**
(`engine/eval/score.py` at the frozen commit `5a5e43fa`, gold sha256 `480f5230…`) on the
per-rep **merged** shards, following the `scripts/validate_user_run.py` protocol
(gold-hash check, disjointness/union check, merge, repo score, independent re-score
cross-check, CI flip comparison). The validator's structural gate: **STRUCTURAL: PASS**
(the validator's independent-rescore cross-check needed a one-line gold-list fix,
disclosed in `evidence/validator_patch.diff` with its log; the official scorer path is
untouched and the repo scorer reproduces every committed verdict exactly — 80/80 per
rep and 80/80 scored probe rows, `metrics.json → reproduce_rescore`).

**Run identity.** Ollama 0.40.13, `OLLAMA_CONTEXT_LENGTH=16384`, engine v2.0.2 at
`5a5e43fa` (frozen), CPU-only WSL2 (same machine and compute mode as the committed
`qwen2.5:7b` and `llama3.1:8b` comparators), per-question deadline 900 s,
`--rate-retries 4`, three reps × four shards of 20, model warmed per rep. Gates 1–5 all
PASS 2026-11-28 (`evidence/notes.txt`; digest `566b725534ea` == published tag hash at
gate 1); arm choice (co-primary Arm B of the granite arms plan v1, fixed serial order
granite3.3:8b → granite4:tiny-h) written before the first full repetition. **Arm A
(`granite3.3:8b`) terminated at gate 2 with its evidence pack and no measurement**
(0 tool calls in the 3-request tool-path micro-probe; its evidence is committed under
`user-wsl2-granite3.3-8b-16384/`; plan §5 declares no fallback and no substitution).
Truncation gate over the run server segments: 0 matches on both patterns per rep
(`evidence/truncation_gate.txt`; the gate-4 self-test at ctx=2048 fired once and is
archived separately). r1 2026-11-28T14:05Z, r2 15:51Z, r3 17:30Z. Provenance pins
(`plan_sha256.txt`, `plan_commits.txt`) record plan sha256 `1bf8a7f3…` at commit
`10cd145` (2026-11-27), both verified against the committed plan file.

## 1. Headline: PASS rate (repo scorer, as-run)

| repetition | PASS | n | rate | Wilson 95% CI |
|---|---|---|---|---|
| rep 1 | 28 | 80 | 35.0% | [25.4, 45.9] |
| rep 2 | 23 | 80 | 28.7% | [20.0, 39.5] |
| rep 3 | 22 | 80 | 27.5% | [18.9, 38.1] |
| **majority (PASS in ≥2 of 3)** | **24** | **80** | **30.0%** | **[21.1, 40.8]** |

Verdict composition (as-run, questions per rep of 80):

| repetition | PASS | MISSING_NUMBER | HALLUCINATED | TRAP_FAILURE | NO_ANSWER |
|---|---|---|---|---|---|
| rep 1 | 28 | 14 | 27 | 11 | 0 |
| rep 2 | 23 | 9 | 36 | 11 | 1 |
| rep 3 | 22 | 12 | 34 | 11 | 1 |

The composition is HALLUCINATED-dominated like the qwen2.5:7b arm (34/35/31 there,
27/36/34 here), with MISSING_NUMBER
14/9/12 and a TRAP_FAILURE tail of
11/11/11 (10–11 on 7b, 11–14 on llama). HALLUCINATED share of
attempts: 33.8% / 45.0% / 42.5% (mean 40.4% vs qwen 41.7%,
llama 30.4%); per the H-H rule (§8) the separation criterion is **not met** against
either comparator despite the small mean-share difference vs qwen.

## 2. Confirmatory test: exact McNemar vs the pinned qwen2.5:7b majority vector

Per granite arms plan v1 §4 (test 2) the confirmatory test pairs this arm's majority
vector against the pinned `qwen7b_majority_vector.json` (sha256 verified `f36a02ec…`
before computation; qwen per-rep PASS 21/21/23, majority 20/80).

| | qwen not-PASS | qwen PASS | total |
|---|---|---|---|
| **granite4 PASS** | 14 (b) | 10 | 24 |
| **granite4 not-PASS** | 46 | 10 (c) | 56 |
| total | 70 | 20 | 80 |

- **b = 14** — granite4-majority PASS only: G-002, G-007, G-013, G-029, G-030, G-033, G-047, G-051, G-056, G-058, G-060, G-066, G-072, G-075
- **c = 10** — qwen-majority PASS only: G-016, G-017, G-020, G-021, G-022, G-040, G-042, G-045, G-076, G-078

Exact two-sided McNemar: **p = 0.5413** (raw). Multiplicity: the declared
family is extended from five to eight tests; with Arm A gated out at zero measurement,
the plan's conditional rule (§4(c), fixed before measurement) shrinks m by one, so
executed tests are Holm-adjusted jointly at m = 7: ctx×3b 0.0026 → **0.0180**; this test → **1.00**
(m = 6 sensitivity, counting only executable tests: ctx×3b 0.0155, this test 1.00 —
conclusions identical). The disclosure trail of plan §4(a) applies verbatim: the 3b
context contrast, published at m = 4 as 0.0103 and re-reported at m = 5 as 0.0129,
re-reports at the plan's m = 8 as 0.0206 and here at m = 7 as 0.0180 — significant at
α = 0.05 under every pre-registered reading; no post-hoc contrast enters the family.
Plan §4 tests 1 and 3 (Arm A × qwen; Arm A × Arm B) are **not executed** — Arm A
produced no measurement — per the plan's own collapse rule.

**Reading.** 24/80 vs 20/80 majority PASS, discordants split 14/10 — no
detectable difference at n = 80. Per plan §4 this is "no detectable difference", never
evidence of equivalence; the arm's principal yield is descriptive (§8).

## 3. Repetition stability

| statistic | value |
|---|---|
| exact five-class verdict agreement r1–r2 / r1–r3 / r2–r3 | 75.0% / 72.5% / 78.8% |
| PASS / not-PASS agreement | 83.8% / 85.0% / 88.8% |
| Cohen's κ (binary PASS) | 0.6275 / 0.6532 / 0.7218 |
| PASS in all 3 reps | 16 |
| PASS in ≥1 of 3 | 33 |
| never PASS | 56 |

The 16 three-rep PASS questions: G-001, G-002, G-007, G-013, G-033, G-039, G-047, G-053, G-054, G-055, G-056, G-057, G-058, G-066, G-070, G-071.
8 of them are also in the qwen 7b stable core (G-001, G-039, G-053, G-054, G-055, G-057, G-070, G-071);
7 are in the llama stable core (G-001, G-039, G-053, G-054, G-055, G-056, G-057); the
remaining 7 (G-002, G-007, G-013, G-033, G-047, G-058, G-066) are
granite-only stable passes. Stability is lower than on the committed arms (llama κ
0.75–0.83, qwen majority vector κ 0.80 vs llama per-rep vectors) — the hybrid MoE arm
fluctuates more between repetitions at the same protocol.

Harness `grounded` flag (answer carries tool evidence): 79/80, 78/80, 78/80.

## 4. Rescue application (pre-registered rule, plan §3)

G-063 (Arabic dialect identification) ended in HTTP 502 tool-call request failures in
reps 2 and 3 (walls 1134.0 s and 1134.5 s); reps 1 answered it. One rescue per
errored record, per plan:

| rep | rescue outcome | verdict of the clean re-run |
|---|---|---|
| rep 2 | **SUCCEEDED** — clean re-run with tools (`rescues/g4t_16k_r2_rescue_G-063.json`) | MISSING_NUMBER |
| rep 3 | **SUCCEEDED** — clean re-run with tools (`rescues/g4t_16k_r3_rescue_G-063.json`) | MISSING_NUMBER |

Both attempts are kept in `rescues/`; no timeout was changed. Per plan §3 the clean
re-runs "replace the errored record in the merge": the **rescue-applied variants** are
committed as `merged/g4t_16k_r{2,3}_rescue_applied.scored.json`. The repo scorer marks
the rescued answer **MISSING_NUMBER** in both reps (it quotes the dialect-ID tool's
confidence numbers but not every gold number), so the PASS counts are **unchanged**
(23 rep 2, 22 rep 3) and NO_ANSWER drops 1 → 0 (MISSING_NUMBER 9 → 10 rep 2, 12 → 13
rep 3). The as-run NO_ANSWER remains the verdict of record in the merged files; the
majority vector and the confirmatory test are identical under both readings because
G-063 is not-PASS either way.

## 5. NO_ANSWER inventory (2 records across 240 attempts, both HTTP 502)

| question | rep | wall s | outcome |
|---|---|---|---|
| G-063 | rep 2 | 1134.0 | rescued → MISSING_NUMBER (availability recovered, not correctness) |
| G-063 | rep 3 | 1134.5 | rescued → MISSING_NUMBER (availability recovered, not correctness) |

Both reps missed G-063 on the same transport signature (`Model call failed: [ollama]
tool-call request failed`); rep 1 answered it in 60.5 s, so the item is well inside the
deadline when the server keeps up. This is a different, model-dependent miss set from
the committed arms (qwen: G-032/G-077; llama: G-059) — the plan §7 protocol×speed
disclosure applies verbatim.

## 6. Latency and tool behaviour

| rep | answered | wall median | wall mean | wall p95 | wall max | ≥180 s |
|---|---|---|---|---|---|---|
| rep 1 | 80 | 57.2 s | 60.4 s | 81.1 s | 224.6 s | 1 |
| rep 2 | 79 | 56.8 s | 62.3 s | 110.9 s | 220.0 s | 1 |
| rep 3 | 79 | 54.6 s | 58.4 s | 95.7 s | 304.5 s | 1 |

Wall-clock medians 57.2 / 56.8 / 54.6 s — roughly a third of the
llama3.1:8b arm's 191–202 s on the same machine and protocol, consistent with the 1B-active hybrid MoE
serving footprint (plan §2's wall-time projection). Failed tool rounds:
8 / 8 / 9 across reps; mean tool calls per answered question
0.988 / 0.987 / 1.0; zero-tool questions: G-027 / G-027, G-063 / G-027, G-063 (G-027 is a
non-trap item; no trap was answered without a tool call in any rep).

## 7. Category profile (repo scorer, as-run)

| category | n | rep 1 | rep 2 | rep 3 |
|---|---|---|---|---|
| arabic_tools | 4 | 2 | 1 | 1 |
| collocation | 6 | 3 | 3 | 2 |
| corpus_stats | 5 | 2 | 3 | 2 |
| cql | 6 | 2 | 2 | 1 |
| discourse | 3 | 0 | 0 | 0 |
| dispersion | 7 | 2 | 0 | 0 |
| diversity | 7 | 0 | 1 | 1 |
| keyness | 10 | 3 | 3 | 2 |
| kwic | 7 | 1 | 0 | 1 |
| ngrams | 4 | 1 | 1 | 1 |
| pos_grammar | 3 | 3 | 2 | 3 |
| register | 5 | 2 | 2 | 2 |
| sentiment | 5 | 5 | 5 | 5 |
| trap | 8 | 2 | 0 | 1 |

Stable strengths: sentiment 5/5, 5/5, 5/5 across reps; pos_grammar
3/3, 2/3, 3/3; corpus_stats 2/5, 3/5, 2/5. The trap category is
not a flat zero here: 2/8, 0/8, 1/8 honest-trap passes (the committed 7b arm
passes 2/8 in every rep), while dispersion 2/7, 0/7, 0/7 and kwic
1/7, 0/7, 1/7 are near-zero with rare rep-1/rep-3 passes, and
discourse is the only flat zero (0/3 in every rep). Arabic tool items stay low
(2/4, 1/4, 1/4). Per-language PASS: en
22/65, 17/65, 17/65; ar 6/15, 6/15, 5/15.

## 8. Pre-registered H-H separation rule (plan §1) — all four cells, none omitted

| X (tested arm) | C (comparator) | X per-rep HALLUCINATED | C per-rep HALLUCINATED | max X vs min C | H-H |
|---|---|---|---|---|---|
| granite3.3:8b (Arm A) | qwen2.5:7b | — no measurement (gate-2 termination) | 34/35/31 | — | NOT ASSESSABLE |
| granite3.3:8b (Arm A) | llama3.1:8b | — no measurement (gate-2 termination) | 23/26/24 | — | NOT ASSESSABLE |
| granite4:tiny-h (Arm B) | qwen2.5:7b | 27/36/34 | 34/35/31 | 36 vs 31 | **NOT MET** |
| granite4:tiny-h (Arm B) | llama3.1:8b | 27/36/34 | 23/26/24 | 36 vs 23 | **NOT MET** |

Arm-level summary: **not met** (the only assessable arm, B, is not met against either
comparator). Point differences in three-repetition mean shares (X − C, percentage
points of 80 attempts; descriptive, plan §1 requires them even when not met):

| contrast | ΔPASS | ΔHALLUCINATED | ΔOTHER (all remaining classes) |
|---|---|---|---|
| B − qwen | +3.33 | -1.25 | -2.08 |
| B − llama | +6.25 | +10.0 | -16.25 |

The freed-mass reading is not computed — H-H is not met for any (X, C) pair, so no
freed-mass reading applies (plan §1). Mean shares: granite4 PASS 30.4% / HALLUCINATED
40.4%; qwen PASS 27.1% / HALLUCINATED 41.7%; llama PASS 24.2% / HALLUCINATED 30.4%.

Scope caveat (plan §1, quoted verbatim in the abstract per §8):

> IBM's declared RAG + LoRA anti-hallucination stack is an inference-time adapter layer around the models, not part of the served weights. The artifacts this plan tests are the stock Ollama-library builds. A low HALLUCINATED share cannot be attributed to the RAG/LoRA adapters; a share at or above the comparators' does not refute IBM's claim.

## 9. Cross-checks and disclosures

- **Reproduce rescore**: the repo scorer re-run in the analysis environment reproduces
  every committed verdict exactly (80/80 per rep, 80/80 scored probe rows,
  `metrics.json → reproduce_rescore`).
- **Validator**: `scripts/validate_user_run.py` from a fresh clone at origin/main →
  STRUCTURAL: PASS (log in `evidence/validator_log.txt`; the one-line gold-list fix in
  the validator's independent cross-check is disclosed in `evidence/validator_patch.diff`;
  the official scorer and the frozen protocol are untouched).
- **Truncation gate**: 0 matches on both patterns (`truncated = 1`, `truncating input
  prompt`) across all run server segments; no question flagged `truncation_affected`;
  the §5 gate-4 consequence rules (i)–(vii) are all vacuous here. The gate-4 self-test
  (ctx=2048 throwaway server) fired once and is archived (`evidence/selftest_server.log`).
- **Turn-1 tokenizer record (descriptive)**: system 1,373 + user 17 + tools schema 3,943
  = 5,333 tokens with `ibm-granite/granite-4.0-h-tiny` (qwen precedent ~5,221) —
  `evidence/notes.txt`; the truncation gate, not this count, is the protocol check.
- **Provenance pins**: plan sha256 `1bf8a7f3…` (`evidence/plan_sha256.txt`) and plan
  commit `10cd145` (`evidence/plan_commits.txt`) verified against the committed plan
  file; engine commit-under-test `5a5e43fa` byte-identical on main for `score.py`, the
  gold and the question bank.
- **Rescues**: 2 rescue records (G-063, reps 2–3), both clean, applied only in the
  separately-committed rescue-applied variants; as-run verdicts of record unchanged.
- **Cross-arm agreement (descriptive)**: majority-vector binary agreement vs qwen 56/80
  (κ 0.25), vs llama 53/80 (κ 0.15); per-repetition values in
  `stats_descriptive_ci_contrasts.json`.
- **Wall-time note**: the three reps ran 11:55–17:30Z on 2026-11-28 serially after Arm
  A's gate-out the same morning; machine drift over days (plan §7) is disclosed, not
  adjusted for.

## 10. Reproduce

# from a clone of github.com/waleedmandour/CorpusMind:
# cd engine && python3 -m eval.score ../benchmarks/results/user-wsl2-granite4-tiny-h-16384/merged/g4t_16k_r1_merged.json
#   (repeat for r2, r3, probe_merged; expected: identical verdicts, rc=0)
# python3 scripts/validate_user_run.py --data-dir benchmarks/results/user-wsl2-granite4-tiny-h-16384
# expected: STRUCTURAL: PASS (merged + scored files land in the folder's merged/)
