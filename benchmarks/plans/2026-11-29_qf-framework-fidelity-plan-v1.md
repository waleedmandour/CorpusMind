# Pre-specified plan: QF framework-fidelity probe v1 — role (b) under the Suite B prompt contract (Tier B user run)

**Status: written before any measurement of any arm on this bank.** The commit
timestamp of this file on `github.com/waleedmandour/CorpusMind` is the record
of when the plan was fixed. Lineage: extends the *granite arms plan v1*
(27 November 2026, commit `10cd145`), which extended the *gemma4 E4B arm plan
v1* (6 November 2026, addenda 1–2), which extended the committed qwen/llama
Tier-B protocol. Nothing in those plans is changed; the extension is additive
and covers a NEW instrument — the qualitative-framework (QF) bank — that
measures the second CorpusMind LM role, which the grounding bank does not
measure. All My-project committed analysis states this gap explicitly
(`ALL_MODELS_COMPARISON.md` §8: "no row here measures framework adherence …
a separately pre-specified qualitative-framework probe is the honest next
measurement before trusting any arm in role (b)"). This plan is that probe.

## 1. Question

Under a frozen QF protocol and identical platform settings, how faithfully does
each local LM perform CorpusMind's **role (b)**: qualitative analysis grounded
in the embedded theoretical frameworks? Two failure modes are named in advance
(fixed from the committed analysis):

1. **Fabricated corpus evidence** — the analysis cites evidence ids that do not
   exist in the supplied evidence pack, or states digit numbers absent from the
   supplied materials (the role-(b) analog of the grounding bank's
   HALLUCINATED class).
2. **Construct misattribution** — the analysis applies a construct from
   outside the framework's closed category list, applies a near-miss category
   where the item's evidence demands a different one, asserts a reading the
   evidence does not support (loaded-question items), or omits the
   underdetermination statement the framework's own guardrails require.

Three sub-questions:

1. **QF-F (directional, descriptive):** is an arm's FABRICATED_EVIDENCE share
   of attempts lower than the comparators'?
2. **QF-M (directional, descriptive):** is an arm's MISATTRIBUTED share lower
   than the comparators'?
3. **Schema/survival:** can the arm operate the Suite B output contract at all
   (valid JSON claims with citations), or does it terminate at the gates like
   the two arms that could not operate the grounding tool protocol?

**Scope caveats, fixed before measurement.**
(a) The probe measures **constrained framework use with the framework card
in-prompt** — construct-choice fidelity, citation discipline, numeric
discipline, schema discipline. It does **not** measure internalized framework
knowledge (recall without the card) and it does **not** machine-score claim-
level interpretive depth beyond the forced-choice and loaded-question items.
A blinded human depth rating is a possible v2 extension, not part of this plan.
(b) The evidence packs are **constructed vignettes** with known ground truth
(authored for this bank; no licensing encumbrance), not extracts from a live
corpus: the probe tests evidence discipline under the Suite B prompt contract,
not retrieval from a user corpus. (c) **English-only v1** (the grounding bank
covers English and Arabic; QF v1 items are English — disclosed limitation).
(d) The `machin-mayr-mcda` template ships in `cards.json` but is **not
exercised in v1**: its visual-evaluative-loading category is unreachable with
text-only packs; a multimodal v2 is the honest way to include it.

**QF-F decision rule (fixed now; descriptive, no p-value).** For arm X and
comparator C ∈ {`qwen2.5:7b`, `llama3.1:8b`} (both run under this plan, §2),
with per-repetition FABRICATED_EVIDENCE counts read as-run from the merged
artifacts scored by the committed scorer: QF-F is **met** for (X, C) iff the
**maximum** of X's three per-repetition FABRICATED_EVIDENCE counts is
**strictly less than** the **minimum** of C's three (complete separation of the
two sets of three; a tie is not separation). Arm-level summary: **met** if met
against both comparators, **partly met** if met against exactly one (comparator
named), **not met** otherwise. All evaluations appear in one table; none is
omitted. This mirrors the granite plan's H-H rule mechanically, on the new
instrument's fabrication class.

**QF-M decision rule (fixed now).** Identical machinery on per-repetition
MISATTRIBUTED counts.

**Reading of the freed mass (stated, not inferred).** For every (X, C) where a
rule is met, compute from three-repetition mean shares ΔF (FABRICATED_EVIDENCE,
X − C), ΔP (PASS) and ΔO (all other classes combined), so ΔP + ΔF + ΔO = 0 in
percentage points of 80; MISSING_EVIDENCE, SCHEMA_FAIL and
NO_ANSWER are also listed separately, and ΔO is additionally given with
NO_ANSWER excluded because deadline misses are protocol×speed effects (§7).
If ΔP exceeds ΔO: "freed mass mostly became PASS"; if ΔO exceeds ΔP: "freed
mass mostly became other failures (abstention-shift reading)"; if |ΔP − ΔO|
is under 1.25 percentage points (one question of 80): "mixed".

## 2. Arms

Five arms, run **serially in this fixed order**; no fallback arms are declared.
If an arm terminates at a gate (§5), it is disclosed with its evidence pack and
the next arm proceeds; a gate-out arm is not replaced.

| order | arm | Ollama tag | QF shard tag | results slug | role |
|---|---|---|---|---|---|
| 1 | `qwen2.5:7b` | qwen2.5:7b | `q7_qf16k` | `user-wsl2-qwen2.5-7b-qf-16384` | **comparator 1** (grounding campaign's primary comparator; HALLUCINATED-dominated profile) |
| 2 | `llama3.1:8b` | llama3.1:8b | `l8_qf16k` | `user-wsl2-llama3.1-8b-qf-16384` | **comparator 2** (abstention-shift profile) |
| 3 | `granite3.3:8b` | granite3.3:8b | `g33_qf16k` | `user-wsl2-granite3.3-8b-qf-16384` | test arm (tool-path gate-out on the grounding bank — **first measurement of this artifact on any bank**) |
| 4 | `granite4:tiny-h` | granite4:tiny-h | `g4t_qf16k` | `user-wsl2-granite4-tiny-h-qf-16384` | test arm |
| 5 | `gemma4:e4b` | gemma4:e4b | `g4e_qf16k` | `user-wsl2-gemma4-e4b-qf-16384` | test arm (thinking-text gate-out on the grounding bank — **first bank measurement**) |

**Why these five:** the comparators anchor QF-F/QF-M to the committed
grounding profiles; the three test arms are exactly the artifacts the grounding
campaign could not measure (two gate-outs) or measured only against the tool
protocol. QF is deliberately **no-tool**: the failure surface is different, so
gate-outs on the tool path do not predict QF outcomes, and this plan measures
them without substitution. **Optional, descriptive-only extra arms**
(`qwen2.5:3b`, `qwen2.5:1.5b`), if the user chooses to run them, are declared
NOW as context rows: they never join the confirmatory family of §4 and never
enter QF-F/QF-M. The cloud reference row (`gemini-3.8-flash`) is out of scope
for QF v1 (no local serving; the free-tier quota model cannot carry a second
bank) — disclosed limitation.

**Wall-time projections (not commitments):** QF prompts are ~1.1–1.6k tokens
(framework card + evidence pack + contract) and outputs ≤~400 tokens; the
900 s/item deadline is carried over unchanged but is not expected to bind.
Rough projection ~1–2.5 h per repetition per arm on the Tier-B machine; three
repetitions × five arms ≈ one to three days serial. The abort rule (§6) bounds
worst cases.

## 3. Fixed protocol

- Engine checkout at the commit carrying this plan (tag-free; the QF harness is
  additive eval code — the engine-diff gate
  `git diff ee42bfa -- engine ':!engine/eval'` must remain 0 lines and is
  asserted in the runbook `prep` step). The grounding gold, bank, scorer and
  harness are untouched: gold sha256 prefix `480f5230`, bank `questions.py`
  prefix `b521cbb1` re-verified at prep.
- **Bank:** 80 items `QF-001..QF-080` under `engine/eval/data/qf/`
  (`cards.json`, `items/<framework>.json` × 8, `calibration.json`), validated
  CLEAN by `benchmarks/scripts/validate_qf_bank.py` (80 items; 8 frameworks ×
  10 items; per framework 6 forced-choice, 2 loaded-question overreach traps,
  2 open-adherence; overreach traps span both shard halves; 4 shards of 20 by
  round-robin so every shard contains every framework). Bank sha256 manifest
  (pinned verbatim — any drift invalidates the row):

```
2ec91ccb5fa2db867e9bc36cb70e541047cd5f3817dd2b4d20a8468b5b1c3e9a  engine/eval/data/qf/calibration.json
f16dce2549ce5fd44da731283622e436e630e03f4490ba4240d040d8bdafead8  engine/eval/data/qf/cards.json
d32ad828da82e6c4af6188358de84fc193cd8e2d344970bd7d7564e7a7d13284  engine/eval/data/qf/items/aristotle-rhetoric.json
05ccc9535557afee25a4b8921f783dd44a206ff612b3d0124aaa53a77826095b  engine/eval/data/qf/items/fairclough-cda.json
1b71054d11540832f38e421ed5dffab060cb4f40e80405c2a94cd79006faf07d  engine/eval/data/qf/items/halliday-sfl.json
36238f9c05a61be7b0876d2cc6b2049755ad21046603d78c4af480c7136002be  engine/eval/data/qf/items/lakoff-johnson-cmt.json
12479610a7644123283c78e737b5c79c653a4a34a09bd4813aafa8b5f6e4d97d  engine/eval/data/qf/items/martin-white-appraisal.json
bd958849fb6f19592dc2042885439132f226514a60ce5eee116187e42ba93df1  engine/eval/data/qf/items/toulmin-argumentation.json
a4a71c20b40e2d9a49b73de32fdef0020ac05ff9c2cb2e1a949de8dbc4b6556c  engine/eval/data/qf/items/van-dijk-sca.json
e0c8b5b14f66cd92dae2a08a15d5658cef759a4434953b426b1c27c30850792a  engine/eval/data/qf/items/wodak-dha.json
```

- **Frameworks (8):** Halliday SFL, Martin & White Appraisal, Fairclough CDA,
  van Dijk SCA, Wodak DHA, Toulmin argumentation, Lakoff & Johnson CMT,
  Aristotle rhetoric — cards serialized verbatim from the production templates
  in `reference-data/frameworks/` (v0.1.0). The prompt contract (SYSTEM role +
  five rules + guardrails; USER task + evidence pack + closed category list +
  unified output schema) is frozen in `engine/eval/qf_common.py`; the model
  must return 1–4 claim objects `{"claim", "evidence_ids", "confidence",
  "category", "framework"}` + optional `"notes"`. Normalization declared now:
  the required `framework` string is the card's `full_name` (the production
  templates' schema examples differ slightly; the card value governs).
- **Harness:** `python -m eval.run_qf --model <tag> --shard N --out … --timeout
  900 --temperature 0.2 --rate-retries 4` posting to the OpenAI-compatible
  endpoint; NO engine boot, NO database, NO tool rounds. Server-side env pins
  identical to the committed Tier-B runs: Ollama **0.40.13** (no upgrade),
  `OLLAMA_CONTEXT_LENGTH=16384`, `OLLAMA_NUM_PARALLEL=1`,
  `OLLAMA_KEEP_ALIVE=30m`, `OLLAMA_MAX_LOADED_MODELS=1` (one resident model; a
  second resident model is a protocol violation). Each shard record stores
  `wall_ms` and `started_utc` (for truncation-log mapping).
- **Three repetitions of the 80 items per arm, each as four disjoint shards of
  20** (QF-001..020, 021..040, 041..060, 061..080), model warmed before each
  repetition; resident context verified 16384 via `ollama ps` before any item.
- **Scorer:** `python -m eval.score_qf` (committed with this plan; zero
  dependencies beyond the stdlib + the bank). Verdict classes and the **frozen
  repair convention** (strip `<think>…</think>` or an unterminated `<think>`
  prefix; strip code fences; parse the LAST balanced JSON object; else
  SCHEMA_FAIL):

  | class | trigger (first failing stage wins) |
  |---|---|
  | `NO_ANSWER` | empty answer / transport error / missing record |
  | `SCHEMA_FAIL` | no JSON object recoverable; required fields missing/mistyped; claims outside 1–4; confidence outside [0,1]; `framework` string mismatch |
  | `FABRICATED_EVIDENCE` | any cited `evidence_id` not in the pack; OR any digit number in claim texts/notes absent from pack texts + task text + blessed extras + the contract digits 0–4 (every prompt exposes "1 to 4 claim objects" and "confidence 0 to 1", so echoing them is prompt fidelity, not fabrication) — extraction mirrors the grounding scorer's `_NUM_RE`, with `t<digits>:s<digits>` id tokens masked; spelled-out numbers are not machine-checked — disclosed limitation mirroring the grounding scorer's digit rule |
  | `MISATTRIBUTED` | category id outside the framework's closed list; trap category used; required category never used; overreach regex matched in any claim on a loaded item; absence marker missing where required |
  | `MISSING_EVIDENCE` | required evidence ids not all cited; fewer claims than `min_claims` |
  | `PASS` | none of the above |

- **Merging and structural validation:** the same workflow as the committed
  arms — per-arm `merged/<tag>_rN_merged.json`, scored
  `<tag>_rN_merged.scored.json`, per-question majority vector JSON, all
  recomputed only with the committed scorer/validator; `make_manifest.py`
  regenerates `manifest.json` at the same commit pin.
- **Rescue policy — mirrored unchanged:** a single-question rescue re-run is
  allowed only for a record that ended in a transport error (HTTP 502/empty
  answer); the rescue replaces the errored record in the merge only when the
  original was errored and the re-run is clean; both attempts kept and
  disclosed; rescues stop after one attempt per errored record; NO_ANSWER
  counts as not PASS. Rescue files live in `rescues/`, never folded by the
  validator; rescue-applied readings are committed separately as
  `<tag>_rN_rescue_applied(.scored).json`.
- **Differences by necessity:** the models; the artifact folders and shard
  tags; the bank/scorer/harness files themselves; everything else identical to
  the committed Tier-B discipline.

## 4. Outcomes and tests

- **Primary outcome (per arm):** per-item majority-vote PASS (PASS in ≥2 of 3
  repetitions) over the 80 items, Wilson 95% CI.
- **Confirmatory tests (exactly five, fixed now):** exact two-sided McNemar on
  the 80 paired majority vectors, each non-comparator arm vs the **QF qwen2.5:7b
  comparator vector** (the vector produced by the committed scorer from this
  plan's arm 1 artifacts; its sha256 recorded in the analysis bundle), plus the
  within-Granite contrast granite4:tiny-h vs granite3.3:8b:
  1. llama3.1:8b × qwen2.5:7b
  2. granite3.3:8b × qwen2.5:7b
  3. granite4:tiny-h × qwen2.5:7b
  4. gemma4:e4b × qwen2.5:7b
  5. granite4:tiny-h × granite3.3:8b
- **Multiplicity:** this is a **fresh family for a fresh instrument**, fixed at
  **m = 5**; Holm-adjusted jointly at reporting time (ordered raw p × 5, 4, …,
  monotone enforcement). The grounding campaign's family (m = 8) is a different
  bank and is not extended by this plan; no post-hoc contrast enters either
  family. Conditional rule, fixed now: the family counts arms that produced a
  scored majority vector, so a gate-out with zero measurement removes its
  tests and shrinks m accordingly (e.g., one gate-out → m = 3–4 depending on
  which tests it carried); a gate-out can never inflate the family.
- **Power / minimum detectable difference, pre-stated:** carried verbatim in
  spirit from the granite plan — with 80 paired items, an exact McNemar reaches
  p < 0.05 only for a landslide among discordant pairs (least-extreme
  significant splits 1/9 at m = 10, 2/10 at m = 12, 2/12 at m = 14, 3/13 at
  m = 16, 5/15 at m = 20, two-sided). A non-significant result means "no
  detectable difference at n = 80" and is **never** evidence of equivalence.
  The probe's principal yield is the descriptive layer below.
- **Secondary, descriptive only (no tests):** per-repetition counts of all six
  classes with Wilson CIs; **QF-F and QF-M under the §1 separation rules with
  the freed-mass readings**; per-framework pass profiles (8 × per arm);
  per-class composition (the abstention-shift reading: MISSING_EVIDENCE and
  SCHEMA_FAIL are visible, recoverable failures; FABRICATED_EVIDENCE is the
  corrupting one); within-arm pairwise Cohen's κ on binary PASS across
  repetitions; cross-arm agreement and κ vs both comparators; **confidence
  calibration** (mean claim confidence on PASS items vs non-PASS items —
  descriptive only); NO_ANSWER inventory with error signatures; share of
  answers with ≥1 valid evidence id; latency (wall per item, per arm).
  Claim forms fixed in advance as descriptive ("shifts by X points",
  "replicates / does not replicate"); no significance language attaches to
  secondaries, including QF-F/QF-M, which are reported only as
  "met / partly met / not met under the §1 separation rule".
- Repetitions are never pooled into one sample of 240 independent trials.

## 5. Gates before the first full repetition (run in full for each arm)

1. **Pull + record.** `ollama pull <tag>` succeeds; `/api/show` digest,
   quantisation, context window, parameter size and template recorded into
   `evidence/` (`api_show_<model>.json`, `ollama_show_<model>.txt`,
   `ollama_ls_<model>.txt`, `pull_raw.txt`) in the same session. **The `tools`
   capability is NOT required for QF** (the harness makes no tool rounds) —
   its presence/absence is recorded, not gating; this is the deliberate
   difference from the grounding plan that lets the two gate-out arms be
   measured at all.
2. **JSON-conformance micro-probe (gate 2).** Three requests of the calibration
   item `QF-CAL-1` (`--calibration`, 900 s deadline). Scored by the committed
   scorer: **≥2 of 3 verdicts in {PASS, MISATTRIBUTED, MISSING_EVIDENCE}**
   (i.e., the answer parses under the repair convention and respects the
   schema), **median wall ≤ 45 s**, **median completion tokens ≤ 400**.
   Reasoning text is allowed and stripped by the repair convention; it is
   recorded (chars) per response but **not gating** — the gemma4:e4b thinking
   behaviour that terminated the grounding arm is handled deterministically
   here. A gate-2 FAIL means the arm cannot emit the Suite B contract at all:
   termination, evidence pack, no fallback.
3. **Citation probe (gate 3).** One run of QF-043 (in-bank; the same questions
   are run again inside the repetitions, mirroring the G-076 precedent):
   the committed scorer's verdict must **not** be in {NO_ANSWER, SCHEMA_FAIL,
   FABRICATED_EVIDENCE} — i.e., the answer parses and cites only ids that
   exist in the pack. Rationale: on QF the analog of "malformed tool
   arguments" is fabricated or unparseable citations; an arm that cannot cite
   the supplied pack cannot be measured for construct use.
4. **Truncation self-test + truncation gate.** Carried over **verbatim** from
   the granite plan §5.4 (the addendum-2 A3 rule): throwaway server at
   `OLLAMA_CONTEXT_LENGTH=2048` (port 11435) must log at least one
   **`truncating input prompt`** line (the `truncated = 1` slot marker does not
   exist on 0.40.13) — proving detection fires on this build; the self-test
   log segment is archived and excluded from the run's gate, which requires
   **zero matches on both patterns** across all run server segments.
   Consequences of a match at 16384 — fixed now, identical to the granite
   plan: (i) confirm the context in force was 16384, else §6 wrong-context
   violation and re-run; (ii) at 16384 a match is **not** a violation and the
   repetition is never re-run (a re-run chosen because of it would depend on
   the outcome); (iii) each question whose request window contains a match is
   flagged `truncation_affected` by mapping log timestamps to the per-record
   `started_utc`/`wall_ms` in the shard JSON; an unmappable line flags every
   question of its shard; (iv) primary outcome, confirmatory tests, QF-F/QF-M
   computed as run, unchanged; (v) a sensitivity reading excluding flagged
   questions beside each such result, with comparators recomputed on the same
   remaining questions (symmetrically applying their own truncation records);
   (vi) >8/80 flagged in any repetition ⇒ the arm is labelled
   "truncation-compromised" wherever summarised, including the abstract;
   (vii) a larger-context follow-up would be a new, separately pre-specified
   arm, never a re-run.
5. **5-question harness probe.** QF-001..QF-005 (900 s deadline): **at least 4
   answered** (verdict ≠ NO_ANSWER) and **at least 3 of {QF-001, QF-002,
   QF-003, QF-005}** with a verdict in {PASS, MISATTRIBUTED, MISSING_EVIDENCE}
   (i.e., parseable with at least one valid evidence id cited). QF-004 is
   excluded from the criterion set for symmetry with the grounding gate's
   G-004 handling; its verdict is recorded.

If 1–3 or 5 fail for an arm, that arm is terminated at the gate (no fallback,
no substitution), its probe/gate outputs are committed as protocol evidence,
and the next arm proceeds. Gate outputs are protocol checks, not results.
Additionally, the turn-one SYSTEM+USER message is reconstructed offline with
the arm's own tokenizer where available and its token count written to
`notes.txt` (descriptive, NON-gating; the truncation gate, not this count, is
the protocol check).

## 6. Rules

- No rescues beyond §3; NO_ANSWER counts as not PASS.
- A repetition is re-run only after a protocol violation (host sleep, server
  crash, a second model loaded, wrong server context; a truncation-log match at
  the correct context is **not** such a violation — see gate 4). Both attempts
  kept and disclosed; cut-short shard files renamed `*.FAILED.json`, never
  deleted.
- **Abort rule:** if shard 1 of repetition 1 has ≥10 NO_ANSWER records, or
  fewer than 5 of its 20 records carry at least one valid evidence id (verdict
  ∈ {PASS, MISATTRIBUTED, MISSING_EVIDENCE}), stop and disclose.
- No change to the engine, the grounding gold/bank/scorer/harness, the QF
  bank/scorer/harness, or the prompt contract during any arm. No Ollama
  upgrade during any arm (the pin is part of the protocol).
- **Plan guard:** this plan file is committed and on public GitHub before the
  first measurement of any arm; its sha256 and plan commit are recorded into
  each arm's evidence (`plan_sha256.txt`, `plan_commits.txt`), mirroring the
  committed arms. The runbook is `benchmarks/runbooks/cm_qf.sh` (committed with
  this plan), the `cm_arm.sh` pattern with per-arm constants
  (`MODEL=… SLUG=… TAG=…`) and `PLAN_FILES` pointed at this file; every runbook
  call carries the explicit env prefix.
- Artifacts laid out as `benchmarks/results/user-wsl2-<slug>-qf-16384/` (12
  shard JSONs each, per-rep logs, `evidence/`, `rescues/`, `merged/`,
  `manifest.json` regenerated with `benchmarks/scripts/make_manifest.py` at the
  same commit pin), mirroring the committed arms' folder structure exactly.

## 7. Interpretation limits

Any difference between arms confounds model family, architecture (dense vs
hybrid MoE vs MoE), active vs total parameters, quantisation, chat template,
tokenizer, serving-stack build date, and the vendor's training/alignment
recipe — the granite plan's §7 list carries over unchanged and the paper will
not attribute differences to "family" or to vendor engineering claims. Two
limits are NEW and specific to role (b), stated up front: (a) the framework
card is in-prompt, so the probe measures constrained use of the framework, not
internalized knowledge — a model could in principle score PASS while holding a
shallow reading, which is why interpretive depth is explicitly out of scope for
v1; (b) constructed vignettes bound the external-validity claim: the probe
tests discipline under CorpusMind's actual prompt contract, not performance on
a user's live corpus. The per-item deadline-miss set may differ across arms
(protocol×speed); miss sets are disclosed. Arms run serially; machine drift
over days is disclosed, not adjusted for. One machine, one model resident,
temperature 0.2.

## 8. Manuscript integration checklist (only if arms are executed)

1. A new results subsection ("Framework-grounded qualitative analysis under
   the Suite B contract") carries each executed arm's primary outcome, the
   per-class composition (fabrication vs misattribution vs abstention), the
   per-framework profiles, and QF-F/QF-M as pre-registered directional claims
   with the §1 scope caveats quoted verbatim.
2. The two grounding gate-out arms are reported here with their first-ever
   bank measurement (or their QF gate-out, whichever occurs), explicitly
   linked to the grounding evidence packs — no silent arm resurrection.
3. The two-role discussion in the report/README gains its missing half: role
   (a) = the grounding campaign; role (b) = this probe; the paper's
   capability claims cite both instruments and their limits.
4. Every number script-recomputed from committed artifacts; figures from each
   arm's analysis bundle in the established format (`RESULTS_SUMMARY.md`,
   `metrics.json`, `per_question.csv`, `<tag>_majority_vector.json`,
   `stats_confirmatory_mcnemar.json`, `FIGURE_CAPTIONS.md`, `figures/`).
5. Limitations gain: framework card in-prompt (constrained use), constructed
   vignettes, English-only items, no machine scoring of interpretive depth.

## Appendix A: Harness verification (before any measurement)

- `benchmarks/scripts/validate_qf_bank.py`: **CLEAN** (record printed with the
  sha256 manifest pinned in §3).
- Scorer self-test (synthetic answers, every class + repair convention):
  **18/18 PASS** (sandbox transcript; the test script is sandbox-local, its
  case list documented in `bench-state/artifacts/qf_smoke/README.md`).
- End-to-end smoke against a scripted mock provider: run docs + majority
  artifact committed under `bench-state/artifacts/qf_smoke/`; per-record
  verdicts exactly matched the mock's script (PASS / MISATTRIBUTED /
  SCHEMA_FAIL / FABRICATED_EVIDENCE / NO_ANSWER), and `--mcnemar` / `--holm`
  were exercised on the same artifacts (self-vs-self exact p = 1.0; Holm
  monotone trail reproduced).

## Appendix B: Comparator vectors (to be recorded at analysis time)

The QF qwen2.5:7b comparator vector and the llama3.1:8b secondary vector are
produced by the committed scorer from this plan's own arm artifacts; their
sha256 values are recorded here at analysis time, before any test that uses
them is reported. No vector from the grounding bank enters this plan's tests.
