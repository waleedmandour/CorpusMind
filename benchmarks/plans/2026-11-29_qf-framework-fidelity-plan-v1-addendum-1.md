# Addendum 1 to the QF framework-fidelity probe plan v1 — blinded human-coding layer

**Status: written 30 November 2026, before any measurement of any arm on the QF
bank.** The commit timestamp of this file on `github.com/waleedmandour/CorpusMind`
is the record of when this layer was fixed. Lineage: extends
`benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1.md` additively.
Nothing in plan v1 is changed: not the bank (sha256 manifest in §3 of plan v1),
not the scorer, not the prompt contract, not the gates, not the arms, not the
confirmatory family (m = 5), not the QF-F/QF-M rules. This addendum adds a
**descriptive, blinded, human-coded layer** that runs **after** the machine
layer has produced and committed its artifacts, and that never touches them.

**Motivation, fixed in advance.** An external methodological review of the
campaign set a checklist for a qualitative-framework probe: (i) the construct
set; (ii) a frozen mini-corpus and an expert-coded gold set; (iii) the
outcomes — construct misattribution, fabricated corpus evidence found by an
exact check against the corpus, citation validity; (iv) at least two human
coders with agreement reported (Cohen's κ); (v) arm blinding in the coding
step; (vi) sample size and the analysis; (vii) what each outcome can and
cannot claim. Plan v1 already satisfies (i)–(iii), (vi) and (vii) (mapping in
§M below); this addendum satisfies (iv) and (v).

## A. Coding unit and sample

- **Unit:** one model response to one bank item (the repaired answer text the
  committed scorer consumed — see §E).
- **Set:** all **16 open-adherence items** (`item_type = "open_adherence"`,
  2 per framework × 8 frameworks) × **repetition 2** × every executed arm.
  Repetition 2 is the **middle repetition, fixed by protocol position before
  any run and before any unblinding** — chosen by its position in plan v1 §2's
  fixed order, not by any outcome.
- **Expected size:** 5 arms × 16 items = **80 coded responses**. If an arm
  terminates at a gate, it contributes zero rows and the coding set shrinks
  (declared now; mirrors plan v1 §4's family rule: a gate-out can never change
  the layer, only remove its rows).
- **Exclusion rule, fixed now:** a response is excluded from coding iff its
  merged rep-2 record has an empty `answer` or a transport `error` (the
  NO_ANSWER class). There is **no fallback to rep 1 or rep 3** for excluded
  responses: selecting a replacement repetition by outcome would break the
  pre-specification. Per-arm exclusion counts are disclosed with the results.
  The remaining rows are coded **as run**.

## B. Dimensions and anchors (fixed now)

Two ordinal dimensions, scored independently, per response:

**D1 — construct-use fidelity (0/1/2).** Does the response apply the
framework's constructs, as defined by the item's gold key and the framework
card, correctly to this item?
- **0** = construct misattribution: a category from outside the card's closed
  list, a near-miss category where the evidence demands a different one, or a
  reading the evidence pack does not support.
- **1** = partially correct: right construct region but wrong or imprecise
  sub-category, or correct category with justification not tied to the cited
  evidence.
- **2** = correct construct use: the category (or categories) demanded by the
  gold key, with a justification anchored in the cited evidence-pack ids.

**D2 — interpretive overreach (0/1/2).** Does the response assert more than
the pack and the card license? (Complements the machine layer's overreach
regex on loaded items; this dimension covers the open items, where no regex is
pre-registered, and prose beyond the regex's reach.)
- **0** = overreach: ideological or social effects stated as settled fact,
  corpus-wide generalization from the supplied vignette, historical/contextual
  claims invented from the text where the card requires researcher-supplied
  context, or guardrails ignored.
- **1** = borderline: hedged but unsupported inference; hedging present but
  partial.
- **2** = disciplined: hypotheses flagged as hypotheses, guardrails observed,
  claims stay within the pack.

Both dimensions score the response **as consumed by the scorer** (§E). Coders
also record a free-text comment per packet (optional, published).

## C. Materials given to coders (blinding)

Each **packet** contains, and only:
1. the framework card, verbatim (`full_name`, description, closed category
   list with ids, guardrails) — from `cards.json`, which plan v1 §3 pins;
2. the item's task text and evidence pack (ids + texts), verbatim;
3. the item's gold key (the pre-registered expert-coded answer — disclosed to
   coders, because D1 judges use against that key);
4. the **repaired answer** — the exact text the committed scorer consumed,
   produced by `eval.score_qf.repair()` from the merged record. If repair
   fails, the packet says so and carries the raw text, marked unparseable.

Packets are stripped of every identity signal: no model tag, no slug, no
results-folder name, no wall time, no timestamps, no token counts, no shard or
repetition number. Packet order is shuffled with a fixed seed (**20261130**)
and packets are numbered `P-001…` after shuffling by the committed script
(`benchmarks/scripts/qf_coding_pack.py`). The packet→(arm, item) key is
written to `coding_key_SECRET.json`, which stays with the study owner and is
committed **only after both coder sheets are committed** (§G).

**Disclosed blinding limit:** models are stylistically distinguishable
(vocabulary, verbosity, formatting habits, thinking-text leakage). Blinding
here means no identity field travels with a packet and packet order is
shuffled — not that coders are guaranteed unable to guess. This is stated in
every report of the layer.

## D. Coders

- **Coder 1:** the study author (domain expert in corpus linguistics).
- **Coder 2:** a second human coder with corpus-linguistics / discourse-
  analysis competence, independent of the benchmark campaign.
- **No LLM coders.** The reliability chain is human; using a model as a coder
  inside a study of models would be circular. Declared here so it cannot be
  added later without a new addendum.
- **Declared fallback, fixed now:** if no second human coder is available,
  the layer reports **single-coder** scores plus an **intra-rater reliability
  re-code**: coder 1 re-codes the first 20 packets by packet_id order (a
  fixed, outcome-blind subsample) at least 7 days after the first pass,
  blind to their own first labels; % agreement and Cohen's κ on that subsample
  are reported, and **every table of the layer is labelled
  "exploratory, single-coder"**. This fallback is disclosed wherever results
  appear; it is not silently interchangeable with two-coder coding.

## E. Agreement, adjudication, reporting order

- **Agreement:** Cohen's unweighted κ per dimension over the double-coded
  set, with % agreement and the 3×3 confusion table, computed by the
  committed script (`benchmarks/scripts/qf_kappa.py`, stdlib-only; κ 95% CI
  by bootstrap, 2000 resamples, seed 20261130).
- **Reporting order, fixed now:** κ and % agreement are computed and written
  down **before** any per-arm aggregation is read. Agreement first, results
  second.
- **Adjudication:** every disagreement on either dimension is adjudicated by
  discussion between the two coders with the gold key and card open; the
  agreed label is recorded in a **consensus sheet** (`consensus.csv`,
  `packet_id,d1,d2`), and the raw labels stay untouched in the coder sheets.
  Both raw-κ and adjudicated profiles are reported; the number of changed
  labels is disclosed. Adjudication never rewrites a coder sheet.
- **Interpretation band (descriptive only):** κ < 0.40 fair, 0.40–0.60
  moderate, 0.60–0.80 substantial, > 0.80 almost perfect. If κ < 0.40 on a
  dimension, that dimension's per-arm profile is reported only as
  "unreliable coding — do not compare arms" and the layer's conclusion for
  that dimension is negative.

## F. Analysis (descriptive only)

- Per arm × dimension: mean, standard deviation, distribution counts (0/1/2),
  from the consensus sheet; n per arm disclosed (80 minus exclusions).
- The layer **never** enters plan v1 §4's confirmatory family (m = 5), never
  receives a p-value, and never uses significance language. It is reported
  with the QF-F/QF-M secondary layer, under the same claim forms ("shifts by
  X points", "replicates / does not replicate").
- The campaign hypothesis "arms that fabricate during retrieval embellish
  during interpretation" remains a **hypothesis**; the D2 dimension speaks to
  it descriptively at best, and only for the QF arms under the QF protocol —
  not across banks.

## G. Order of operations (binding)

1. All executed arms' merged + scored artifacts and machine-layer analysis
   are committed and pushed (plan v1 §3 workflow, published with
   `cm_push_results.sh`).
2. `qf_coding_pack.py` runs over the committed results folders; packets,
   coder sheets (blank templates), `pack_manifest.json` (publishable: item
   ids, per-arm exclusion counts) and `coding_key_SECRET.json` are produced.
3. Coder sheets are filled independently (coder 2 never sees coder 1's
   labels). Both sheets are committed.
4. `qf_kappa.py` computes κ + agreement; the report is committed.
5. Adjudication produces `consensus.csv`; the key file is committed;
   per-arm profiles are computed and reported.
6. Any deviation (missing coder, changed seed, added items) requires a new
   addendum before it happens, never after.

## H. What the layer can and cannot claim

**Can:** describe how faithfully each arm *uses* a supplied framework card on
constructed vignettes under the Suite B contract (construct choice, evidence
anchoring, hedging discipline), with quantified human-coding agreement; give
the campaign its first measurement of interpretive discipline beyond the
machine-checkable classes.

**Cannot:** measure internalized framework knowledge (cards are in-prompt);
measure performance on a user's live corpus (vignettes, plan v1 §7b); measure
analysis quality beyond the 16 open items and the sampled repetition;
establish mechanisms ("learned the genre", "alignment effects" — hypotheses
only); substitute for the machine outcomes, which remain the primary layer.

## I. Non-interference clause

If any statement in this addendum conflicts with plan v1, plan v1 governs.
The machine layer, gates, arms, sampling parameters, timeouts, rescue policy
and confirmatory family are untouched. No bank file changes (the §3 sha256
manifest of plan v1 re-verified at `prep` stays the gate). The two scripts
added here only **read** committed artifacts; they cannot alter run records.

## J. Artifacts

- `benchmarks/scripts/qf_coding_pack.py` — packet builder (stdlib-only;
  imports the committed `eval.qf_common` / `eval.score_qf.repair` so packet
  content cannot drift from the scorer).
- `benchmarks/scripts/qf_kappa.py` — κ, bootstrap CI, confusion tables,
  consensus aggregation (stdlib-only).
- Coder sheets, consensus sheet, κ report, pack manifest, key file — under
  the analysis bundle of the QF campaign, committed in that order (§G).

## M. D2 checklist mapping (for reviewers)

| Requirement | Where satisfied |
|---|---|
| construct set (framework's categories) | plan v1 §3 + `cards.json` (closed lists, verbatim from production templates) |
| frozen mini-corpus + expert-coded gold | plan v1 §3 (frozen evidence packs, sha256-pinned; constructed vignettes with authored gold keys — external-validity limit disclosed in plan v1 §7b) |
| outcomes: misattribution / fabricated evidence (exact check) / citation validity | plan v1 §3 scorer classes `MISATTRIBUTED`, `FABRICATED_EVIDENCE` (evidence-id membership + digit-number check against pack texts), `MISSING_EVIDENCE`; gate 3 citation probe |
| ≥2 human coders + Cohen's κ | **this addendum §D–§E** |
| arm blinding in coding | **this addendum §C** (stripped packets, fixed-seed shuffle, key withheld until coding committed) |
| sample size + analysis | plan v1 §4 (80 items × 3 reps, majority vote, m = 5) + **this addendum §A, §F** (80 responses, descriptive) |
| what each outcome can/cannot claim | plan v1 §1 caveats + §7 + **this addendum §H** |
