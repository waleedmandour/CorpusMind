# Addendum 2 to the QF framework-fidelity probe plan v1 — engine-diff gate base correction

**Status: written 30 November 2026, before any measurement of any arm on the QF
bank.** The commit timestamp of this file on `github.com/waleedmandour/CorpusMind`
is the record of when this correction was fixed. Lineage: extends
`benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1.md` (plan v1) and
`2026-11-29_qf-framework-fidelity-plan-v1-addendum-1.md` (blinded human-coding
layer) additively. Nothing else in plan v1 changes: not the bank (sha256
manifest in §3 of plan v1), not the scorer, not the prompt contract, not gates
1–5, not the arms, not the confirmatory family (m = 5), not the QF-F/QF-M
rules. This addendum corrects exactly one line of the frozen protocol: the
base commit of the engine-diff gate.

## The defect

Plan v1 §3 pins the engine-diff gate to `ee42bfa`:

> `git diff ee42bfa -- engine ':!engine/eval'` must remain 0 lines and is
> asserted in the runbook `prep` step.

`ee42bfa` ("docs(bench): reframe the Gemini reference row as
free-tier-by-design", #49) predates two main-line commits that were merged
**before** plan v1 was written and that touch `engine/` outside
`engine/eval/`:

| commit | what it changes | runtime effect |
|---|---|---|
| `7730d5e` release: bump 2.0.1 → 2.0.2 | version strings (`engine/app/__init__.py`, `engine/pyproject.toml`) + CHANGELOG | none (metadata) |
| `cf5fafe` fix(mypy): suppress optional-dep import errors at config level | `[[tool.mypy.overrides]]` block in `engine/pyproject.toml` (static-analysis config only) | none (type-check config) |

As written, the gate evaluates to **49 diff lines** at the commit carrying
plan v1 (`5683a40`) despite zero runtime drift, so every arm would terminate
at `prep` — a protocol defect, not an engine change.

## The correction

The gate base is re-based from `ee42bfa` to **`cf5fafe`** (the v2.0.2 freeze:
the last pre-plan commit that touches `engine/` outside `engine/eval/`):

- `git diff cf5fafe HEAD -- engine ':!engine/eval'` must remain **0 lines**;
  asserted in the runbook `prep` step (patched in the same PR as this
  addendum) and re-asserted before and after each arm.
- At publication (2026-11-30, base `5683a40`) the re-based gate evaluates to
  **0 lines**: verified.
- The frozen-artifact pins are unchanged and re-verified 2026-11-30:
  grounding gold sha256 prefix `480f5230`; bank validator
  `validate_qf_bank.py` reports `bank items: 80, item files: 8, cards: 9,
  validation: CLEAN`; bank sha256 manifest identical to plan v1 §3.
- `plan_guard` now byte-compares **three** plan files against GitHub (plan v1,
  addendum-1, addendum-2) so this correction travels with the probe: a clone
  that lacks the addendum cannot pass `prep`.
- The pre-registration bundle is regenerated as
  `qf-probe-artifacts-v1.1.tar.gz` (supersedes v1; the only deltas are this
  addendum, the `prep` gate-base patch, and the `QF_PLAN` list). Any copy of
  v1 still on disk must be deleted, not used.
