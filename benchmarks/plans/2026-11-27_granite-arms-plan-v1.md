# Pre-specified plan: IBM Granite arms — `granite3.3:8b` and `granite4:tiny-h` (grounding benchmark, Tier B user run)

**Status: written before any measurement of either arm.** The commit timestamp of this
file on `github.com/waleedmandour/CorpusMind` is the record of when the plan was
fixed. Lineage: extends the *gemma4 E4B arm plan v1* (6 November 2026, with
addenda 1–2), which extended *CorpusMind Benchmark Re-run Plan v3* (1 November 2026,
project records) — the plan behind the committed 3b context contrast and the
committed `qwen2.5:7b` / `llama3.1:8b` Tier-B user runs. Nothing in those plans is
changed by this document; the extension is additive and is itself fixed before the
first shard of either new arm is run. This plan covers **two** arms in one document
because both serve the same question and share one protocol; every gate, rule and
test below applies per arm, and the arms run in the fixed order declared in §2.

## 1. Question

Under the frozen grounding protocol and identical platform settings, do the
majority-vote pass rate and the verdict composition of the two IBM Granite arms
differ from the committed comparators? Three sub-questions:

1. **Cross-family comparability (replication).** Do the two Granite arms reproduce
   the failure-profile pattern established on the committed arms: the
   `qwen2.5:7b` arm's HALLUCINATED-dominated composition (34/35/31 of 80 attempts;
   mean share ≈ 41.7%), the `llama3.1:8b` arm's split composition
   (MISSING_NUMBER ≈ HALLUCINATED, mean HALLUCINATED share ≈ 30.4%), the stable
   category profile (sentiment / pos_grammar / dispersion passing; CQL, diversity
   and discourse at zero on 7b), and the grounded-flag-not-fidelity pattern?
2. **Within-Granite contrast.** Does the hybrid MoE arm (`granite4:tiny-h`, 7B
   total / ~1B active parameters, Mamba-2/transformer hybrid) differ from the
   dense 8B arm (`granite3.3:8b`) at the same 16 GB serving footprint?
3. **Pre-registered hallucination hypothesis, H-H.** The motivating claim for this
   arm pair: IBM has published anti-hallucination engineering for the Granite 3.x
   line as an inference-time adapter layer — a RAG library of LoRA adapters
   (including a hallucination-detection adapter that rates generated sentences
   against supplied passages, and a citation-generation adapter; pinned sources in
   §2: `ibm-granite/granite-3.3-8b-rag-agent-lib`, arXiv 2504.11704,
   `ibm-granite/granite-rag-3.0-8b-lora`). This plan makes **no assertion** about
   an H-Tiny-specific adapter set for the Arm B artifact: a Granite 4.x-line
   adapter library was found while pinning sources
   (`ibm-granite/granitelib-rag-r1.0`; the checked page lists granite-4.0-micro and
   Granite 4.1 variants as targets, no H-Tiny target) and is pinned in §2 (checked
   2026-11-28) — it changes no rule below. **H-H (directional):** the Granite
   arms' HALLUCINATED share of attempts (the scorer's UNGROUNDED_NUMBER class) is
   lower than the committed qwen arm's ≈ 41.7% and the llama arm's ≈ 30.4% —
   i.e. fewer invented plausible-sounding corpus numbers in place of quoted tool
   outputs. H-H is assessed **descriptively** against the committed per-arm
   compositions (Wilson CIs on the shares); the plan's confirmatory McNemar tests
   (§4) are two-sided PASS-rate tests and do not test H-H. A directional
   prediction fixed in advance is a falsifiable claim about composition, not a
   significance claim.

   **H-H decision rule (fixed now; descriptive, no p-value).** A share is the
   per-repetition verdict count divided by 80 (the denominator behind the committed
   arms' reported means). For Arm X ∈ {A, B} and comparator C ∈ {`qwen2.5:7b`,
   `llama3.1:8b`}, with per-repetition HALLUCINATED counts read **as-run** from the
   committed arms' analysis bundles (the counts behind the pinned pooled shares;
   qwen 34/35/31, min = 31; llama 23/26/24, min = 23):
   - H-H is **met** for (X, C) iff the **maximum** of X's three per-repetition
     HALLUCINATED counts is **strictly less than** the **minimum** of C's three
     (complete separation of the two sets of three; a tie is not separation).
   - Otherwise it is **not met** for (X, C); the point difference in mean share is
     still reported.
   - Arm-level summary: **met** if met against both comparators; **partly met** if
     met against exactly one (the comparator is named); **not met** if met against
     neither. All four (X, C) evaluations appear in one table; none is omitted.
   - Repetitions share the same 80 questions and are not independent trials; this
     is a pre-declared separation criterion, not a hypothesis test, and no
     significance language attaches to it.

   **Reading of the freed mass (stated, not inferred).** For every (X, C) where
   H-H is met, compute from three-repetition mean shares ΔH (HALLUCINATED, X − C),
   ΔP (PASS) and ΔO (all other scorer classes combined), so ΔP + ΔH + ΔO = 0;
   MISSING_NUMBER, TRAP_FAILURE and NO_ANSWER are also listed separately, and ΔO is
   additionally given with NO_ANSWER excluded because deadline misses are
   protocol×speed effects (§7). If ΔP exceeds ΔO the reading is "freed mass mostly
   became PASS"; if ΔO exceeds ΔP it is "freed mass mostly became other failures
   (abstention-shift reading)"; if |ΔP − ΔO| is under 1.25 percentage points (one
   question of 80) it is "mixed". These readings say where the counts went and
   attribute no mechanism (§1 scope caveat).

**Scope caveat, fixed before measurement:** IBM's declared RAG + LoRA
anti-hallucination stack is an **inference-time adapter layer** around the models,
not part of the served weights. The artifacts this plan tests are the stock
Ollama-library builds (`granite3.3:8b`, `granite4:tiny-h`), which contain the
instruct weights and their chat templates only — no RAG pipeline, no LoRA
adapters. Therefore (a) a low HALLUCINATED share on these arms **cannot** be
attributed to the RAG/LoRA adapters; candidate explanations, pre-registered as
candidates rather than conclusions, are: (i) the anti-hallucination orientation of
the instruct weights' own training/alignment recipe; (ii) more conservative
abstention — failure mass shifting to MISSING_NUMBER / TRAP_FAILURE rather than to
invented numbers, which the five-class composition distinguishes directly; (iii)
tokenizer/template effects on prompt length. (b) Conversely, a HALLUCINATED share
at or above the comparators' does not refute IBM's claim, because the claimed
mechanism (grounding adapters + RAG at inference) is simply not present in the
tested artifact. The paper will state both directions in this exact form.

## 2. Arms

Two co-primary arms, run **serially in this fixed order**; no fallback arms are
declared (unlike the gemma4 plan). If an arm terminates at a gate (§5), it is
disclosed with its evidence pack and the other arm proceeds (family-size rule in
§4). A gate-out arm is not replaced: both arms are named by this plan, and
substitution would break the within-Granite contrast's pre-registration.

- **Arm A (first):** `granite3.3:8b` — Ollama library, default build (Q4_K_M-class,
  4.9 GB published). Dense 8B instruct; 128K native context; tool-calling template
  (`<|tool_call|>` JSON); thinking mode is control-role-gated and **off by default**
  (template sets `$thinking := false`; a system prompt without a control message
  cannot enable it). Exact digest, quantisation, parameter size, context window and
  capability list recorded from `/api/show` (and `ollama ls`) before the first
  measurement and committed under
  `benchmarks/results/user-wsl2-granite3.3-8b-16384/evidence/`.
- **Arm B (second):** `granite4:tiny-h` — Ollama library, default build (Q4_K_M-class,
  4.2 GB published; alias `granite4:7b-a1b-h`; published tag hash `566b725534ea`,
  cross-checked at gate 1). Granite 4.0 H-Tiny: hybrid Mamba-2/transformer
  architecture with Mixture-of-Experts, **7B total parameters, ~1B active**; GGUF
  architecture name `granitehybrid`; hybrid-architecture support was merged into
  llama.cpp master before the Ollama library release (Ollama issue #10557 tracks
  the path), so the pinned Ollama 0.40.13 is expected to serve it — gate 1
  verifies empirically, and the serving-stack rule is "keep 0.40.13" (§3). Exact
  digest/quantisation/context/template recorded at gate 1 into
  `benchmarks/results/user-wsl2-granite4-tiny-h-16384/evidence/`.
- **Why these models:** (a) the user-facing hypothesis H-H (§1) is IBM-specific and
  these are IBM's current local-model line; (b) both fit the project's "7B-class =
  16 GB CPU serving footprint" definition — 4.9 GB and 4.2 GB weights + KV/state
  caches leave ample headroom on the 16 GB machine; (c) they form a natural
  within-vendor contrast (dense 8B vs 1B-active hybrid MoE) that no committed arm
  provides. Size is **not** matched to `qwen2.5:7b` (7.6B dense) or
  `llama3.1:8b` (8B dense): `granite3.3:8b` is comparable in total parameters,
  `granite4:tiny-h` is not (1B active). The paper will say so; "7B-class" remains
  defined by the 16 GB serving footprint, not parameter count.
- **Provenance sources pinned at plan time (checked 2026-11-27; the three
  adapter-library sources added 2026-11-28, before any measurement):**
  Ollama library pages `ollama.com/library/granite3.3` and
  `ollama.com/library/granite4` (+ `/tags`); the granite3.3 chat-template blob
  (thinking control, tool-call format);
  `huggingface.co/ibm-granite/granite-3.3-8b-instruct(-GGUF)`;
  `huggingface.co/ibm-granite/granite-4.0-h-tiny`;
  `huggingface.co/ibm-granite/granite-rag-3.0-8b-lora`;
  `huggingface.co/ibm-granite/granite-3.3-8b-rag-agent-lib`;
  `huggingface.co/ibm-granite/granitelib-rag-r1.0`;
  `arxiv.org/abs/2504.11704`;
  IBM announcements "IBM Granite 3.3 — speech recognition, refined reasoning, and
  RAG LoRAs" (2025-03-24), "IBM Granite 4.0" (2025-10-02), and the IBM Research
  blog on Granite adapters for hallucination detection (2024-11-19). These URLs
  and their retrieved content are archived in each arm's `evidence/` at evidence
  time.
- **Wall-time projections (not commitments):** Arm A ≈ the `llama3.1:8b` precedent
  (~5.5 h per repetition on this machine) → ~17–20 h for three reps; Arm B's
  1B-active MoE should be markedly faster (~2–4 h per rep) → ~7–12 h. Per-question
  deadline is 900 s as committed; deadline-miss sets are disclosed per arm (§7).

## 3. Fixed protocol (identical to the committed qwen2.5:7b and llama3.1:8b user runs)

- Engine v2.0.2, commit `5a5e43fa0c9e6a903dc06f79579b732a9f666bca`, unchanged; the
  frozen checkout on the run machine stays at this commit (fetch only, never pull).
- Gold `engine/eval/data/gold/grounding_gold.json`, sha256 prefix `480f5230`;
  bank `engine/eval/questions.py`, sha256 prefix `b521cbb1`; 80 questions,
  G-001..G-080.
- Hardware: the same Tier-B user machine and compute mode as the committed
  `qwen2.5:7b` / `llama3.1:8b` arms, CPU only, WSL2, 16 GB RAM cap; exact CPU,
  thread count and RAM recorded in `evidence/host_snapshot.txt` at evidence time.
- Ollama 0.40.13 (no upgrade, per the serving-stack rule fixed in this plan);
  `OLLAMA_CONTEXT_LENGTH=16384`, `OLLAMA_NUM_PARALLEL=1`,
  `OLLAMA_KEEP_ALIVE=30m`, `OLLAMA_MAX_LOADED_MODELS=1` (one resident model;
  never two models resident — a second resident model is a protocol violation).
- Harness: `python -m eval.run_grounding --provider ollama --model <tag> --pause 0
  --rate-retries 4 --timeout 900`, `CORPUSMIND_CHAT_TIMEOUT_S=900`,
  `CORPUSMIND_OLLAMA_KEEP_ALIVE=30m`.
- Three repetitions of the 80 questions per arm, each as four disjoint shards of 20
  (G-001..G-020, G-021..G-040, G-041..G-060, G-061..G-080), model warmed before
  each repetition. Shard tags: Arm A `g33_16k_r{1,2,3}`; Arm B `g4t_16k_r{1,2,3}`.
  Tags are new (no collision with `b7_16k` / `l8_16k` / `g4_16k` artifacts).
- Scorer: the repository scorer (`engine/eval/score.py`) at the commit under test,
  against the frozen gold; merging and structural validation with
  `scripts/validate_user_run.py` from a fresh clone at origin/main (the frozen
  checkout is never moved).
- **Differences by necessity:** the two models; the artifact folders and shard tags;
  the plan file itself. Nothing else.
- **Rescue policy — mirrored unchanged from the committed arms:** a single-question
  rescue re-run is allowed for a record that ended in a transport error
  (HTTP 502/empty answer); the rescue re-run replaces the errored record in the
  merge only when the original was errored and the re-run is clean; both attempts
  are kept and disclosed; rescues stop after one attempt per errored record;
  NO_ANSWER counts as not PASS. Rescue files live in `rescues/` and are never
  folded into `merged/` by the validator; any rescue-applied reading is committed
  separately as `<tag>_rN_rescue_applied(.scored).json` following the
  `b7_16k_r2_rescue_applied` convention.

## 4. Outcomes and tests

- **Primary outcome (per arm):** per-question majority-vote PASS (PASS in at least
  2 of 3 repetitions), scored by the repository scorer.
- **Pinned comparator for both per-arm tests:** the committed qwen2.5:7b majority
  vector `benchmarks/results/user-wsl2-7b-16384/analysis/qwen7b_majority_vector.json`,
  sha256 `f36a02ec559e582738420a0e9b90001f83a23d52b54332c09c2769d52d1bb532`
  (re-verified against the committed bytes 2026-11-27; as-run verdicts;
  per-repetition PASS 21/21/23; majority 20/80). The exact McNemar pairs on this
  vector and on nothing else.
- **Confirmatory tests (exactly three):**
  1. Arm A (`granite3.3:8b`) majority vector vs the pinned qwen vector — exact
     two-sided McNemar on the 80 paired questions.
  2. Arm B (`granite4:tiny-h`) majority vector vs the pinned qwen vector — same.
  3. Arm A vs Arm B majority vectors (the within-Granite contrast) — same. This
     test is declared now, before any measurement, so it is not post-hoc; it runs
     after both arms complete. If one arm gates out with zero measurement, tests
     1–2 collapse to the surviving arm and test 3 is not executed.
- **Multiplicity:** the declared family of the gemma4 plan is **extended from five
  to eight tests**: {context contrast × Qwen2.5-1.5B, context contrast ×
  Qwen2.5-3B, size contrast within Tier A, size contrast within Tier B,
  model-family contrast × Tier B (llama3.1:8b, executed, raw p = 1.00),
  **granite3.3:8b × qwen2.5:7b**, **granite4:tiny-h × qwen2.5:7b**,
  **granite3.3:8b × granite4:tiny-h**}. At reporting time, executed tests of the
  family are Holm-adjusted jointly (ordered raw p-values × 8, 7, …, monotone
  enforcement). Disclosures that accompany any reported value:
  (a) the already-published 3b context contrast was adjusted at m = 4
  (raw 0.00258 → 0.0103) and re-reported jointly at m = 5 (0.0129); re-reporting
  jointly at m = 8 gives 0.00258 × 8 = **0.0206** — the conclusion (significant at
  α = 0.05) is unchanged; (b) no post-hoc contrast enters the family; (c) the
  family size counts arms that produced a scored majority vector, so a gate-out
  shrinks m by one — this conditional rule is fixed here, not applied post hoc.
- **Power / minimum detectable difference, pre-stated (carried verbatim):** with
  80 paired questions, an exact McNemar only reaches p < 0.05 for a landslide
  among discordant pairs — the least-extreme significant splits are 1/9 at m = 10,
  2/10 at m = 12, 2/12 at m = 14, 3/13 at m = 16, 5/15 at m = 20 (two-sided
  exact). A non-significant result means "no detectable difference at n = 80"; it
  is **never** evidence of equivalence (no TOST is powered here). The arms'
  principal yield is therefore the descriptive comparison below, not the tests.
- **Secondary, descriptive only (no tests):** per-repetition PASS counts with
  Wilson 95% CIs; majority-vote PASS with Wilson CI; questions passing in all
  three and in at least one repetition; within-arm pairwise Cohen's κ on binary
  PASS; cross-arm per-repetition agreement and κ (descriptive, vs both committed
  arms); five-class verdict composition; **HALLUCINATED share of attempts per
  repetition — the H-H metric** — and the MISSING_NUMBER share alongside it (the
  abstention-shift reading); NO_ANSWER inventory with error signatures; share of
  answers with at least one tool call; per-category and per-language
  (English/Arabic) pass counts; latency (engine-side elapsed vs wall); tool-call
  success/failure counts. Claim forms are fixed in advance as descriptive ("shifts
  by X points", "replicates / does not replicate"); no significance language
  attaches to secondaries, including H-H. H-H is stated only as "met / partly met /
  not met under the §1 separation rule", with the §1 freed-mass reading where it
  applies.
- Repetitions are never pooled into one sample of 240 independent trials.

## 5. Gates before the first full repetition (run in full for each arm)

All of the following must hold for each arm before its own first full repetition:

1. **Pull + capability record.** `ollama pull <tag>` succeeds;
   `/api/show` lists the capability `tools`; digest, quantisation, context window,
   parameter size and template are recorded in the same session into `evidence/`
   (`api_show_<model>.json`, `ollama_show_<model>.txt`, `ollama_ls_<model>.txt`,
   `pull_raw.txt`). For Arm B the published tag hash `566b725534ea` is cross-checked
   against the digest shown by the pinned server and any mismatch is disclosed in
   `notes.txt` before proceeding.
2. **Tool-path micro-probe through `/v1/chat/completions`** (the path the engine
   uses for tool rounds, with no thinking parameter), three requests with a minimal
   tool schema: a tool call is returned in at least 2 of 3 requests, median wall
   time at most 45 s, median completion tokens at most 300, and **no reasoning
   text in the message**. Granite-specific expectations, fixed from the pinned
   template record: on Arm A, thinking is control-role-gated and off by default —
   the engine payload (system prompt + tools, no control message) must therefore
   yield no "thought process" text; on Arm B, no `<think>` blocks are expected.
   Reasoning text in ≥ 1 of 3 responses is a gate-2 FAIL, and — as with the
   gemma4:e4b gate-out — there is no engine-side or template-side remedy inside
   the frozen protocol: the arm terminates at the gate with its evidence pack.
3. **Argument-serialization probe:** a single-question harness run of G-076 (the
   malformed-CQL item). The engine must receive a well-formed tool call — the CQL
   parse error is the correct engine response and must be relayed in the answer —
   with zero malformed-argument rejections. Rationale unchanged: on the qwen arm
   every CQL failure was an argument-formation error; a chat template that mangles
   tool-call arguments (or the Granite `<|tool_call|>` → OpenAI tool_calls
   round-trip) would measure the harness, not the model.
4. **Truncation self-test** (carrying the addendum-2 A3 amendment as a
   pre-baked rule, since it is now known): with a throwaway server at
   `OLLAMA_CONTEXT_LENGTH=2048` (port 11435), one long-prompt request produces at
   least one **`truncating input prompt`** server-log line (the `truncated = 1`
   slot marker does not exist on Ollama 0.40.13) — proving the gate's detection
   fires on this build. The self-test log segment is archived and committed as
   gate evidence and is excluded from the run's truncation gate, which requires
   **zero matches on both patterns** (`truncated = 1` and
   `truncating input prompt`) across all run server segments.

   **Consequence of a match during a repetition (fixed now).**
   (i) First confirm from the server log that the context in force was 16384; any
   other value is the §6 "wrong server context" violation and the repetition is
   re-run under §6.
   (ii) If the context was 16384 and a match is still logged, this is **not** a
   protocol violation and the repetition is **never re-run**: truncation is then a
   property of the frozen protocol × the model's tokenizer, and a re-run chosen
   because of it would depend on the outcome.
   (iii) Each question whose request window contains a match is flagged
   `truncation_affected` by mapping log timestamps to the per-question start/end
   times in the shard JSON; a line that cannot be mapped flags every question of
   its shard.
   (iv) The primary outcome, the three confirmatory tests and the H-H rule are
   computed as run, on all 80 questions, unchanged.
   (v) Beside each such result a sensitivity reading is reported in the same
   table: the same quantities recomputed after excluding every question flagged in
   any repetition of the arm, with the comparator's counts recomputed on the same
   remaining questions from its committed artifacts (the comparator's own
   truncation records are applied symmetrically if its evidence pack shows any).
   (vi) If more than 8 of 80 questions (10%) are flagged in any repetition, the
   arm is labelled "truncation-compromised" wherever its results are summarised,
   including the abstract.
   (vii) A larger-context follow-up would be a new, separately pre-specified arm,
   never a re-run under this plan.
5. **5-question harness probe** (G-001..G-005, `--rate-retries 4`, 900 s deadline):
   at least 4 answered and at least 3 of {G-001, G-002, G-003, G-005} with at
   least one tool call. **G-004 is a capability-gap trap (gold `traps.no_tool`):**
   a turn with no tool call and an explicit unavailability statement is the
   *correct* behaviour there and is not a gate failure.

If 1–3 (or 5) fail for an arm, that arm is terminated at the gate (no fallback,
no substitution), its probe/gate outputs are committed as protocol evidence, and
the other arm proceeds. Gate outputs are protocol checks, not results; the same
questions are run again inside the full repetitions. The turn-one system prompt is
additionally reconstructed offline with the arm's own tokenizer
(`ibm-granite/granite-3.3-8b-instruct`; `ibm-granite/granite-4.0-h-tiny`) and its
token count is written to `notes.txt` as a descriptive record (qwen precedent:
~5,221 tokens turn-1, ~7.6k pass-2) — the truncation gate, not this count, is the
protocol check.

## 6. Rules

- No rescues beyond the mirrored rule of §3; NO_ANSWER counts as not PASS.
- A repetition is re-run only after a protocol violation (host sleep, server
  crash, a second model loaded, wrong server context; a truncation-log match at
  the correct context is **not** such a violation — see §5 gate 4). Both attempts
  are kept and disclosed; cut-short shard files are renamed `*.FAILED.json`, never
  deleted.
- Abort rule: if shard 1 of repetition 1 has 10 or more NO_ANSWER records, or
  fewer than 5 questions with a tool call, stop and disclose.
- No change to the engine, gold, scorer or harness during either arm. No Ollama
  upgrade during either arm (the §2/§3 pin is part of the protocol).
- **Plan guard:** this plan file is committed and on public GitHub before the
  first measurement of either arm; its sha256 and plan commit are recorded into
  each arm's evidence (`plan_sha256.txt`, `plan_commits.txt`), mirroring the
  committed arms. The runbook is the existing committed `cm_arm.sh` pattern with
  the constants re-pinned per arm (`MODEL=granite3.3:8b SLUG=granite3.3-8b
  TAG=g33_16k`, then `MODEL=granite4:tiny-h SLUG=granite4-tiny-h TAG=g4t_16k`)
  and `PLAN_FILES` pointed at this file; every runbook call carries the explicit
  env prefix (the addendum-2 A4 incident rule).
- Artifacts are laid out as `benchmarks/results/user-wsl2-granite3.3-8b-16384/`
  and `benchmarks/results/user-wsl2-granite4-tiny-h-16384/` (12 shard JSONs each,
  per-rep logs, `evidence/`, `rescues/`, `merged/`, `manifest.json` regenerated
  with `benchmarks/scripts/make_manifest.py` at the same commit pin), mirroring
  the committed arms' folder structure exactly.

## 7. Interpretation limits

Any difference between these arms and the committed comparators confounds model
family, architecture (Mamba-2 hybrid MoE vs dense transformer), active vs total
parameter count (1B active vs 7.6B/8B dense), MoE routing, total size,
quantisation, chat template, tool-call format (`<|tool_call|>` JSON vs the
qwen/llama formats), tokenizer (prompt length), serving-stack build date, and the
vendor's training/alignment recipe. The paper will not attribute a difference to
"family", to "IBM engineering", or — per the §1 scope caveat — to the RAG/LoRA
adapter stack that is not present in the tested artifacts. One machine, one model
per arm, temperature 0.2 (the engine default). The per-question deadline-miss set
may differ across arms because wall time is model-dependent (the qwen arm's
deterministic 900 s misses G-032/G-077 need not be misses on a faster arm);
miss sets are disclosed per arm and reads that lean on them are flagged as
protocol×speed interactions. The arms run serially, so machine drift over days is
a further confound shared with the committed arms' precedent; it is disclosed, not
adjusted for.

## 8. Manuscript integration checklist (only if an arm is executed)

1. Title unchanged; a new results subsection ("IBM Granite arms under the same
   protocol") carries each executed arm's primary outcome, the within-Granite
   comparison, the composition comparison, and the category/language profile.
2. Section 5 of the manuscript discloses this plan and the extended family; after
   execution, the joint Holm-at-m = 8 values replace the interim ones, with the
   disclosure notes of §4 (including the 0.0103 → 0.0129 → 0.0206 trail for the
   3b context contrast).
3. Limitation 3 is rewritten from "two model families" to "three model families /
   four models, one model each, unmatched effective size, one serving stack, IBM
   arms tested without their vendor's inference-time grounding adapters".
4. The abstract reports each executed arm's pass rate **and** its HALLUCINATED
   share in the same sentence; H-H is reported as a pre-registered directional
   claim assessed descriptively under the §1 separation rule, with the §1 scope
   caveat quoted verbatim.
5. Every number is script-recomputed from committed artifacts; figures come from
   each arm's analysis bundle in the established format
   (`RESULTS_SUMMARY.md`, `metrics.json`, `per_question.csv`,
   `<model>_majority_vector.json`, `stats_confirmatory_mcnemar.json`,
   `FIGURE_CAPTIONS.md`, `figures/`).

## Appendix: pinned comparators and executed-test trail

- **qwen2.5:7b majority vector (pinned for both per-arm McNemar tests):**
  `benchmarks/results/user-wsl2-7b-16384/analysis/qwen7b_majority_vector.json`,
  sha256 `f36a02ec559e582738420a0e9b90001f83a23d52b54332c09c2769d52d1bb532`;
  per-repetition PASS 21/21/23; majority 20/80 (Wilson CI reported by the analysis
  bundle); HALLUCINATED 34/35/31 per rep (mean share ≈ 41.7%).
- **llama3.1:8b majority vector (secondary descriptive comparator):**
  `benchmarks/results/user-wsl2-llama3.1-8b-16384/analysis/llama31_majority_vector.json`,
  sha256 `0f5481404cbaa5c25eb228dc2a71aca058d4eeb6cb0552d25bd989012eefa799`
  (computed from the committed bytes 2026-11-27); per-repetition PASS 18/21/19;
  majority 19/80; HALLUCINATED mean share ≈ 30.4%; its confirmatory McNemar vs
  qwen: b = 7, c = 8, raw p = 1.00.
- **Executed-test trail for the Holm disclosures:** the 3b context contrast raw
  p = 0.00258 (b = 3, c = 17) was published Holm-adjusted at m = 4 (0.0103) and
  re-reported at m = 5 (0.0129); at m = 8 it re-reports as 0.0206. The
  family×TierB test (llama vs qwen) raw p = 1.00. All other family members are
  unexecuted as of this plan's date; no post-hoc contrast enters the family.
- **Pinned gold / bank:** gold sha256 prefix `480f5230`
  (`480f5230955ae32e52d52bce51e82a0244ea44f9ae110c37dcf3afc16e6dac13`);
  questions.py sha256 prefix `b521cbb1`
  (`b521cbb1f8e2be3a0316d0042ccd8937bcc3d4173cafeb43b82da4ce41d989c7`);
  engine commit-under-test `5a5e43fa0c9e6a903dc06f79579b732a9f666bca`.
