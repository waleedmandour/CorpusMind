# User-run Tier B — granite4:tiny-h @16384, Windows 11 + WSL2 (Ubuntu 24.04)

Co-primary **Arm B** of the granite arms plan v1
(`benchmarks/plans/2026-11-27_granite-arms-plan-v1.md`, pre-registered at commit
`10cd145` before any measurement; plan sha256 `1bf8a7f3…` pinned in
`evidence/plan_sha256.txt`). Arm A (`granite3.3:8b`) terminated at gate 2 the
same morning with its evidence pack and no measurement — see
`../user-wsl2-granite3.3-8b-16384/`.

## What is here

- 12 shard JSONs (`g4t_16k_r{1,2,3}_shard{1..4}.json`) — three repetitions ×
  four disjoint shards of 20, union G-001..G-080 per rep; byte-identical to
  what the harness wrote (sha256 per file in `manifest.json`).
- `merged/` — validator-built merges and repo-scorer verdicts of record
  (`*.scored.json`), plus the rescue-applied variants
  (`g4t_16k_r{2,3}_rescue_applied(.scored).json`) required by plan §3 after the
  two clean G-063 rescues (as-run NO_ANSWER stays the verdict of record; the
  rescues change G-063 NO_ANSWER → MISSING_NUMBER and no PASS count).
- `analysis/` — the analysis bundle in the established format
  (`RESULTS_SUMMARY.md`, `metrics.json`, `per_question.csv`,
  `g4t_majority_vector.json`, `stats_confirmatory_mcnemar.json`,
  `stats_descriptive_ci_contrasts.json`, `scorer_diff.json`,
  `FIGURE_CAPTIONS.md`, `figures/fig1..fig7` PNG+PDF), plus the 2026-11-29
  cross-model comparison layer (`CROSS_MODEL_COMPARISON.md`,
  `FIGURE_CAPTIONS_CROSS_MODEL.md`, `cross_model_summary_table.csv`,
  `cross_model_majority_vectors.csv`, `cross_model_category_means.csv`,
  `figures/fig8..fig12` PNG+PDF) comparing this arm against the committed
  `qwen2.5:7b` and `llama3.1:8b` bundles, plus the 2026-11-29 all-models
  layer (`ALL_MODELS_COMPARISON.md`, `FIGURE_CAPTIONS_ALL_MODELS.md`,
  `all_models_summary_table.csv`, `all_models_verdict_matrix.csv`,
  `all_models_category_means_16384.csv`, `figures/fig13..fig17` PNG+PDF)
  covering every LM artifact in the campaign — the CI qwen2.5:3b/1.5b rows
  (@16384 and TRUNCATED-CONTEXT @4k), the granite3.3:8b and gemma4:e4b
  gate-out evidence, and the pending gemini-3.8-flash reference row
  (5/80 banked). Every number is
  script-recomputed from the committed artifacts with assertion
  cross-checks against the committed analysis; the repo scorer re-run in the
  analysis environment reproduces all 240 committed verdicts exactly.
- `evidence/` — gates 1–5 record (`notes.txt`), `/api/show` + `ollama show/ls`
  + modelfile + pull record (digest `566b725534ea` == published tag hash),
  host snapshot, pip freeze, ollama server segment, truncation gate
  (0 matches per rep; the gate-4 self-test log archived separately), plan pins,
  runbook (`cm_arm.sh`), validator log from the run machine and a fresh-clone
  validation log from origin/main (`validator_log_fresh_main.txt`;
  STRUCTURAL: PASS under the committed validator fix in
  `scripts/validate_user_run.py`, disclosed pre-fix in
  `validator_patch.diff`).
- `rescues/` — the two G-063 rescue records (reps 2–3), kept per plan §3.
- `logs/` — per-repetition harness logs, rescue logs, probe logs.
- `manifest.json` — full-folder sha256 manifest (make_manifest.py; commit pin
  `5a5e43fa0c9e6a903dc06f79579b732a9f666bca`, the engine commit under test).

## Headline (repo scorer, as-run; see analysis/RESULTS_SUMMARY.md)

- Per-repetition PASS 28 / 23 / 22 of 80; majority (PASS in ≥2 of 3) **24/80**.
- HALLUCINATED share of attempts 33.7% / 45.0% / 42.5% (mean 40.4% vs qwen 41.7%,
  llama 30.4%); pre-registered H-H separation rule **not met** against either
  comparator (36 ≥ 31 and 36 ≥ 23), assessed descriptively, all four (X, C)
  cells disclosed in `analysis/stats_descriptive_ci_contrasts.json`.
- Confirmatory exact McNemar vs the pinned qwen2.5:7b majority vector:
  b = 14, c = 10, raw p = 0.541 — no detectable difference at n = 80 (never
  evidence of equivalence; plan §4). Cross-model reading, figures fig8–fig12
  and the reviewer tables: `analysis/CROSS_MODEL_COMPARISON.md`.
- Turn-1 prompt ≈ 5,333 tokens (granite-4.0-h-tiny tokenizer) vs the ~5,221
  qwen precedent; truncation gate 0 matches on both patterns in every rep.
