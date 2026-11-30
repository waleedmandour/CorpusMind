# Errata — all-models briefing (fix-forward sheet for Phase B)

**Written 30 November 2026 from the committed artifacts.** **Applies to (fix
forward — never edit these files in place):**
`benchmarks/results/user-wsl2-granite4-tiny-h-16384/analysis/ALL_MODELS_COMPARISON.md`,
`.../CROSS_MODEL_COMPARISON.md`, `.../RESULTS_SUMMARY.md`, and any re-issued
all-models briefing.

**Purpose:** every challenged statement from the earlier all-models briefing,
with its status, corrected wording, and evidence. Applied as a **new docs PR**
(fix forward) after the Phase B language check; never edit merged files in
place. Provenance tags: **[V]** re-verified 2026-11-30 from committed
artifacts; **[R]** lives in the committed analysis bundle's asserted checks
(recompute from those files at cite time); **[X]** adopted from the external
review (verify at cite time, e.g., dashboard values).

## Sensitivity re-check (30 November 2026 — exploratory, read-only)

A read-only diagnostic re-scored every committed shard answer with the scorer
of record and reproduced the as-run counts exactly (qwen2.5:7b **34 / 35 / 31**,
llama3.1:8b **23 / 26 / 24**, granite4:tiny-h **27 / 36 / 34**). It then
re-read the flagged numbers under two exclusion rules — **no-echo** (drop
flagged numbers that are parameter echoes: a number in the question text, in
the model's own tool-call arguments, or a numbered-list marker) and
**no-echo/live** (additionally drop numbers that appear in the live tool
output the model actually received; a lower bound, because evidence snippets
are cut at 500 characters):

| reading | qwen2.5:7b | llama3.1:8b | granite4:tiny-h | H-H rule (max X < min C) |
|---|---|---|---|---|
| as-run | 34 / 35 / 31 | 23 / 26 / 24 | 27 / 36 / 34 | not met vs both comparators |
| no-echo | 23 / 25 / 22 | 19 / 22 / 22 | 17 / 26 / 25 | not met vs both comparators |
| no-echo/live | 12 / 16 / 10 | 18 / 20 / 20 | 14 / 22 / 20 | not met vs both comparators |

(echo-only answers — every flagged number an echo — 30 / 10 / 29 of the
flagged totals.) Row 2's corrected conclusion is therefore **robust to the
parameter-echo objection**: no reading separates granite4:tiny-h from either
comparator. This is a labelled sensitivity reading; it does not change any
verdict of record.

## Order rule (fixes "missing first")

The corrected briefing leads with, in this order:
1. The **H-H verdict table** — all four (arm, comparator) evaluations, each
   met / partly met / not met under the separation rule, with the freed-mass
   reading where met, plus granite3.3:8b shown as a **protocol gate-out, not
   an evaluation**.
2. The **confirmatory test table** — exact McNemar b/c discordant counts, raw
   and Holm-adjusted p-values, family size m = 8 [R].
3. Only then the interpretive layer, worded per the rows below.

## Row-by-row

| # | Original claim | Status | Corrected statement | Evidence |
|---|---|---|---|---|
| 1 | "qwen2.5:7b HALLUCINATED 30–33 of 80 per run" | WRONG — retract | qwen2.5:7b per-repetition HALLUCINATED: **34 / 35 / 31** (min 31). The "met vs qwen" separation line stays worst-round ≤ 30. | [V] committed summary table + granite plan v1 |
| 2 | (implicit) granite4's standing vs comparators | complete it | llama 23 / 26 / 24 (min 23; "met vs llama" needs ≤ 22). granite4:tiny-h 27 / 36 / 34 (worst 36) → **not met against either comparator**. granite3.3:8b: gate-2 termination, **no measurement — protocol gate-out, never an evaluation**. | [V] same table; gate-2 evidence pack |
| 3 | "learned the genre conventions", "correct reporting register" | RETRACT mechanism | The scorer measures numbers that do not appear in the tool output. It measures no citation chains and no register. Any mechanism sentence is a **hypothesis**, labelled as such. | [V] scorer definition |
| 4 | task-family difficulty ordering | EXPLORATORY ONLY | Report n and a Wilson 95% CI per family (a family of 5 with 3 passes = 23%–88% [V]). "Compose-and-derive vs read-off" was **not pre-specified** → hypothesis. | [V] Wilson computation |
| 5 | "a model property, not a size property" | RETRACT — too strong | Only llama3.1:8b behaved differently. Family, tool-call format, sampling and vendor recipe are confounded with model identity in this design. Corrected form: "**llama3.1:8b behaved differently under this protocol**." | [X] (follows from design) |
| 6 | "context dominates model choice" | RETRACT — overreach, contradicts row 3 | "Context is **necessary, not dominant**": the only Holm-surviving contrast is within qwen2.5:3b (16k vs 4k; Holm-adj. p = 0.0206 [R]); qwen2.5:1.5b showed no detectable change (9 gains / 5 losses, p = 0.424 [R]); granite4's truncation count was 0 at 16k yet hallucination persisted [V: truncation gate evidence]. | [R]+[V] |
| 7 | "best point estimate 24/80", "least stable" | DESCRIPTIVE ONLY, CIs required | granite4:tiny-h 24/80 = 30.0% [21.1, 40.8]; qwen2.5:7b 20/80 = 25.0% [16.8, 35.5]; llama3.1:8b 19/80 = 23.8% [15.8, 34.1] — **overlapping intervals**. "Least stable" only with within-arm flip counts from the committed per-question vectors vs the 16–24/80 band. | [V] Wilson CIs recomputed 2026-11-30 |
| 8 | "3× faster" | SUPPORTED — cite the table | Median wall per question (same machine, same deadline): granite4:tiny-h 56.8 s, qwen2.5:7b 172.1 s, llama3.1:8b 199.0 s → **3.03× / 3.50×**. No speed claim without this table. | [V] committed wall medians |
| 9 | Gemini cloud row | REFERENCE ROW ONLY | Different protocol; plan **n = 1** and disclose per-question model string + date; free-tier quotas are small and change (verify in the AI Studio dashboard) [X]; never in a Holm family; snapshots labelled "partial: N of 80". | [X] |
| 10 | granite3.3:8b re-run advice | DIAGNOSE FIRST | The `reasoning_effort=none` diagnostic also returned 0 tool calls [R], so a thinking-control fix may not cure it. A new engine version requires re-running the controls under it [X]. QF v1 measures this artifact on a **no-tool** bank regardless (plan §2); the tool-path diagnosis stays a separate, later pre-specified arm. | [R]+[X]+[V] |
| 11 | "arms that fabricate during retrieval embellish during interpretation" | HYPOTHESIS — untested | This bank has no interpretation turn. The pre-specified test now exists: **QF plan v1 + addendum-1** (blinded human-coding layer), published before any measurement. | [V] plan + addendum |
| 12 | (structure) results before interpretation | RESTORE | H-H verdicts and confirmatory counts come first (see Order rule); Arm A's gate-out is stated as a protocol result wherever the arm appears. | [R] |

## What stays untouched

The primary numbers, figures and per-question matrices in the committed
analysis bundles were script-generated with asserted checks and are not
recalled. This sheet corrects **prose claims**, not data.
