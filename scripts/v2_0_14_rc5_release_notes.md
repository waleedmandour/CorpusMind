# CorpusMind v2.0.14-rc5 — Pre-release notes

**Pre-release — AI assistant TIME budget ("stretch and degrade, never
die") + Method Report in the sidebar.** The files carry `2.0.14`; the
tag and this GitHub pre-release carry `v2.0.14-rc5` (the pre-release
marker lives in the tag, where it sorts after the released 2.0.13, and
Tauri's Windows MSI target needs a numeric product version).

rc5 supersedes rc4. rc4 fixed the SIZE budget ("shrink, never throw");
rc5 adds the TIME budget, which the same field report exposed — the two
are coupled. The statistics, tokenizer, stored token output, the
grounding contract and every rc4 shrinking behaviour are unchanged.

## Field report fixed: ReadTimeout 502s and "the assistant only reads metadata"

Windows users on CPU-only Ollama (small models, e.g. 1.7B) saw grounded
turns die as:

    HTTP 502: {"detail":"Model call failed: [ollama] chat request
    failed: ReadTimeout: "}

…and on the turns that DID answer, the assistant often read only the
corpus metadata instead of the data. Small models (1.7B) "never worked"
at all.

Root causes (all fixed):

1. **The native tools path ran on the RAW per-call timeout.** rc4
   extended the read window only on the tool-less plain path; every
   tool-SELECTION call still used the raw 60 s default. On a CPU, the
   tools pass is the LONGEST call (28 tool schemas + the biggest
   prompt), so every tool-selection call timed out while tool-less turns
   survived — the user experienced exactly that as "it only reads
   metadata".
2. **Cold model load counted against the first call.** The first call
   after Ollama (re)starts spends 30-120 s just loading the model; the
   read window was spent before a single token was generated.
3. **CPU prefill at rc4-sized windows is minutes, not seconds.** rc4's
   RAM ladder can resolve num_ctx=16384; on a CPU-only laptop prefill
   grows linearly with the window and alone can exceed any sane timeout.
4. **num_predict=2048 decodes for 80-250 s on CPU** — even when prefill
   finished, the decode outlived the window.
5. **httpx timeouts stringify empty** ("ReadTimeout: " with no detail),
   so the surfaced 502 carried no actionable information.

## What rc5 does — stretch and degrade, never die

- **ONE local read timeout everywhere.** A single knob
  (`CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S`, default 120 s) is honoured by
  the native /api/chat tools path, the tool-less plain path and the /v1
  compat path alike. ReadTimeouts now surface a friendly, actionable
  error on every path (no more bare "ReadTimeout: ").
- **Cold-start warm-up.** The provider checks `/api/ps` (cheap GET,
  60 s cache); when the model is not resident it pays ONLY the load time
  with a 4-token `/api/generate` ping, so the real call's read window is
  spent entirely on prefill+decode. The assistant also warms the model
  up once per turn, before pass 1 (duck-typed, best-effort — it can
  never break a turn).
- **CPU-inference clamp.** When `/api/ps` shows the model resident in
  system RAM (GPU offload not in use), `num_ctx` is capped at 8192:
  prefill grows linearly with the window and 16k on an iGPU laptop is
  minutes. `CORPUSMIND_OLLAMA_NUM_CTX` bypasses the clamp by design.
- **Small-model decode cap.** Models of ≤~3B parameters (read from the
  shared `/api/show` probe's `general.parameter_count`, with a
  name-regex fallback) get `num_predict` ≤ 1024, so their answers decode
  inside the read window.
- **TIME-aware degrade on the tools pass.** When the tool-SELECTION
  call cannot finish in time (or still overflows context), the engine
  runs the planner's tools deterministically — the ENGINE executes them,
  which is instant — and re-asks WITHOUT the tool surface. The turn
  lands grounded instead of surfacing a bare 502. Connection and auth
  errors still raise their actionable 502; they are not degraded.
- **Selection decodes are capped.** Tool-SELECTION passes run with
  `max_tokens=1024` (selection never needs 2048); the synthesis pass
  keeps the provider default so ANSWERS are never cut mid-sentence.
- **No drift between layers.** The assistant's per-round tool timeout
  sources the same env var as the provider's wire timeout.
- **Realistic deadlines.** The overall engine deadline for an assistant
  turn is 180 → 420 s and the web client's deadline 200 → 450 s, so
  rc4-sized prompts on CPU can complete TWO grounded calls inside one
  turn, and the engine's deadline-recovery payload always arrives at the
  client first.

## Also in rc5

- **Method Report has its own sidebar entry.** The methods-section PDF
  export used to live only as a "Methods PDF" button inside the Keyness
  view toolbar — effectively invisible. It is now a sidebar destination
  (Overview group, next to Home) with a dedicated view: a plain-language
  explanation of what the auto-drafted PDF contains (methods paragraph,
  statistical formulas + citations, reproducibility recipe, AI usage
  disclosure, human verification), a one-click export for the ACTIVE
  corpus, an empty state that routes to corpus selection, and full
  English + Arabic catalogue keys. The original Keyness toolbar button
  remains as a contextual entry.
- **Citable texts report the RUNNING version.** The auto-drafted Methods
  Section PDF hardcoded "CorpusMind v0.1.16" and the AI usage disclosure
  hardcoded "v0.1.17" — July-era versions in texts meant to be cited
  verbatim in manuscripts. Both now interpolate the running app version
  and can never drift again.

## Verification

- Engine (CI, Python 3.12): **1532 passed, 3 skipped** — including the
  two end-to-end grounding tests that had failed on the rc4-tip CI run
  (a strict test double rejected the new `max_tokens` kwarg; duck-typed
  doubles now tolerate provider-level extras like the other ten). The
  full AI-suite battery passes — 219 tests across the 12 AI/assistant
  suites, including the 18 `test_v215_local_time_budget.py` tests that
  pin every piece of this release (single read-timeout knob, warm-up,
  CPU clamp, small-model cap, TIME-aware degrade, selection decode cap,
  deadline recovery). Ruff clean; source guards PASS; mypy strict
  regression report: no regression from baseline. Web (CI, Node 20):
  build + `tsc --noEmit` clean, 90/90 vitest.
- The rc3/rc4 suites (`test_v214_context_window`,
  `test_v214_results_on_screen`, `test_v208_grounded_ai`, …) pass
  unchanged — no statistics, tokenizer or grounding-contract behaviour
  changed.
