# FIGURE_CAPTIONS_ALL_MODELS — fig13..fig17 (all-models layer, 2026-11-29)

All figures rendered from `all_models_databook.json` (76 asserted checks against
the committed artifacts). PNG + PDF side by side.

- **fig13_all_models_pass_rates** — PASS rate over the 80-question bank for
  every measured configuration, grouped by protocol tier: Tier-B user runs
  @16384 (3 reps; per-repetition dots + majority-vote diamond with Wilson 95%
  CI), CI single runs @16384, and the CI @4096 TRUNCATED-CONTEXT rows (gray;
  Ollama 4k server-default truncation, F7 confound). The three non-measured
  artifacts appear as gate/pending markers: granite3.3:8b (gate-2 out, 0 tool
  calls 3/3), gemma4:e4b (gate-2 out, thinking text 3/3), gemini-3.8-flash
  (reference row pending, 5/80 banked).

- **fig14_all_models_halluc_16384** — HALLUCINATED verdict share of attempts
  (%) at 16384 context only: the pre-registered H-H metric. User arms show
  three per-repetition dots with the 3-rep mean bar; CI arms are single runs
  (squares). Dotted reference line = qwen 3-rep mean 41.7%. The H-H separation
  rule is NOT MET for granite4:tiny-h against either comparator (max 36 vs
  qwen min 31, llama min 23); the CI arms are outside the pre-registered H-H
  family and are shown descriptively.

- **fig15_all_models_composition_contexts** — five-class verdict composition
  (PASS / MISSING_NUMBER / HALLUCINATED / TRAP_FAILURE / NO_ANSWER) as shares
  of the 80-question bank for nine measured rows: the three user arms
  (3-rep means), the two CI arms at 16384, and the four truncated-context row
  groups at 4096 (labeled TRUNC-CTX). The 4k→16k shift (more PASS, fewer
  MISSING_NUMBER at 16k) is the F8 context effect; the @4k rows measure
  context sensitivity under truncation, not model capability.

- **fig16_all_models_evidence_map** — evidence-status map: measured question
  attempts per model artifact in the committed record, segmented by protocol
  (@16384 user 3-rep = 240, @16384 CI n=1 = 80, @4096 truncated = 240 per
  small model, 5-question diagnostic slices, cloud banked slices). Gate-out
  artifacts (granite3.3:8b, gemma4:e4b) carry zero bank measurements and are
  annotated as such; gemini-3.8-flash shows its 5 banked slices only.

- **fig17_all_models_category_16384** — per-category PASS profile at 16384
  context: 14 bank categories × 5 measured arms (user arms = 3-rep means, CI
  arms = single runs; white vertical line = user/CI tier boundary). Category
  sizes (n) on the y-axis; cells are mean pass rates. Shared strengths
  (sentiment, pos_grammar), family-specific fingerprints (kwic qwen,
  dispersion qwen/llama, discourse llama, register/collocation/corpus_stats
  granite4), and near-universal failures (cql, diversity, arabic_tools).
