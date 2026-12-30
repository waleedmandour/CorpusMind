# CorpusMind v2.0.14-rc6 — Pre-release notes

**Pre-release — progressive assistant streaming ("show the words as they
decode") + the keep_alive fix.** The files carry `2.0.14`; the tag and
this GitHub pre-release carry `v2.0.14-rc6` (the pre-release marker
lives in the tag, where it sorts after the released 2.0.13, and Tauri's
Windows MSI target needs a numeric product version).

rc6 supersedes rc5. rc5 made grounded turns SURVIVE on CPU-only Windows
boxes ("stretch and degrade, never die"); rc6 changes what the waiting
FEELS like. The statistics, tokenizer, stored token output, the
grounding contract, every rc4 shrinking behaviour and every rc5 TIME
budget are unchanged.

## Field report: "the assistant works now, but it is slow"

After rc5 the assistant answers correctly on CPU-only machines — but a
grounded turn makes 2-3 model calls and each one prefills for 40-150 s
and decodes for 1-4 min. For the whole time the UI showed a static
"Thinking…". CPU prefill/decode is hardware-bound: the code cannot make
a 1.7B model fast. So rc6 does what every other LM platform does —
the answer text arrives word by word WHILE it decodes, with a live
status line for the stages in between.

## What rc6 does — progressive streaming, like other LM platforms

- **The provider streams the SAME native request.** `OllamaProvider.chat`
  gains `stream_cb`: when wired, the identical /api/chat request opens as
  a stream (`stream:true`) — payload otherwise unchanged (num_ctx, think,
  keep_alive identical), shrink-retry semantics untouched (a 400 or
  connect failure arrives before any token). Content deltas are forwarded
  as they decode; streamed tool-call argument fragments are re-assembled
  into the exact non-streamed raw shape, so the assistant's tool-call
  parsing is untouched (including two sequential same-name calls).
  `stream_cb=None` keeps the byte-identical rc5 wire — regression-guarded.
- **Streamed read timeouts keep the rc5 wording** — the same
  path-specific, knob-naming error ("while selecting tools for this
  turn" vs the plain path). A failing consumer callback never corrupts
  or kills the turn: the accumulated text still lands in the answer.
- **The assistant emits stage events.** `answer(emit=…)`: planning →
  grounding → writing, one tool event per executed tool, `stream_start`
  before every user-facing model call, deltas wired ONLY into
  OllamaProvider (duck-typed providers — LM Studio, cloud, test doubles —
  keep their exact call signature). A dead sink can never break a turn;
  non-SSE turns are byte-identical to rc5.
- **`POST /api/v1/ai/chat/stream` — the SSE twin of POST /chat.** Same
  preflight, same overall deadline with the SAME deadline-recovery (a
  deadline hit after persistence delivers the recovered answer as `final`
  with `partial:true` — identical to POST /chat), same error classes
  (delivered as events the client renders inside the conversation), same
  student-mode audit. A 15 s heartbeat (`ping`) flows during silent
  prefills; a client disconnect cancels the model work.
- **Web: live status line + growing draft.** The Assistant view and the
  floating assistant show "Planning… / Running corpus tools — <tool> /
  Writing the answer…" and the answer draft as it decodes (blinking
  caret); the verified final turn replaces the draft when it lands. The
  JSON endpoint stays as an automatic fallback — used ONLY when the
  engine predates the /chat/stream route, never mid-stream (the user
  message is already persisted; re-sending would duplicate it).
- **Speed fix that was hardware-adjacent after all: keep_alive 5 m →
  30 m.** The old default unloaded the model after a short pause, and
  the NEXT turn paid the full cold load (30-120 s on Windows) again —
  felt exactly as "the assistant got slow between questions". Every
  /api/chat call pins the model anyway; Ollama still evicts under RAM
  pressure, and `CORPUSMIND_OLLAMA_KEEP_ALIVE` still wins.

## Why not "just make it faster"?

The review quantified the turn: warm-up is already cached (60 s `/api/ps`
window, once per turn), tool-selection decodes are already capped at
1024 tokens, the CPU num_ctx clamp and small-model decode cap already
 shave the prefill/decode, and the two model calls per grounded turn are
the minimum the grounding contract allows. What remained was hardware
(prefill/decode on CPU) — so the fix is honesty about progress: stages,
tool names, and words on screen while they generate, plus keep_alive so
the gap BETWEEN questions stops re-paying the cold load.

## Verification

- Engine (CI, Python 3.12): 1532 + 12 new = **1544 passed, 3 skipped** —
  the new `test_v215_chat_streaming.py` (12 tests) pins the provider
  contract (deltas, fragment re-assembly incl. two same-name calls,
  non-streamed regression, timeout wording parity, dead-consumer safety),
  the assistant emit plumbing (stages, stream_start, deltas, duck-typed
  providers never see stream_cb) and the SSE endpoint (stage → final;
  errors as events; no heartbeat on fast turns). Ruff clean; source
  guards PASS; mypy strict regression report: no regression from
  baseline (a +5 api / +18 tests drift the streaming commit introduced
  was fixed before tagging — annotations, cast, and removal of two
  unnecessary ignores). Web (CI, Node 20): `tsc --noEmit` clean,
  97/97 vitest (up from 90 — the SSE frame parser is unit-tested), build
  OK.
- The rc5 suites (`test_v215_local_time_budget.py`, 18 tests) pass
  unchanged; the non-streamed wire is regression-guarded byte-for-byte.
