# CorpusMind v2.0.14-rc4 — Pre-release notes

**Pre-release — AI assistant context-window management ("shrink, never
throw").** The files carry `2.0.14`; the tag and this GitHub pre-release
carry `v2.0.14-rc4` (the pre-release marker lives in the tag, where it
sorts after the released 2.0.13, and Tauri's Windows MSI target needs a
numeric product version).

rc4 supersedes rc3 with the field-report fix below. The statistics,
tokenizer, stored token output and the rc3 "Results on screen" grounding
contract are unchanged; everything else is about how the assistant handles
LARGE corpus data in its prompt.

## Field report fixed: "the prompt is longer than the context length"

rc3 users with large corpora saw grounded turns die as:

    HTTP 502: Model call failed: [ollama] tool-call request failed:
    Client error '400 Bad Request' ... server said: {"error":{"message":
    "the prompt is longer than the context length currently available to
    the model; shorten the prompt, ..."}}

Root causes (all fixed):

1. **The prompt was never bounded.** The assistant stacks the base
   instructions, the live corpus snapshot, metadata context, the UI
   context, the "Results on screen" panel block (up to 50 markdown rows —
   a wide KWIC table alone can reach 30-40k characters), the replayed
   conversation history (previously ALL of it, unbounded), deterministic
   concordance samples and up to three rounds of tool results.
2. **The overflow was retried with the same oversized messages.** On a
   context-length 400 the provider dropped the TOOL payload but kept the
   conversation — the retry 400'd identically and surfaced as a bare 502.
   Worse, the native /api/chat failure fell back to /v1/chat/completions,
   which **cannot set num_ctx at all** (Ollama serves the model's small
   default there), so the second attempt had LESS room than the first.
3. **num_ctx was a fixed 8192** regardless of the machine's RAM or the
   model's trained context.

## What rc4 does — degrade the data, never the turn

- **Hardware-aware context window.** The engine now detects the desktop's
  RAM (psutil) and resolves Ollama's `num_ctx` from a conservative ladder
  (≥16 GB → 16384, ≥8 GB → 8192, ≥4 GB → 4096, less → 2048), clamps it to
  the model's TRAINED context (read from `/api/show`, 5-minute cache), and
  still honours `CORPUSMIND_OLLAMA_NUM_CTX` as a manual override. The
  resolved profile is logged when it changes ("num_ctx=16384 (auto: 32 GB
  RAM)") and exposed on `GET /system/providers` as `context_window`.
- **Deterministic prompt fitting before EVERY model call.** A
  never-throwing fitter (`ai/context_window.py`) keeps the prompt inside
  the resolved window: tool-result payloads are reduced to their top rows
  (with an explicit "_trimmed — the rows shown are the top-ranked ones"
  note), the prompt's DATA appendices (Results on screen, snapshots, UI
  context) trim from the tail so the top-ranked rows and the header lines
  (feature / settings / scope / totals) survive, and only then are the
  OLDEST conversation turns dropped. The last user message, the base
  instructions and the fresh tool evidence are always protected.
- **"Read the top 20/50 records" is now the contract.** When the data is
  too large the assistant reads the top rows and says how many were
  omitted — instead of throwing. The "Results on screen" block is adaptive
  by itself (50 → 25 → 12 → 6 rows by size) before the fitter ever runs.
- **Overflow 400 → shrunk retry, on every path.** Native /api/chat retries
  the SHRUNK prompt natively (which honours num_ctx) before any /v1
  fallback is considered; the /v1 tool path shrinks and retries WITH tools
  first (the old no-tools retry stays as the last resort for genuine
  schema rejections); LM Studio and cloud gateways get the same
  shrink-and-retry once. A residual overflow now answers with actionable
  advice (start a new conversation / pick a larger-context model) instead
  of a raw server body.
- **Honest history bounds.** Replayed history is capped (most recent 20
  turns) and the prompt declares omissions ("N earlier conversation
  message(s) were omitted …"); when the fitter had to drop older turns the
  ANSWER says so in a closing note. The model can never pretend to
  remember what it cannot see.

## Verification

- Engine: 156 tests across the 12 AI/assistant suites green, including 20
  new `test_v214_context_window.py` tests (estimator, ladder, clamp,
  fitter stages, provider shrink-retries on native and /v1, end-to-end
  120-row snapshot + 30-turn history fitting). Ruff clean; source guards
  PASS; mypy strict regression gate PASSES with the TOTAL error count DOWN
  11 (2164 → 2153 — the new module is typed clean; `ai` −4, `api` −3).
- No statistics, tokenizer or grounding-contract behaviour changed: the
  rc3 suites (`test_v214_results_on_screen`, `test_v208_grounded_ai`, …)
  pass unchanged.
