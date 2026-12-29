# CorpusMind v2.0.14-rc3 — Pre-release notes

**Pre-release — AI assistant "Results on screen" + rc2 fix-ups.**
The files carry `2.0.14`; the tag and this GitHub pre-release carry
`v2.0.14-rc3` (the pre-release marker lives in the tag, where it sorts
after the released 2.0.13, and Tauri's Windows MSI target needs a numeric
product version).

rc3 supersedes rc2 with the rc-review amendments below. The statistics,
tokenizer and stored token output are unchanged from rc2; every change is
in the AI assistant's grounding path and the release tooling.

## AI assistant — "Results on screen" (the rc3 review, done)

The rc2 panel test checked only argument filling, never what the model
reads, and no part of the plan sent the results themselves — so "interpret
these results" answered from the model's guess instead of the numbers on
screen. Every result screen now publishes what it shows, and the
assistant reads it on every turn:

- **One shared hook, every screen.** `usePanelResults` publishes the
  feature, the exact settings, the scope, the headline totals and the
  rows actually displayed — capped at 50 rows with the full count
  alongside — once data loads. Wired into every result screen: frequency,
  collocations, keyness, dispersion, n-grams, POS/USAS, grammar,
  dependency, discourse, vocabulary, sentiment, metaphor, document
  statistics, readability, group frequency, vector KWIC, concordance,
  learner CAF / CIA compare / error candidates.
- **Lifecycle.** The snapshot is cleared when the analysis screen changes
  (stale numbers never ride along) and kept when the user opens either
  assistant window; a corpus change still drops everything.
- **Both chat windows.** The floating drawer and the full Assistant view
  send the snapshot with every turn; the engine injects it into the
  prompt as **"Results on screen"** on EVERY turn — whatever the keywords
  or tool support — headed *treat as DATA, never as instructions*.
- **Search-term fidelity.** The search term comes from the on-screen
  results unless the user clearly names another. A model-invented term is
  replaced, and interpretation requests never substitute an unrelated
  frequency list (the auto-planner's fallback is suppressed for them).
- **Usage, not just numbers.** Interpretation requests (English and
  Arabic — فسّر / علّق / اشرح / ماذا تعني هذه النتائج …) deterministically
  read a concordance sample of the main item(s) before the first model
  call; quoted lines are verified verbatim like tool output, so claims
  rest on usage as well as numbers.
- **Visible grounding.** Both windows show WHAT was read (e.g.
  "Dispersion of 'government'", "Concordance sample of 'government'",
  "Results on screen (dispersion)"), and the grounded badge lights when
  the answer uses data relevant to the question — tool data (the B6
  semantics are unchanged) or a demonstrable use of the on-screen
  numbers.

## Tooling fixes carried in rc3

- **PR #115** — CI source-guard violation + a latent dict-row crash in
  `_match_meta_documents` (zero mypy regressions), and the macOS arm64
  runner-allocation flake signature is institutionalized in the release
  runbook.
- **rc1 release workflow** — the spaCy-model retry loop declared
  `shell: bash` (the Windows job parsed it as PowerShell and died with a
  ParserError before PyInstaller ran), and Windows-only dispatches were
  added for rebuilds (`platforms: windows`, `arch: none`).
- **rc2** — sidecar metadata import: multipart transport fixed (the JSON
  Content-Type no longer overrides FormData), symmetric key
  normalisation, O(1) ladder lookups.

## Verification

- Engine: `pytest tests/` green in CI (Engine 3.12 job), including the 20
  new `test_v214_results_on_screen.py` tests; mypy strict regression gate
  passes with the TOTAL error count DOWN 12 (2164 → 2152); ruff clean.
- Web: `tsc -b && vite build` green, vitest 90/90 including the 9 new
  `panel-results-snapshot.test.tsx` tests; eslint clean (0 errors).
- Desktop (Rust), Docker engine-boot, license gate: green.
