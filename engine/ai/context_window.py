"""Context-window management for the AI assistant (v2.0.14-rc4).

Field report (rc3 → rc4): grounded turns died with

    HTTP 502: Model call failed: [ollama] tool-call request failed:
    Client error '400 Bad Request' ... server said: {"error":{"message":
    "the prompt is longer than the context length currently available to
    the model; shorten the prompt, ..."}}

The assistant's prompt is the sum of many layers — the base instructions,
the live corpus snapshot, metadata context, the UI context, the "Results
on screen" panel block (up to 50 markdown rows), the replayed conversation
history, deterministic concordance samples and up to three rounds of tool
results — and NONE of them was bounded against the model's actual context
window. The provider then asked num_ctx=8192 on the native /api/chat path
(400 → prompt longer), fell back to /v1/chat/completions which CANNOT set
num_ctx at all (Ollama serves the model's small default), and the existing
400-retry only dropped the tool payload while sending the SAME oversized
messages — so the turn surfaced as a bare 502.

This module is the fix, in four parts:

1. ``estimate_tokens`` — a cheap, deliberately conservative token estimator
   (script-aware: Arabic and CJK tokenize denser than Latin text), so the
   rest of the machinery can budget without a tokenizer dependency.
2. Hardware-aware defaults — ``detect_ram_gb`` (psutil, optional) and
   ``recommended_num_ctx`` map the user's desktop specs to a context
   window the machine can actually hold (KV-cache memory grows linearly
   with num_ctx); ``CORPUSMIND_OLLAMA_NUM_CTX`` still overrides
   everything, and the OllamaProvider clamps the result to the model's
   trained context (read from /api/show).
3. ``fit_messages_to_budget`` — a DETERMINISTIC, never-throwing shrinker.
   Corpus analysis data is the point of the product, so when the prompt is
   too large we degrade gracefully instead of raising: tool results are
   reduced to their top rows (the "read the top 20/50 records" contract),
   the prompt's appendix blocks (Results on screen / snapshots) are trimmed
   from the tail (rank-ordered rows: the top of the list is what matters),
   the OLDEST conversation turns are dropped with an explicit omission
   note, and only as an absolute last resort is the largest message cut in
   the middle. The last user message and the base system prompt are always
   protected.
4. ``looks_like_context_length_error`` — one shared signature matcher so
   every provider path can recognise the overflow 400 and shrink-retry
   instead of surfacing it.

Pure functions only (no imports from ai.*) — providers.py and assistant.py
both depend on this module, so it must not depend on them.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# --------------------------------------------------------------------------- #
# 1. Token estimation (no tokenizer dependency — deliberate overestimate)
# --------------------------------------------------------------------------- #

# Script ranges. Arabic-family scripts tokenize at roughly 1.5-2.5 chars per
# token in modern BPE vocabularies (worse for diacritised text); CJK at ~1-1.2
# chars per token; Latin/Cyrillic/punctuation at ~3.5-4.5. The constants below
# sit at the LOW end of each range on purpose: overestimating the prompt size
# costs a few rows of context, underestimating costs a 400 and a dead turn.
_SCRIPT_RANGES: tuple[tuple[tuple[int, int], float], ...] = (
    ((0x0600, 0x06FF), 1.8),  # Arabic
    ((0x0750, 0x077F), 1.8),  # Arabic supplement
    ((0x08A0, 0x08FF), 1.8),  # Arabic extended-A
    ((0xFB50, 0xFDFF), 1.8),  # Arabic presentation forms A
    ((0xFE70, 0xFEFF), 1.8),  # Arabic presentation forms B
    ((0x3040, 0x30FF), 1.2),  # Hiragana / Katakana
    ((0x3400, 0x4DBF), 1.2),  # CJK ext A
    ((0x4E00, 0x9FFF), 1.2),  # CJK unified
    ((0xF900, 0xFAFF), 1.2),  # CJK compatibility
)


def estimate_tokens(text: str) -> int:
    """Estimate the token count of ``text`` (conservative, script-aware).

    Used for prompt budgeting only — never for billing or hard claims. The
    estimate errs high so a fitted prompt still fits the real model.
    """
    if not text:
        return 0
    dense_tokens = 0.0  # tokens contributed by dense scripts (Arabic / CJK)
    dense_chars = 0
    for ch in text:
        cp = ord(ch)
        for (lo, hi), chars_per_token in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                dense_tokens += 1.0 / chars_per_token
                dense_chars += 1
                break
    other = len(text) - dense_chars
    return int(dense_tokens + other / 3.5) + 1


def estimate_messages_tokens(messages: Sequence[Any]) -> int:
    """Total estimated tokens of a message list (content only, plus a small
    per-message wire overhead so N tiny messages do not look free)."""
    return sum(estimate_tokens(getattr(m, "content", "") or "") for m in messages) + 4 * len(messages)


# --------------------------------------------------------------------------- #
# 2. Hardware-aware context-window defaults
# --------------------------------------------------------------------------- #

_ram_cache: tuple[float, float | None] = (0.0, None)  # (monotonic_ts, ram_gb)


def detect_ram_gb() -> float | None:
    """Total system RAM in GB (psutil, 60 s cache). None when undetectable —
    psutil is a frozen dependency but the fallback must survive its absence."""
    global _ram_cache
    ts, cached = _ram_cache
    now = time.monotonic()
    if cached is not None and now - ts < 60.0:
        return cached
    try:
        import psutil

        ram_gb = psutil.virtual_memory().total / (1024**3)
    except Exception:
        return None
    _ram_cache = (now, ram_gb)
    return ram_gb


def recommended_num_ctx(ram_gb: float | None) -> int:
    """Map desktop specs to an Ollama num_ctx the machine can hold.

    The KV cache grows linearly with num_ctx; a 7-8B Q4 model needs roughly
    0.1-0.2 GB per 1k tokens of context ON TOP of the ~4-5 GB weights, so
    16k context is comfortable at 16 GB RAM and risky below 8 GB. The env
    override (CORPUSMIND_OLLAMA_NUM_CTX) is applied by the provider and
    always wins over this ladder.
    """
    if ram_gb is None:
        return 8192  # can't detect — keep the historical default
    if ram_gb >= 16:
        return 16384
    if ram_gb >= 8:
        return 8192
    if ram_gb >= 4:
        return 4096
    return 2048


def env_num_ctx_override() -> int | None:
    """Explicit CORPUSMIND_OLLAMA_NUM_CTX override, or None. A malformed
    value is ignored (never crashes a chat turn over a typo)."""
    raw = os.environ.get("CORPUSMIND_OLLAMA_NUM_CTX", "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
    except ValueError:
        return None
    return val if val >= 512 else None


# Reserved for the model's ANSWER plus the prompt-template/formatting slack —
# subtracted from num_ctx to get the prompt budget.
_NUM_PREDICT_DEFAULT = 2048
_NUM_CTX_SAFETY_MARGIN = 512
_PROMPT_BUDGET_FLOOR = 1024


def prompt_budget(num_ctx: int, num_predict: int = _NUM_PREDICT_DEFAULT) -> int:
    """Prompt-token budget for a given context window: what the INPUT may
    consume while still leaving room for the model's reply."""
    return max(_PROMPT_BUDGET_FLOOR, num_ctx - num_predict - _NUM_CTX_SAFETY_MARGIN)


# Conservative budget for providers whose serving context we cannot know
# (LM Studio loads whatever the user picked; cloud gateways vary). The
# provider-level shrink-on-400 catches the residual.
DEFAULT_PROMPT_BUDGET_TOKENS = 6000


# --------------------------------------------------------------------------- #
# 3. Overflow-error signature (shared by every provider path)
# --------------------------------------------------------------------------- #

_CONTEXT_ERROR_MARKERS = (
    "context length",
    "context window",
    "prompt is longer",
    "input length exceeds",
    "too many tokens",
    "maximum context",
    "max context",
    "context_length_exceeded",
    "reduce the length",
    "shorten the prompt",
    "prompt is too long",
)


def looks_like_context_length_error(status_code: int, body: str) -> bool:
    """True when a provider response is the 'prompt too long' error class.

    Ollama answers 400 with ``the prompt is longer than the context
    length``; LM Studio and the cloud gateways phrase it differently but
    all mark it 400/413/422. A regular 400 (bad tool schema, malformed
    message) must NOT match — those keep their existing retry semantics.
    """
    if status_code not in (400, 413, 422):
        return False
    low = (body or "").lower()
    return any(marker in low for marker in _CONTEXT_ERROR_MARKERS)


# --------------------------------------------------------------------------- #
# 4. Deterministic prompt shrinking
# --------------------------------------------------------------------------- #

# Appendix section markers the assistant injects into the system prompt.
# Everything before the first marker is the protected base prompt (the
# model's instructions); the appendices are DATA blocks and may be trimmed.
APPENDIX_MARKERS: tuple[str, ...] = (
    "## Current corpus snapshot",
    "## Live metadata context",
    "## UI context",
    "## Results on screen",
    "## Concordance sample",
)

_TRIM_NOTE = "\n…[trimmed to fit the model's context window; the top rows above are the highest-ranked ones]"

# Shrinking stages, applied in order while the prompt is over budget:
#   tool-result JSON is reduced to its top rows,
#   appendix blocks are trimmed to these char ceilings (head kept),
#   then the oldest conversation turns are dropped.
_TOOL_ROW_STAGES: tuple[int, ...] = (10, 5, 2)
_TOOL_CHAR_STAGES: tuple[int, ...] = (4000, 1600, 600)
_APPENDIX_CHAR_STAGES: tuple[int, ...] = (6000, 2500, 1000)
# How many of the most recent user/assistant turns (before the last user
# message) survive the history drop. 4 Q&A pairs of immediate context.
_KEEP_RECENT_TURNS = 8


@dataclass
class ShrinkReport:
    """What fit_messages_to_budget actually did — drives logs and the honest
    "(earlier turns trimmed)" note in the answer."""

    estimated_before: int = 0
    estimated_after: int = 0
    trimmed_messages: int = 0
    dropped_turns: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.trimmed_messages or self.dropped_turns)


def shrink_json_text(text: str, *, max_rows: int, max_chars: int) -> str:
    """Shrink a tool-result payload: fewer rows when it parses as JSON with a
    row list, a head-trimmed string otherwise. Returns the ORIGINAL text when
    it already fits — trimming must never make a small payload worse."""
    if len(text) <= max_chars:
        return text
    try:
        data = json.loads(text)
    except Exception:
        return trim_keep_head(text, max_chars)
    if not isinstance(data, dict):
        return trim_keep_head(text, max_chars)
    row_keys = (
        "rows", "lines", "top_collocates", "top_items", "top_ngrams",
        "positive_keywords", "negative_keywords", "keywords", "bands",
        "rare_words", "academic_words", "distribution", "pairs",
        "categories", "markers", "matches", "candidates", "results",
        "sets", "counts_rows",
    )
    changed = False
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, list) and (key in row_keys or (value and isinstance(value[0], dict))):
            if len(value) > max_rows:
                out[key] = value[:max_rows]
                changed = True
                continue
        out[key] = value
    if not changed:
        return trim_keep_head(text, max_chars)
    out["_trimmed"] = (
        f"{sum(len(v) for v in data.values() if isinstance(v, list)) - sum(len(v) for v in out.values() if isinstance(v, list))} "
        "rows were trimmed to fit the model's context window; the rows shown are the "
        "top-ranked ones. Answer from these and say how many were omitted."
    )
    shrunk = json.dumps(out, ensure_ascii=False)
    if len(shrunk) > max_chars:
        shrunk = trim_keep_head(shrunk, max_chars)
    return shrunk


def trim_keep_head(text: str, max_chars: int, note: str = _TRIM_NOTE) -> str:
    """Keep the HEAD of ``text`` up to ``max_chars`` (cut at a line boundary
    when one is near) plus an explicit trim note. Rank-ordered data lives at
    the top, so cutting the tail keeps the most important rows."""
    if len(text) <= max_chars:
        return text
    budget = max(0, max_chars - len(note))
    if budget <= 0:
        return note.strip()
    cut = text[:budget]
    nl = cut.rfind("\n")
    if nl > budget // 2:  # prefer a clean line break, but never lose >50%
        cut = cut[:nl]
    return cut.rstrip() + note


def _split_system_appendices(content: str) -> tuple[str, list[tuple[str, str]]]:
    """Split a system message into (protected head, [(marker, body), ...]).

    The head is everything before the first appendix marker; each appendix
    runs from its marker to the next one (or the end).
    """
    positions: list[tuple[int, str]] = []
    for marker in APPENDIX_MARKERS:
        idx = content.find(marker)
        if idx != -1:
            positions.append((idx, marker))
    if not positions:
        return content, []
    positions.sort()
    head = content[: positions[0][0]]
    blocks: list[tuple[str, str]] = []
    for i, (idx, marker) in enumerate(positions):
        end = positions[i + 1][0] if i + 1 < len(positions) else len(content)
        blocks.append((marker, content[idx:end]))
    return head, blocks


def fit_messages_to_budget(
    messages: Sequence[Any],
    budget_tokens: int,
    *,
    keep_recent_turns: int = _KEEP_RECENT_TURNS,
) -> tuple[list[Any], ShrinkReport]:
    """Fit a prompt to ``budget_tokens`` — deterministically, never throwing.

    Order of degradation (each stage only runs while the prompt is still
    over budget):
      1. Tool-result payloads are reduced to their top rows (the "read the
         top 20/50 records and process" contract — never an error).
      2. The system prompt's DATA appendices (Results on screen, snapshots,
         UI context) are trimmed from the tail; the base instructions and
         the appendix HEADERS (feature/settings/scope/totals) survive.
      3. The OLDEST user/assistant turns are dropped (their tool results go
         with them); an explicit omission note is added so the model never
         pretends to remember them. The LAST user message and everything
         after it (fresh evidence blocks, tool results of the current turn)
         are always protected.
      4. Last resort: the largest remaining message is cut in the middle.

    Returns (new_messages, ShrinkReport); the input list is never mutated.
    """
    msgs = list(messages)
    report = ShrinkReport(estimated_before=estimate_messages_tokens(msgs))
    total_dropped = 0

    def _est() -> int:
        return estimate_messages_tokens(msgs)

    def _changed(original: str, new: str) -> None:
        if new != original:
            report.trimmed_messages += 1

    for stage in range(len(_TOOL_CHAR_STAGES)):
        if _est() <= budget_tokens:
            break

        # Stage A: shrink tool payloads to their top rows.
        tool_chars = _TOOL_CHAR_STAGES[stage]
        tool_rows = _TOOL_ROW_STAGES[stage]
        for i, m in enumerate(msgs):
            if getattr(m, "role", "") != "tool":
                continue
            original = m.content or ""
            shrunk = shrink_json_text(original, max_rows=tool_rows, max_chars=tool_chars)
            if shrunk != original:
                msgs[i] = _rebuild(m, shrunk)
                _changed(original, shrunk)

        if _est() <= budget_tokens:
            break

        # Stage B: trim the system prompt's DATA appendices from the tail.
        appendix_chars = _APPENDIX_CHAR_STAGES[stage]
        for i, m in enumerate(msgs):
            if getattr(m, "role", "") != "system":
                continue
            original = m.content or ""
            head, blocks = _split_system_appendices(original)
            if not blocks:
                # A marker-less system note (grounding checks, guidance):
                # trim only when genuinely large, keep a generous floor.
                if len(original) > appendix_chars * 2:
                    shrunk = trim_keep_head(original, appendix_chars)
                    if shrunk != original:
                        msgs[i] = _rebuild(m, shrunk)
                        _changed(original, shrunk)
                continue
            new_head = head
            if len(head) > appendix_chars * 2:
                new_head = trim_keep_head(head, appendix_chars * 2, note="\n…[trimmed]")
            new_blocks = [
                (marker, body if len(body) <= appendix_chars else trim_keep_head(body, appendix_chars))
                for marker, body in blocks
            ]
            rebuilt = new_head + "".join(b for _, b in new_blocks)
            if rebuilt != original:
                msgs[i] = _rebuild(m, rebuilt)
                _changed(original, rebuilt)

        if _est() <= budget_tokens:
            break

        # Stage C: drop the oldest conversation turns (with their tool
        # results). The omission note is added ONCE after all stages — a
        # later appendix trim would otherwise cut it off again.
        msgs, dropped = _drop_oldest_turns(msgs, keep_recent_turns)
        if dropped:
            total_dropped += dropped

    # Stage D (last resort): hard-cut the largest message in the middle.
    guard = 0
    while _est() > budget_tokens and guard < 64:
        guard += 1
        idx, largest = _largest_message(msgs)
        if idx is None or not largest:
            break
        content = msgs[idx].content or ""
        if len(content) <= 400:
            break  # nothing left to cut safely
        # Keep ~1/3 head + ~1/10 tail per pass (≈43% left) — the tail holds
        # closing context, the head holds the structure; the middle is the
        # expendable bulk.
        head_len = len(content) // 3
        tail_len = max(1, len(content) // 10)
        cut = (
            content[:head_len]
            + "\n…[trimmed to fit the model's context window]…\n"
            + content[-tail_len:]
        )
        if len(cut) >= len(content):
            break  # degenerate no-op (tiny content) — do not loop forever
        msgs[idx] = _rebuild(msgs[idx], cut)
        report.trimmed_messages += 1

    if total_dropped:
        report.dropped_turns = total_dropped
        report.notes.append(
            f"dropped {total_dropped} older conversation message(s) to fit the context window"
        )
        _insert_omission_note(msgs, total_dropped)

    report.estimated_after = _est()
    return msgs, report


def _rebuild(message: Any, new_content: str) -> Any:
    """Recreate a (frozen) message with new content, preserving everything
    else — role, tool name and the Lens image attachments."""
    kwargs: dict[str, Any] = {"role": message.role, "content": new_content}
    name = getattr(message, "name", None)
    if name:
        kwargs["name"] = name
    images = getattr(message, "images", None)
    if images:
        kwargs["images"] = images
    return type(message)(**kwargs)


def _largest_message(messages: list[Any]) -> tuple[int | None, int]:
    """Index and content length of the largest message (never the FIRST
    system message unless it is all that is left)."""
    best_idx: int | None = None
    best_len = 0
    for i, m in enumerate(messages):
        n = len(getattr(m, "content", "") or "")
        if n > best_len and i > 0:  # index 0 is the base system prompt
            best_len, best_idx = n, i
    if best_idx is None and messages:
        best_idx, best_len = 0, len(getattr(messages[0], "content", "") or "")
    return best_idx, best_len


def _drop_oldest_turns(messages: list[Any], keep_recent: int) -> tuple[list[Any], int]:
    """Drop the oldest user/assistant turns (and their tool results) from
    the replayed history. Protected: the leading system message(s), the LAST
    user message and everything after it (fresh evidence + current-turn tool
    results). Returns (new_messages, dropped_count)."""
    last_user_idx = -1
    for i, m in enumerate(messages):
        if getattr(m, "role", "") == "user":
            last_user_idx = i
    if last_user_idx <= 1:  # no replayed history at all
        return messages, 0
    turn_idx = [
        i for i, m in enumerate(messages) if i < last_user_idx and getattr(m, "role", "") in ("user", "assistant")
    ]
    if len(turn_idx) <= keep_recent:
        return messages, 0
    keep = set(turn_idx[-keep_recent:])
    out: list[Any] = []
    dropped = 0
    dropping = False
    for i, m in enumerate(messages):
        role = getattr(m, "role", "")
        if i < last_user_idx and role in ("user", "assistant"):
            if i in keep:
                dropping = False
                out.append(m)
            else:
                dropping = True
                dropped += 1
            continue
        if role == "tool" and dropping:
            dropped += 1  # a dropped turn's tool results go with it
            continue
        out.append(m)
    return out, dropped


def _insert_omission_note(messages: list[Any], dropped: int) -> None:
    """Prepend an honest omission note to the leading system message so the
    model never pretends to remember turns it cannot see."""
    for i, m in enumerate(messages):
        if getattr(m, "role", "") == "system":
            note = (
                f"\n\nNOTE: {dropped} earlier conversation message(s) were omitted "
                "from this prompt to fit the model's context window. Do not claim "
                "to remember them; work with what is here."
            )
            messages[i] = _rebuild(m, (m.content or "") + note)
            return
