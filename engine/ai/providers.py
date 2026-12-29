"""
ModelProvider abstraction (§11.4).

Three concrete implementations share one interface:
  - OllamaProvider   → http://127.0.0.1:11434  (native /api/chat + /api/tags)
  - LMStudioProvider → http://127.0.0.1:1234/v1 (OpenAI-compatible)
  - CloudProvider    → user-supplied API key, opt-in, OFF by default

OllamaProvider uses the NATIVE /api/chat endpoint (not /v1/chat/completions)
because:
  1. /api/chat is the recommended endpoint in Ollama's current API
  2. It supports the native "think": false parameter for Qwen3 models
  3. It handles system prompts more reliably with small models
  4. It returns a cleaner message.content structure

LMStudioProvider and CloudProvider use the OpenAI-compatible /v1 schema
because they don't have native alternatives.

All providers bypass proxies for loopback traffic (no_proxy=True) to
prevent corporate VPNs from silently intercepting localhost requests.
"""

from __future__ import annotations

import abc
import base64
import json
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from ai.context_window import (
    DEFAULT_PROMPT_BUDGET_TOKENS,
    detect_ram_gb,
    env_num_ctx_override,
    fit_messages_to_budget,
    looks_like_context_length_error,
    prompt_budget,
    recommended_num_ctx,
)
from ai.resilience import post_with_resilience, stream_with_resilience
from app.logging import get_logger
from app.settings import DEFAULT_GEMINI_MODEL, Settings

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Public types
# --------------------------------------------------------------------------- #

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: str
    name: str | None = None  # for tool messages
    # Vision extension (CorpusMind Lens, build step 1): raw image bytes
    # attached to this message. PNG or JPEG. Empty tuple for text-only
    # messages (the default), so every existing text-only call site keeps
    # working unchanged. The provider layer is responsible for translating
    # this into the wire format expected by each backend:
    #   - OllamaProvider: sibling "images": [<base64 str>, ...] field per
    #     message in /api/chat. See https://github.com/ollama/ollama/blob/main/docs/api.md#generate-a-chat-completion
    #   - _OpenAICompatibleProvider (LM Studio + Cloud + Ollama tool-call
    #     fallback): content becomes a multipart array of
    #     {"type": "text", "text": ...} + {"type": "image_url",
    #     "image_url": {"url": "data:image/png;base64,<b64>"}} parts.
    # This field is intentionally a tuple (not a list) so the dataclass
    # stays hashable + safe to share between async tasks.
    images: tuple[bytes, ...] = ()


@dataclass(frozen=True, slots=True)
class ChatResponse:
    content: str
    model: str
    provider: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EmbeddingResponse:
    vector: list[float]
    model: str
    provider: str


def _debug_raw(data: Any) -> str:
    """Issue 13: raw provider responses can embed corpus-derived model output.

    Returning them inside error strings persists that content into logs and
    API error details (visible to other users on a shared engine). Raw bodies
    are only included when explicitly opted in via CORPUSMIND_DEBUG_RAW=1.
    """
    import os

    if os.environ.get("CORPUSMIND_DEBUG_RAW") == "1":
        return str(data)[:300]
    return "(raw response withheld - set CORPUSMIND_DEBUG_RAW=1 to include)"


def canonical_model_name(name: str) -> str:
    """Canonical form for model-name comparisons (v1.2.1 fix).

    Ollama reports models WITH their tag (``bge-m3:latest``); untagged pulls
    are registered under the implicit ``:latest``. Comparisons against the
    catalogue (whose embedding entries are untagged: ``bge-m3``,
    ``nomic-embed-text``) must strip that implicit tag, while explicit tags
    (``llama3.2:3b``, ``hf.co/user/repo:Q4_K_M``) still match exactly.
    Previously the Settings "Installed" badge and the Vector KWIC pre-flight
    did exact string matching, so a *successful* pull could never be
    recognised and the UI kept saying the model was missing.
    """
    n = (name or "").strip()
    if n.endswith(":latest"):
        n = n[: -len(":latest")]
    return n


def model_name_matches(name: str, wanted: str) -> bool:
    """Family-level model-name match for capability/size probes (v1.2.10).

    Ollama's /api/tags reports installed names WITH tags (``llava:13b``,
    ``bge-m3:latest``), while callers may pass any variant. Capability
    probing (``supports_tools`` / ``supports_vision``) and the seat-size
    probe (``app.server_mode.ollama_model_size``) deliberately tolerate a
    tag mismatch: asking about ``llava:13b`` should probe an installed
    ``llava:latest`` rather than report "unknown model". This is NOT the
    catalogue compare (``canonical_model_name``), which stays strict about
    explicit tags — two different semantics, two named helpers.

    The CI source guard (``scripts/ci_source_guards.sh``) fails any raw
    colon-split equality compare on model names outside this helper, so the
    tolerant semantics stay defined in exactly one place.
    """
    return name == wanted or name.partition(":")[0] == wanted.partition(":")[0]


class ModelProviderError(RuntimeError):
    """Base error for any provider failure (network, auth, model-missing, ...)."""


class CloudDisabledError(ModelProviderError):
    """Raised when cloud is hard-disabled in settings (§13.2 belt-and-suspenders)."""


class EmbeddingTimeoutError(ModelProviderError):
    """v1.2.3: the embedding call timed out — almost always a COLD model load.

    The first embed request after Ollama starts must page the model (~1.2 GB
    for bge-m3) into memory, which routinely exceeds the old 30 s timeout.
    httpx timeouts stringify to an EMPTY message, so this used to surface as
    the misleading "[ollama] embed failed: " → misclassified downstream as
    embedding_model_missing (409, "run ollama pull"). Raised as its own class
    so callers can answer 503 embedding_timeout with a warm-up hint instead.
    """

    def __init__(self, message: str, *, timeout_s: float | None = None):
        super().__init__(message)
        self.timeout_s = timeout_s


class EmbeddingConnectionError(ModelProviderError):
    """v1.2.5: Ollama dropped or refused the connection — NOT a missing model.

    Raised after the retry budget is spent on connection-level transport
    errors (RemoteProtocolError "Server disconnected without sending a
    response", ConnectError, ReadError). Field report (Windows 11, CPU-only):
    Ollama crashed/restarted under RAM pressure mid-embed and the failure
    fell into the generic ModelProviderError bucket, which the semantic
    layer misclassified as embedding_model_missing → 409 "run ollama pull"
    — wrong advice when the model IS installed. Raised as its own class so
    the API layer can answer 502 embedding_unreachable with a restart hint.
    """


class OllamaModelNotFoundError(ModelProviderError):
    """v1.2.4: Ollama reports the model is not installed (HTTP 404).

    Raised by delete_model() when the user asks to remove a model that
    Ollama does not have (already deleted, or never downloaded) so the API
    layer can answer 404 with an actionable message instead of a generic
    500.
    """


# --------------------------------------------------------------------------- #
# Interface
# --------------------------------------------------------------------------- #


class ModelProvider(abc.ABC):
    """All providers implement chat(), stream(), and embed()."""

    name: str  # short identifier used in logs & UI badges

    @abc.abstractmethod
    async def chat(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        tools: list[dict[str, Any]] | None = None,
        timeout: float | None = 60.0,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> ChatResponse: ...

    async def chat_json(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        timeout: float | None = 60.0,
        max_tokens: int | None = None,
    ) -> ChatResponse:
        """Convenience wrapper that requests JSON-mode output.

        Issue 2b: small local models routinely wrap JSON in prose or code
        fences without a hard format constraint, causing json.loads() to
        fail in confidence.py and query_suggestions.py. This wrapper sets
        the provider-specific JSON-format flag so the model is forced to
        return valid JSON.

        Subclasses override chat() to honor the json_mode flag. The default
        implementation just calls chat() with json_mode=True.
        """
        return await self.chat(
            messages,
            model=model,
            temperature=temperature,
            timeout=timeout,
            json_mode=True,
            max_tokens=max_tokens,
        )

    @abc.abstractmethod
    async def stream(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> AsyncIterator[str]: ...

    @abc.abstractmethod
    async def embed(
        self,
        text: str,
        *,
        model: str | None = None,
        timeout: float | None = 30.0,
    ) -> EmbeddingResponse: ...

    async def embed_batch(
        self,
        texts: list[str],
        *,
        model: str | None = None,
        timeout: float | None = 30.0,
    ) -> list[EmbeddingResponse]:
        """Embed several texts in one logical call (v1.2.3).

        Default: sequential embed() loop — correct for every provider. Backends
        with a true batch endpoint (Ollama /api/embed) override this to cut
        per-line HTTP round-trips (vector_kwic used to issue one request per
        line, multiplying exposure to the cold-load timeout)."""
        return [await self.embed(t, model=model, timeout=timeout) for t in texts]

    @abc.abstractmethod
    async def list_models(self) -> list[str]:
        """Return models currently available on this provider (best-effort)."""

    async def supports_tools(self, model: str | None = None) -> bool:
        """Whether ``model`` can do OpenAI-style tool calling.

        Default: assume yes. OllamaProvider overrides this using the
        ``capabilities`` list exposed by /api/tags so that embedding- or
        vision-only models never receive a tool payload (they 400 on it).
        """
        return True

    async def pick_default_model(self) -> str | None:
        """Model to auto-select when the caller didn't pick one.

        Default: first listed model. OllamaProvider prefers a model with
        the 'tools' capability so auto-selection doesn't silently disable
        grounding.
        """
        models = await self.list_models()
        return models[0] if models else None

    async def supports_vision(self, model: str | None = None) -> bool:
        """Whether ``model`` can accept image input (v1.2.0 Lens round).

        Default: False (assume NOT vision-capable). Providers that can
        answer reliably (Ollama via /api/tags capabilities, LM Studio via
        model-name heuristics) override this. Callers must treat a False
        as advisory: an explicit user-picked model is always honored.
        """
        return False

    async def pick_vision_model(self) -> str | None:
        """Vision-capable model to auto-select for image calls.

        Returns None when the provider cannot identify a vision-capable
        model — callers should then fall back to default resolution (or
        reject with an actionable message). Ollama/LM Studio override
        with capability-aware logic.
        """
        return None

    @abc.abstractmethod
    async def health(self) -> bool:
        """Return True iff the provider responds to a lightweight probe."""


# --------------------------------------------------------------------------- #
# Vision capability helpers (v1.2.0 Lens round)
# --------------------------------------------------------------------------- #

# Substrings that strongly suggest a model accepts image input. Used as a
# FALLBACK when a server doesn't expose per-model capabilities (older Ollama,
# LM Studio /v1/models which lists bare names).
_VISION_NAME_HINTS = (
    "vl",          # qwen2-vl, qwen2.5-vl, qwen3-vl
    "vision",      # llama3.2-vision, *vision*
    "llava",
    "moondream",
    "minicpm",
    "pixtral",
    "internvl",
    "gemma",       # gemma3 4b+ are multimodal
    "bakllava",
    "llama3.2-vision",
)


def _name_suggests_vision(name: str) -> bool:
    """Heuristic: does this model NAME suggest image input support?"""
    n = (name or "").lower()
    if not n:
        return False
    # gemma3 1b is text-only — exclude the small variant explicitly.
    if n.startswith("gemma3:1b") or n == "gemma3:1b":
        return False
    return any(h in n for h in _VISION_NAME_HINTS)


async def resolve_vision_model(provider: Any, explicit: str | None) -> str | None:
    """Resolve the model to use for a vision-LM call (describe/align/lenses).

    Resolution order:
      1. ``explicit`` — the user picked a model; always honored (even if the
         capability check would flag it — the user may know better).
      2. ``provider.pick_vision_model()`` — capability-aware pick (Ollama
         reads /api/tags 'vision' capability; LM Studio uses name hints).
      3. ``provider.default_model`` → first listed model — legacy fallback,
         kept for providers without a vision picker and for test doubles.

    Returns None when nothing resolvable. The vision-* endpoints turn a None
    into an actionable 400 rather than silently calling a text-only model.
    """
    if explicit:
        return explicit
    picker = getattr(provider, "pick_vision_model", None)
    if picker is not None:
        try:
            picked = picker()
            if hasattr(picked, "__await__"):
                picked = await picked
            if isinstance(picked, str) and picked:
                return picked
        except TypeError:
            # MagicMock-style test double whose auto-attribute isn't
            # awaitable — fall through to legacy resolution.
            pass
        except Exception as e:  # pragma: no cover — defensive
            log.warning("vision_model_pick_failed", error=str(e))
    model_name = getattr(provider, "default_model", None)
    if model_name:
        return model_name
    try:
        available = await provider.list_models()
        if available:
            return available[0]
    except Exception as e:
        log.warning("vision_model_list_failed", error=str(e))
    return None


async def check_vision_capability(provider: Any, model: str) -> bool | None:
    """Ask the provider whether ``model`` accepts image input.

    Returns True / False from a real capability check, or None when the
    provider cannot answer (no override, or a MagicMock-style test double
    whose auto-generated attribute isn't awaitable). Callers treat None as
    "proceed with legacy behavior".
    """
    checker = getattr(provider, "supports_vision", None)
    if checker is None:
        return None
    try:
        result = checker(model)
    except TypeError:
        return None
    if hasattr(result, "__await__"):
        try:
            return bool(await result)
        except TypeError:
            return None
        except Exception as e:  # pragma: no cover — defensive
            log.warning("vision_capability_check_failed", error=str(e))
            return None
    # Sync truthy (real override returned a bool, or a MagicMock placeholder)
    return bool(result)


# --------------------------------------------------------------------------- #
# Helper: Normalize Ollama base URL
# --------------------------------------------------------------------------- #


def _normalize_ollama_url(raw: str) -> str:
    """
    Normalize an Ollama base URL.

    Handles:
      - Bare host:port (e.g. "0.0.0.0:11434") -> "http://0.0.0.0:11434"
      - Bare host (e.g. "localhost") -> "http://localhost:11434"
      - Full URL with scheme -> used as-is
    """
    raw = raw.strip()
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw.rstrip("/")
    if ":" in raw:
        return f"http://{raw.rstrip('/')}"
    return f"http://{raw}:11434".rstrip("/")


# --------------------------------------------------------------------------- #
# Helper: Strip thinking text from Qwen3 responses
# --------------------------------------------------------------------------- #


def _strip_thinking(text: str) -> str:
    """
    Strip Qwen3 thinking/reasoning text that leaks into the content field.

    Qwen3 sometimes puts English reasoning ("Okay, let's...") into content
    instead of the thinking field. This function finds the first non-English
    character and returns everything from that point.

    For corpus analysis tools, the "relevant" content is usually the actual
    answer, not the reasoning. We look for the first line that doesn't start
    with common thinking patterns.
    """
    trimmed = text.strip()
    if not trimmed:
        return ""

    # Strip <think>...</think> tags if present
    if "<think>" in trimmed:
        import re

        trimmed = re.sub(r"<think>.*?</think>", "", trimmed, flags=re.DOTALL).strip()

    if not trimmed:
        return ""

    # Common thinking patterns to strip from the beginning
    thinking_patterns = [
        "Okay, let's",
        "Let me",
        "The user wants",
        "I need to",
        "First, let's",
        "Alright,",
        "So,",
        "Now,",
        "Hmm,",
        "I should",
        "Let's think",
        "To answer",
    ]

    lines = trimmed.split("\n")
    result_lines = []
    in_thinking = True

    for line in lines:
        stripped = line.strip()
        if in_thinking:
            # Check if this line starts with a thinking pattern
            if any(stripped.lower().startswith(p.lower()) for p in thinking_patterns):
                continue  # Skip thinking lines
            # Check if this line looks like reasoning (starts with English
            # and contains thinking-like words)
            if stripped and stripped[0].isalpha() and stripped[0].isupper():
                if any(
                    w in stripped.lower()
                    for w in ["let's", "should", "need to", "going to", "first", "now i"]
                ):
                    continue
            # This line doesn't look like thinking
            in_thinking = False
        result_lines.append(line)

    result = "\n".join(result_lines).strip()
    return result if result else trimmed


def _flatten_tool_history(messages: list[Message]) -> list[Message]:
    """Flatten role="tool" message runs into ONE plain user message.

    Why (post-v2.0.1, product bug — not a Gemini quirk): OpenAI's
    /v1/chat/completions contract requires every ``role: "tool"`` message to
    be a response to a *preceding assistant message carrying tool_calls*,
    with matching ``tool_call_id``s. Strict backends (OpenAI, Gemini's
    OpenAI-compat endpoint, Mistral, …) answer 400 otherwise. CorpusMind's
    assistant loop never satisfies that precondition: it executes tools
    server-side and appends bare ``Message(role="tool", …)`` entries after a
    plain assistant placeholder, so grounded pass-2 turns NEVER worked
    against strict cloud backends (the Gemini probe reproduced it: 400 Bad
    Request on pass 2, G-004).

    We deliberately do NOT fix this by replaying a real ``tool_calls``
    assistant message: Gemini 3.x attaches thought signatures to tool calls
    that we would have to echo back byte-exactly, and the raw call objects
    differ per gateway. Flattening the tool results into a single user-role
    text block avoids the entire question and is accepted by every
    OpenAI-compatible backend.

    Scope: only the OpenAI-compatible wire layer. OllamaProvider's native
    /api/chat path accepts bare tool messages and is left untouched, so
    local-first behavior is byte-identical.

    Mechanics: each maximal run of consecutive tool messages becomes one
    user message ("Corpus tool results …" + ``[tool:<name>] <content>``
    lines, tool names preserved). A directly-preceding assistant message
    that carried no content beyond the "(tool call)" placeholder is dropped
    — it exists only to mark where the tool round began; an assistant
    message with real interim text is kept.
    """
    if not any(m.role == "tool" for m in messages):
        return messages
    out: list[Message] = []
    # Invariant: whether out's last element is the droppable "(tool call)"
    # placeholder. Tracked explicitly (the source guards forbid positional
    # tail lookups in registry code — the v1.2.7 USAS bug class).
    last_is_placeholder = False
    i = 0
    n = len(messages)
    while i < n:
        m = messages[i]
        if m.role != "tool":
            out.append(m)
            last_is_placeholder = m.role == "assistant" and m.content in ("", "(tool call)")
            i += 1
            continue
        lines: list[str] = []
        while i < n and messages[i].role == "tool":
            t = messages[i]
            label = t.name or "tool"
            lines.append(f"[tool:{label}] {t.content}")
            i += 1
        # Drop the placeholder assistant turn we appended only to mark the
        # tool round; keep real interim assistant text.
        if last_is_placeholder and out:
            out.pop()
        last_is_placeholder = False
        out.append(
            Message(
                role="user",
                content=(
                    "Corpus tool results (executed on the user's behalf):\n\n"
                    + "\n\n".join(lines)
                    + "\n\nBase your answer on these real results, name the tools "
                    "you are citing, and report the actual numbers they returned. "
                    "Do not add statistics from memory."
                ),
            )
        )
    return out


# --------------------------------------------------------------------------- #
# Vision-message wire-format helpers (CorpusMind Lens, build step 1)
# --------------------------------------------------------------------------- #


def _build_openai_message(m: Message) -> dict[str, Any]:
    """Translate a Message into the OpenAI /v1/chat/completions message shape.

    Text-only messages (the default — `images` is empty) produce the same
    flat ``{"role", "content", "name"?}``` shape this provider has always
    sent, so existing text-only call sites are byte-identical before and
    after this change.

    Vision messages (any non-empty ``images`` tuple) switch `content` to
    the multipart array shape OpenAI introduced for GPT-4V and that every
    OpenAI-compatible vision endpoint (LM Studio, vLLM, LocalAI, Ollama's
    own /v1 endpoint, OpenAI itself, Anthropic's compat shim) accepts:
        content: [
            {"type": "text",      "text": "<the text content>"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,<b64>"}},
            ...
        ]
    We use a base64 data URL rather than a plain URL because the image
    bytes already live in-process (the engine just fetched them from
    disk); going through a hosted URL would require either uploading
    them somewhere (violates local-first §4 Principle 1) or running a
    local file server inside the engine (a much larger change). The
    data URL is the standard pattern for local-first OpenAI-compatible
    vision clients.
    """
    if not m.images:
        # Fast path: text-only — preserve the exact pre-vision wire shape.
        msg: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.name:
            msg["name"] = m.name
        return msg

    # Vision path: multipart content array.
    parts: list[dict[str, Any]] = []
    if m.content:
        parts.append({"type": "text", "text": m.content})
    for img_bytes in m.images:
        b64 = base64.b64encode(img_bytes).decode("ascii")
        # We don't sniff the format — the caller is responsible for passing
        # PNG or JPEG bytes (both supported by every OpenAI-compatible
        # vision endpoint). PNG is the safe default for screenshots /
        # synthetic test images; JPEG is the safe default for photographs.
        # The data URL scheme uses image/png as a generic label because
        # most OpenAI-compatible servers sniff the actual format from the
        # bytes rather than the MIME label, and the few that don't (real
        # OpenAI) accept either label for either format.
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
            }
        )
    msg = {"role": m.role, "content": parts}
    if m.name:
        msg["name"] = m.name
    return msg


def _build_ollama_message(m: Message) -> dict[str, Any]:
    """Translate a Message into the Ollama /api/chat message shape.

    Text-only messages produce the same flat shape OllamaProvider has
    always sent. Vision messages add a sibling ``"images"`` field
    containing base64-encoded strings — this is the native Ollama
    vision format (see Ollama's docs/api.md). Unlike the OpenAI path,
    Ollama does NOT switch `content` to an array; `content` stays a
    plain string and the images ride alongside it.
    """
    msg: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.name:
        msg["name"] = m.name
    if m.images:
        msg["images"] = [base64.b64encode(b).decode("ascii") for b in m.images]
    return msg


# --------------------------------------------------------------------------- #
# OpenAI-compatible base (drives LM Studio and Cloud)
# --------------------------------------------------------------------------- #


class _OpenAICompatibleProvider(ModelProvider):
    """
    Shared implementation for anything that speaks OpenAI's /v1 schema.
    Concrete subclasses set `name`, `base_url`, and a default model.

    NOTE: OllamaProvider does NOT extend this class — it uses the native
    /api/chat endpoint instead. See OllamaProvider below.
    """

    name: str = "openai-compatible"
    base_url: str = ""
    default_model: str = ""
    tags_path: str = "/v1/models"
    auth_header: str | None = None
    # v1.2.14-8 (r8, P0-3a): LM Studio exposes richer model metadata than
    # the OpenAI-compat /v1/models via its REST /api/v0/models: per-model
    # kind (llm|vlm|embeddings) and load state (loaded|not-loaded). Only
    # providers that actually serve it opt in; every other
    # OpenAI-compatible server falls back to the name denylist.
    v0_models_enabled: bool = False
    # Last health() failure reason, surfaced verbatim by /providers so the
    # UI can say WHAT failed (refused vs 401/403 vs …) instead of a bare
    # red chip. Empty string when healthy.
    last_health_detail: str = ""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # Issue 7 fix: httpx CONCATENATES the client base path with the
        # request path (it does not follow RFC 3986 join semantics). With
        # base_url "https://api.openai.com/v1" and a request path
        # "/v1/chat/completions" the effective URL was
        # https://api.openai.com/v1/v1/chat/completions — a guaranteed 404
        # for BOTH cloud providers (openai and anthropic), verified with
        # httpx.build_request. The code writes full "/v1/..." paths, so the
        # client base must be host-root + any non-/v1 prefix.
        base = self.base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        self._client = httpx.AsyncClient(
            base_url=base,
            timeout=httpx.Timeout(60.0, connect=5.0),
            headers=self._default_headers(),
            # Bypass proxies for loopback traffic (corporate VPN fix)
            proxy=None,
            trust_env=False,
        )

    def _default_headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.auth_header:
            h["Authorization"] = self.auth_header
        return h

    # v2.0.8 (B12): LOCAL OpenAI-compatible providers (LM Studio) do not
    # retry chat read timeouts — one longer configurable attempt instead.
    retry_read_timeouts: bool = True

    def _wire_messages(self, messages: list[Message]) -> list[Message]:
        """Wire-shape hook (post-v2.0.1 flattens bare tool runs into user
        blocks). v2.0.8 (B13): LM Studio additionally needs no consecutive
        user messages and no trailing system message."""
        return _flatten_tool_history(messages)

    def _chat_payload_extras(self) -> dict[str, Any]:
        """Provider-specific extra /v1/chat/completions payload fields.

        Base implementation: none. CloudProvider overrides this to inject
        ``reasoning_effort`` when configured — an opt-in setting because
        gateways that don't know the field may 400 on it.
        """
        return {}

    async def aclose(self) -> None:
        await self._client.aclose()

    # --- chat ---
    async def chat(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        tools: list[dict[str, Any]] | None = None,
        timeout: float | None = 60.0,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> ChatResponse:
        # post-v2.0.1: flatten bare tool-message runs into a plain user
        # block — see _flatten_tool_history for why (strict OpenAI-compat
        # backends 400 on a tool message with no preceding tool_calls).
        wire_messages = self._wire_messages(messages)
        payload: dict[str, Any] = {
            "model": model or self.default_model,
            "messages": [_build_openai_message(m) for m in wire_messages],
            "temperature": temperature,
            "stream": False,
        }
        payload.update(self._chat_payload_extras())
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
        # Issue 2b: OpenAI-compatible JSON mode (supported by LM Studio and
        # most cloud providers). Sets response_format to json_object.
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        try:
            # v2.0.1: transient-failure retry (connect blips, 429/5xx from
            # the gateway) — see ai/resilience.py for the policy.
            r = await post_with_resilience(
                self._client,
                "/v1/chat/completions",
                json=payload,
                timeout=timeout,
                label=f"{self.name}:chat",
                retry_read_timeout=self.retry_read_timeouts,
            )
            # v2.0.14-rc4: LM Studio / cloud gateways answer 400 when the
            # prompt exceeds the loaded model's serving context. Shrink the
            # prompt (top rows, oldest turns) and retry ONCE before
            # surfacing the error — corpus data degrades, the turn survives.
            if r.status_code == 400 and looks_like_context_length_error(
                400, r.text[:400]
            ):
                shrunk, rep = fit_messages_to_budget(
                    wire_messages, DEFAULT_PROMPT_BUDGET_TOKENS // 2
                )
                log.warning(
                    "openai_compat_context_overflow_shrunk_retry",
                    provider=self.name,
                    dropped_turns=rep.dropped_turns,
                    trimmed_messages=rep.trimmed_messages,
                )
                payload["messages"] = [_build_openai_message(m) for m in shrunk]
                r = await post_with_resilience(
                    self._client,
                    "/v1/chat/completions",
                    json=payload,
                    timeout=timeout,
                    label=f"{self.name}:chat",
                    retry_read_timeout=False,
                )
            r.raise_for_status()
        except httpx.HTTPError as e:
            # v1.2.10: same empty-stringify guard as the Ollama chat path —
            # httpx timeouts stringify to an EMPTY message.
            # post-v2.0.1: with CORPUSMIND_DEBUG_RAW=1, include the upstream
            # response body in the error so provider 4xx bodies (e.g. a
            # Gemini OpenAI-compat 400 on the tool-message sequence) reach
            # the CI logs — raise_for_status() alone drops the body.
            # Diagnostic only; retry semantics are untouched.
            detail = ""
            resp = getattr(e, "response", None)
            if os.environ.get("CORPUSMIND_DEBUG_RAW") == "1" and resp is not None:
                try:
                    detail = f" | body: {resp.text[:500]}"
                except Exception:
                    detail = ""
            raise ModelProviderError(
                f"[{self.name}] chat request failed: {type(e).__name__}: {e}{detail}"
            ) from e

        data = r.json()
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError) as e:
            raise ModelProviderError(
                f"[{self.name}] unexpected response shape: {_debug_raw(data)}"
            ) from e
        # post-v2.0.1: a tool-call reply may omit `content` entirely or send
        # `"content": null` — valid, not a shape error (the Ollama /v1
        # tool-call path already guards this with the same idiom). Callers
        # that need the tool calls read them off raw["choices"][0]["message"].
        content = msg.get("content") or ""
        return ChatResponse(
            content=content, model=data.get("model", payload["model"]), provider=self.name, raw=data
        )

    # --- stream ---
    async def stream(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> AsyncIterator[str]:
        payload = {
            "model": model or self.default_model,
            # Same flattening as chat(): the streaming path must uphold the
            # same wire contract for histories that contain tool results.
            "messages": [_build_openai_message(m) for m in self._wire_messages(messages)],
            "temperature": temperature,
            "stream": True,
        }
        try:
            # v2.0.1: retry the connect/headers phase only — a dropped
            # connection mid-stream is never replayed (would duplicate
            # tokens the user already saw).
            r = await stream_with_resilience(
                self._client,
                "POST",
                "/v1/chat/completions",
                json=payload,
                timeout=timeout,
                label=f"{self.name}:stream",
            )
            try:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    body = line[6:].strip()
                    if body == "[DONE]":
                        return
                    try:
                        chunk = json.loads(body)
                        delta = chunk["choices"][0].get("delta", {}).get("content")
                        if delta:
                            yield delta
                    except (json.JSONDecodeError, KeyError, IndexError):
                        log.debug("unparsable_stream_chunk", provider=self.name, line=line[:200])
                        continue
            finally:
                await r.aclose()
        except httpx.HTTPError as e:
            # v1.2.10: same empty-stringify guard as the chat path above.
            raise ModelProviderError(
                f"[{self.name}] stream failed: {type(e).__name__}: {e}"
            ) from e

    # --- embed ---
    async def embed(
        self,
        text: str,
        *,
        model: str | None = None,
        timeout: float | None = 30.0,
    ) -> EmbeddingResponse:
        payload = {"model": model or "default", "input": text}
        try:
            r = await self._client.post("/v1/embeddings", json=payload, timeout=timeout)
            r.raise_for_status()
        except httpx.HTTPError as e:
            # v1.2.10: same empty-stringify guard; third and last site of the
            # bug class in this file (chat/stream above, embed here).
            raise ModelProviderError(
                f"[{self.name}] embed failed: {type(e).__name__}: {e}"
            ) from e
        data = r.json()
        try:
            vec = data["data"][0]["embedding"]
        except (KeyError, IndexError) as e:
            raise ModelProviderError(f"[{self.name}] unexpected embedding shape: {data}") from e
        return EmbeddingResponse(
            vector=vec, model=data.get("model", payload["model"]), provider=self.name
        )

    # --- list models ---
    async def list_models(self) -> list[str]:
        try:
            r = await self._client.get(self.tags_path, timeout=10.0)
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("list_models_failed", provider=self.name, error=str(e))
            return []
        data = r.json()
        items = data.get("data") or data.get("models") or []
        return [m.get("id") or m.get("name") for m in items if isinstance(m, dict)]

    # --- health ---
    async def health(self) -> bool:
        try:
            r = await self._client.get(self.tags_path, timeout=5.0)
        except httpx.HTTPError as e:
            # v1.2.14-8 (r8): classify the failure so the chips can say why.
            self.last_health_detail = (
                "connection refused — is the server running (and is its "
                "local server started / port correct)?"
                if isinstance(e, httpx.ConnectError)
                else f"connection failed: {e}"
            )
            return False
        if r.status_code in (401, 403):
            self.last_health_detail = (
                f"HTTP {r.status_code} — the server requires an API key "
                "(set it in Settings → Model Providers → LM Studio)"
            )
            return False
        if r.status_code != 200:
            self.last_health_detail = f"HTTP {r.status_code} from {self.tags_path}"
            return False
        self.last_health_detail = ""
        return True

    # --- v1.2.14-8 (r8, P0-3a): chat-model auto-selection -----------------

    # Names that look like embedding / rerank models. Chat must NEVER be
    # auto-sent to one (LM Studio serves them over the same /v1/models).
    # Boundary-aware so 'e5'/'gte' cannot false-positive inside ordinary
    # model names (e.g. 'qwen2.5-7b-instruct' is untouched).
    _NON_CHAT_MODEL_RE = re.compile(
        r"(?:embed|embedding|bge|rerank|nomic|minilm|colbert|splade|voyage"
        r"|(?:^|[^a-z0-9])e5(?:[^a-z0-9]|$)"
        r"|(?:^|[^a-z0-9])gte(?:[^a-z0-9]|$))",
        re.IGNORECASE,
    )

    async def _v0_model_entries(self) -> list[dict[str, Any]]:
        """LM Studio REST catalogue: [{id, type: llm|vlm|embeddings, state}].

        Empty on ANY failure (older LM Studio builds 404 the endpoint) —
        callers fall back to the denylist path.
        """
        try:
            r = await self._client.get("/api/v0/models", timeout=5.0)
            if r.status_code != 200:
                return []
            items = (r.json() or {}).get("data") or []
            return [m for m in items if isinstance(m, dict)]
        except Exception:
            return []

    async def pick_default_model(self) -> str | None:
        """First CHAT-capable model — never an embedding/rerank model.

        v1.2.14-8 (r8, P0-3a): the inherited pick returned the FIRST
        /v1/models entry, and LM Studio commonly serves an embedding model
        first — every auto-selected grounded turn then died against it.
        Order: (1) LM Studio /api/v0/models metadata when available (type
        llm|vlm, preferring a LOADED model); (2) /v1/models + name
        denylist. Returns None when the server only offers embedding/rerank
        models — the API layer turns that into an actionable 4xx instead of
        a bare 502.
        """
        if self.v0_models_enabled:
            entries = await self._v0_model_entries()
            if entries:
                chat = [
                    m for m in entries if str(m.get("type", "")) in {"llm", "vlm"}
                ]
                if chat:
                    loaded = [m for m in chat if str(m.get("state", "")) == "loaded"]
                    pick_from = loaded or chat
                    name = pick_from[0].get("id") or pick_from[0].get("name")
                    if name:
                        return str(name)
                return None  # v0 spoke: only embedding/rerank models present
        models = await self.list_models()
        for m in models:
            if m and not self._NON_CHAT_MODEL_RE.search(m):
                return m
        return None


# --------------------------------------------------------------------------- #
# OllamaProvider — uses NATIVE /api/chat (not /v1/chat/completions)
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Tool-schema sanitization for OpenAI-compatible LOCAL servers
# --------------------------------------------------------------------------- #
# v1.2.0 (user-reported HTTP 502 "[ollama] tool-call request failed: 400").
# Older Ollama releases unmarshal tool parameters into a fixed Go struct
# that only knows {type, description, items, enum, properties, required} —
# any other JSON-Schema keyword (default/minimum/maximum/…) made the ENTIRE
# request fail with 400 Bad Request. Newer releases accept more keywords,
# but keep the payload conservative: these schemas go to LOCAL model
# servers (Ollama /v1, LM Studio) we don't control.

_COMPAT_SCHEMA_KEYS = frozenset(
    {
        "type",
        "description",
        "enum",
        "items",
        "properties",
        "required",
    }
)

# System hint injected when a server rejects the tool payload and we retry
# without tools, so the model explains itself instead of hallucinating runs.
_TOOL_FALLBACK_HINT = (
    "Tool calling was rejected by the local model server for this turn. "
    "Answer the user's question directly from the conversation so far, and "
    "briefly note that corpus tools could not be run for this answer."
)


def _sanitize_schema_node(node: Any) -> Any:
    """Recursively strip non-portable JSON-Schema keywords."""
    if isinstance(node, list):
        return [_sanitize_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    clean: dict[str, Any] = {}
    for key, value in node.items():
        if key not in _COMPAT_SCHEMA_KEYS:
            continue
        if key in ("items", "properties"):
            clean[key] = _sanitize_schema_node(value)
        else:
            clean[key] = value
    return clean


def sanitize_tools_for_compat(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make OpenAI function-tool schemas safe for local /v1 servers.

    - keeps only function-type tools,
    - recursively strips non-portable schema keywords,
    - guarantees a ``required`` array exists (some servers dislike its
      absence).
    """
    sanitized: list[dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") != "function":
            continue
        fn = dict(tool.get("function") or {})
        params = fn.get("parameters")
        if isinstance(params, dict):
            params = dict(params)
            props = params.get("properties")
            if isinstance(props, dict):
                params["properties"] = {
                    name: _sanitize_schema_node(schema) for name, schema in props.items()
                }
            if not isinstance(params.get("required"), list):
                params["required"] = []
            fn["parameters"] = params
        sanitized.append({"type": "function", "function": fn})
    return sanitized


# --------------------------------------------------------------------------- #
# v2.0.14-rc5: the local-model TIME budget (Windows/CPU field report)
# --------------------------------------------------------------------------- #
#
# Field report (rc4): grounded turns died as
#     HTTP 502: Model call failed: [ollama] chat request failed: ReadTimeout:
# on Windows boxes running small (1.7B) models on CPU. rc4 fixed the SIZE
# budget ("shrink, never throw") but not the TIME budget, and the two are
# coupled: bigger allowed prompts + CPU inference changed the math. A
# grounded turn's prompt costs 40-150 s of CPU prefill, the model's cold
# load adds 30-120 s to the first call, and decoding num_predict=2048 adds
# 80-250 s more — while the native tools path still ran on the RAW 60 s
# per-call timeout (only the tool-less plain path extended it). Result:
# every tool-selection call timed out, only tool-less turns survived, and
# the user experienced exactly that as "the assistant only reads metadata".
#
# The TIME-budget fix set (mirroring the size budget's "shrink, never
# throw" — here: "stretch and degrade, never die"):
#   1. ONE local read-timeout helper honoured by EVERY Ollama chat path
#      (native tools, plain, /v1 compat) instead of only the plain path.
#   2. Friendly ReadTimeout errors on the tools paths (they surfaced a
#      bare "ReadTimeout: " because httpx timeouts stringify empty).
#   3. Cold-model warm-up (assistant-level, once per turn) decouples the
#      model-load time from the real call's read window (see
#      OllamaProvider.ensure_model_loaded).
#   4. CPU-inference clamp: when /api/ps shows the model is resident in
#      system RAM rather than VRAM, num_ctx is capped at 8192 — prefill
#      time grows with the window and 16k on an iGPU/CPU laptop is minutes.
#      The env override always wins.
#   5. Small-model decode cap: models up to ~3B parameters decode slowly;
#      their num_predict is capped at 1024 (a 1.7B answer is rarely 2048
#      tokens, and 2048 CPU-decoded tokens cannot fit the window anyway).

_LOCAL_CHAT_READ_TIMEOUT_S_DEFAULT = 120.0

# ≤ ~3B parameters counts as "small" for the decode cap. Deterministic
# constants, not magic: a 3B model decodes at roughly 10-25 tok/s on CPU,
# so even 1024 tokens can take a minute — 2048 cannot fit any sane window.
_SMALL_MODEL_MAX_PARAMS = 4_000_000_000
_SMALL_MODEL_NAME_RE = re.compile(r"(?:^|[:.\-])(\d+(?:\.\d+)?)b(?=$|[:.\-])")


def local_chat_read_timeout_s() -> float:
    """The single source of truth for the LOCAL model read timeout.

    Env: ``CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S`` (the plain-path var since
    v2.0.8 B12 — now honoured by every Ollama chat path). A malformed or
    non-positive value keeps the default; the assistant imports this same
    function so its per-round timeout and the provider's wire timeout can
    never drift apart."""
    raw = os.environ.get("CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S", "").strip()
    if not raw:
        return _LOCAL_CHAT_READ_TIMEOUT_S_DEFAULT
    try:
        val = float(raw)
    except ValueError:
        return _LOCAL_CHAT_READ_TIMEOUT_S_DEFAULT
    return val if val > 0 else _LOCAL_CHAT_READ_TIMEOUT_S_DEFAULT


def _local_chat_timeout(timeout: float | None) -> httpx.Timeout:
    """Split Timeout for a local model call: a short connect window plus a
    generous read window. Cold load, CPU prefill and decode all count as
    "read" because /api/chat answers NOTHING until it is done."""
    return httpx.Timeout(max(timeout or 60.0, local_chat_read_timeout_s()), connect=5.0)


class OllamaProvider(ModelProvider):
    """
    Ollama provider using the NATIVE /api/chat endpoint.

    Why native /api/chat instead of /v1/chat/completions:
      1. Supports "think": false for Qwen3 thinking models
      2. More reliable with small models (1.5B-3B)
      3. Better error messages
      4. Cleaner message.content response structure

    Features ported from RDAT project:
      - Proxy bypass (trust_env=False, proxy=None)
      - think: false for Qwen3 models
      - Thinking-text stripping as safety net
      - Raw response capture for debugging
      - OLLAMA_HOST normalization
      - Multi-URL health check with 127.0.0.1 + localhost fallback
      - 5-second health timeout (was 3s)
    """

    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = _normalize_ollama_url(settings.ollama_base_url)
        self.default_model = settings.ollama_default_model

        # v1.2.0: short-lived /api/tags cache for capability lookups.
        self._tags_cache: list[dict[str, Any]] | None = None
        self._tags_cache_at: float = 0.0

        # v2.0.14-rc4/5: context-window + time-budget resolution caches.
        # _model_info_cache merges what the single /api/show probe yields
        # (trained context + parameter count, 5 min TTL) so the auto-tuned
        # num_ctx never exceeds what the model was trained for AND small
        # models get their decode cap with NO extra request;
        # _cpu_probe_cache/_warm_check_cache back the CPU clamp and the
        # cold-start warm-up; _last_ctx_profile powers change-only logging
        # (one line per profile change, not one per request).
        self._model_info_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._cpu_probe_cache: dict[str, tuple[float, bool]] = {}
        self._warm_check_cache: dict[str, tuple[float, bool]] = {}
        self._last_ctx_profile: str = ""

        # httpx client with proxy bypass for loopback traffic
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(120.0, connect=10.0),
            headers={"Content-Type": "application/json"},
            # CRITICAL: bypass proxies for loopback traffic.
            # Corporate VPNs and security software can silently intercept
            # requests to 127.0.0.1:11434 and route them through a proxy.
            proxy=None,
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _is_qwen3(self, model: str | None) -> bool:
        """Check if the model is a Qwen3 (thinking) model."""
        m = (model or self.default_model).lower()
        return "qwen3" in m

    # ------------------------------------------------------------------ #
    # v2.0.14-rc4: context-window resolution (hardware- and model-aware)
    # ------------------------------------------------------------------ #
    #
    # The rc3 default — num_ctx=8192 read from a single env var — ignored
    # two facts: (1) how much RAM the user's desktop actually has (the KV
    # cache grows linearly with num_ctx; 16k context on a 4 GB machine
    # OOMs the model), and (2) what the model was TRAINED for (asking
    # num_ctx=16384 from a 4096-trained model degrades output for no
    # benefit). Resolution order:
    #     CORPUSMIND_OLLAMA_NUM_CTX env  >  RAM ladder  >  trained clamp
    # and every chat/stream request logs the resolved profile once when it
    # CHANGES, so support can see "num_ctx=16384 (auto: RAM 32 GB)" in the
    # engine log without per-request noise.

    async def _model_info(self, model_name: str) -> dict[str, Any]:
        """One cached /api/show probe shared by every per-model decision.

        v2.0.14-rc5: _trained_context_limit and small-model detection both
        need model_info — one request (5 min TTL) feeds both, so the added
        small-model check costs NO extra round-trip. Best-effort: any
        failure → {} (no clamping, name-regex fallback for size)."""
        cached = self._model_info_cache.get(model_name)
        if cached is not None and time.monotonic() - cached[0] < 300.0:
            return cached[1]
        info: dict[str, Any] = {}
        try:
            r = await self._client.post("/api/show", json={"model": model_name}, timeout=3.0)
            r.raise_for_status()
            info = (r.json() or {}).get("model_info") or {}
        except Exception as e:  # probe is optional — never break a chat turn
            log.debug("ollama_context_probe_failed", model=model_name, error=str(e))
        self._model_info_cache[model_name] = (time.monotonic(), info)
        return info

    async def _trained_context_limit(self, model_name: str) -> int | None:
        """The model's trained context length (from the shared /api/show
        probe, 5 min TTL).

        Ollama reports architecture-specific keys (``llama.context_length``,
        ``qwen2.context_length``, ...) with the same meaning; the minimum
        wins. Best-effort: probe failure → None → no clamping.
        """
        model_info = await self._model_info(model_name)
        values = [
            int(v)
            for k, v in model_info.items()
            if k.endswith("context_length") and isinstance(v, (int, float)) and v > 0
        ]
        return min(values) if values else None

    async def _is_small_model(self, model_name: str) -> bool:
        """Best-effort small-model detection (≤ ~3B parameters).

        ``general.parameter_count`` from the shared /api/show probe when the
        server exposes it; a name-regex fallback (…:1.5b, :1.7b, :3b …)
        otherwise. Small models decode slowly, so their num_predict is
        capped — 2048 CPU-decoded tokens cannot fit the read window anyway.
        """
        model_info = await self._model_info(model_name)
        params: int | None = None
        for k, v in model_info.items():
            if k.endswith("parameter_count") and isinstance(v, (int, float)) and v > 0:
                params = int(v)
                break
        if params is not None:
            return params <= _SMALL_MODEL_MAX_PARAMS
        return bool(_SMALL_MODEL_NAME_RE.search(model_name or ""))

    async def _is_cpu_inference(self, model_name: str) -> bool:
        """True when /api/ps shows the model resident mostly in SYSTEM RAM.

        Ollama reports ``size`` and ``size_vram`` per loaded model; a model
        whose VRAM share is tiny is running on CPU or an iGPU — on those
        hosts prefill time grows with the context window and a 16k window
        costs minutes per call. Cached 60 s; any failure → False (no
        clamp)."""
        cached = self._cpu_probe_cache.get(model_name)
        if cached is not None and time.monotonic() - cached[0] < 60.0:
            return cached[1]
        is_cpu = False
        try:
            r = await self._client.get("/api/ps", timeout=3.0)
            r.raise_for_status()
            for m in (r.json() or {}).get("models") or []:
                if model_name_matches(m.get("name", ""), model_name):
                    size = float(m.get("size") or 0)
                    vram = float(m.get("size_vram") or 0)
                    is_cpu = size > 0 and vram < 0.25 * size
                    break
        except Exception as e:
            log.debug("ollama_cpu_probe_failed", model=model_name, error=str(e))
        self._cpu_probe_cache[model_name] = (time.monotonic(), is_cpu)
        return is_cpu

    async def ensure_model_loaded(self, model: str | None = None) -> None:
        """Best-effort cold-start warm-up (assistant calls it once per turn).

        The FIRST call after Ollama (re)starts loads the model into memory —
        30-120 s on Windows boxes with slow disks — and that load time used
        to count against the real call's read window, so a cold grounded
        turn died as ReadTimeout before it even started generating. When
        /api/ps says the model is not resident (cheap GET, 60 s cache), a
        4-token /api/generate ping pays ONLY the load time; the real call
        then spends its whole read window on prefill + decode. Failures are
        logged and swallowed — the real call proceeds regardless.
        """
        model_name = model or self.default_model
        if not model_name:
            return
        cached = self._warm_check_cache.get(model_name)
        now = time.monotonic()
        if cached is not None and now - cached[0] < 60.0:
            return
        try:
            r = await self._client.get("/api/ps", timeout=3.0)
            r.raise_for_status()
            loaded = any(
                model_name_matches(m.get("name", ""), model_name)
                for m in (r.json() or {}).get("models") or []
            )
            self._warm_check_cache[model_name] = (now, loaded)
            if loaded:
                return
            ping = await self._client.post(
                "/api/generate",
                json={
                    "model": model_name,
                    "prompt": "OK",
                    "stream": False,
                    "options": {"num_predict": 4},
                    "keep_alive": os.environ.get("CORPUSMIND_OLLAMA_KEEP_ALIVE", "30m"),
                },
                timeout=_local_chat_timeout(None),
            )
            ping.raise_for_status()
            log.info("ollama_model_warmed_up", model=model_name)
            self._warm_check_cache[model_name] = (time.monotonic(), True)
        except Exception as e:  # warm-up is strictly optional
            log.debug("ollama_warmup_skipped", model=model_name, error=str(e))

    async def _resolve_num_ctx(self, model_name: str | None = None) -> tuple[int, str]:
        """(num_ctx, profile) — env > RAM ladder > trained clamp > CPU cap."""
        override = env_num_ctx_override()
        if override is not None:
            return override, f"num_ctx={override} (env CORPUSMIND_OLLAMA_NUM_CTX)"
        model_name = model_name or self.default_model
        ram_gb = detect_ram_gb()
        num_ctx = recommended_num_ctx(ram_gb)
        ram_label = f"{ram_gb:.0f} GB RAM" if ram_gb else "RAM unknown"
        profile = f"num_ctx={num_ctx} (auto: {ram_label})"
        trained = await self._trained_context_limit(model_name)
        if trained is not None and num_ctx > trained:
            num_ctx = trained
            profile += f" → clamped to model context {trained}"
        # v2.0.14-rc5: CPU-inference clamp. /api/ps tells us where the model
        # actually runs; a CPU/iGPU-resident model pays LINEARLY more prefill
        # for a bigger window, and the rc4 field report (Windows, CPU, 1.7B)
        # timed out exactly here. 8192 keeps every grounded prompt viable on
        # CPU. The env override above bypasses this by design.
        if num_ctx > 8192 and await self._is_cpu_inference(model_name):
            num_ctx = 8192
            profile += " → CPU-inference cap 8192"
        return num_ctx, profile

    async def context_budget(self, model: str | None = None, num_predict: int = 2048) -> int:
        """Prompt-token budget for the assistant's pre-send fitting: how many
        tokens the INPUT may consume given the resolved context window."""
        num_ctx, _ = await self._resolve_num_ctx(model or self.default_model)
        return prompt_budget(num_ctx, num_predict)

    async def context_profile(self, model: str | None = None) -> dict[str, Any]:
        """Introspection for GET /system/providers — the resolved context
        window and where it came from, so the UI/logs can show what was
        auto-tuned on THIS desktop."""
        model_name = model or self.default_model
        num_ctx, profile = await self._resolve_num_ctx(model_name)
        trained = await self._trained_context_limit(model_name)
        return {
            "num_ctx": num_ctx,
            "prompt_budget_tokens": prompt_budget(num_ctx),
            "num_predict_default": 2048,
            "ram_gb": detect_ram_gb(),
            "model_context_limit": trained,
            "source": "env" if env_num_ctx_override() is not None else "auto",
            "profile": profile,
        }

    def _log_ctx_profile(self, profile: str) -> None:
        """Log the context profile when it CHANGES (not per request)."""
        if profile and profile != self._last_ctx_profile:
            self._last_ctx_profile = profile
            log.info("ollama_context_profile", profile=profile)

    # --- v2.0.14-rc6: streamed chat with a delta callback ---
    #
    # The assistant's grounded turns make 2-3 model calls; on a CPU-only
    # Windows box each one prefills for 40-150 s and decodes for 1-4 min.
    # The user stares at a static "Thinking…" for the whole time. The
    # streaming callback (stream_cb) forwards answer-token deltas AS THEY
    # DECODE so the UI can show the words growing — the behavior users
    # expect from every other LM platform. The non-streamed contract is
    # unchanged: stream_cb=None keeps the exact post_with_resilience
    # request and response shape.
    @staticmethod
    def _args_complete_json(s: str) -> bool:
        """Whether an accumulated tool-call arguments fragment is finished JSON."""
        if not s.strip():
            return False
        try:
            json.loads(s)
            return True
        except Exception:
            return False

    async def _consume_chat_stream(
        self,
        r: httpx.Response,
        stream_cb: Callable[[str], Awaitable[None]],
        *,
        label: str,
        model_name: str,
    ) -> dict[str, Any]:
        """Consume a streamed /api/chat response with ``stream_cb`` wired.

        Returns a body shaped EXACTLY like the non-streamed JSON
        (``{"message": {"content", ["tool_calls"]}, "done": True, ...}``)
        so every downstream parser — the assistant's tool-call extraction,
        the thinking fallback, the empty-answer guard — is untouched.

        Content deltas are forwarded to ``stream_cb`` as they decode. A
        slow or failed consumer NEVER corrupts the turn (its exceptions
        are swallowed; the accumulated text still lands in the response).
        Tool calls arrive as sequential argument FRAGMENTS on the native
        wire; they are re-assembled here (a fragment group opens when a
        chunk carries a new function name, or when the previous group's
        arguments already parse as complete JSON) and are NOT forwarded
        to the callback — tool selection is not user-visible text.

        ``label`` completes the read-timeout error ("while selecting tools
        for this turn" vs "") so the surfaced advice matches the path,
        exactly like the non-streamed branches.
        """
        content_parts: list[str] = []
        # Tool-call fragment groups as (name, args) pairs. The OPEN group is
        # tracked in plain locals (source-guard rule 1 bans negative-list
        # indexing; the v1.2.7 USAS bug class) and flushed when a new group
        # opens.
        tc_groups: list[tuple[str, str]] = []
        cur_name: str | None = None
        cur_args: str = ""
        stats: dict[str, Any] = {}
        try:
            async for line in r.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    log.debug("ollama_stream_unparsable", line=line[:200])
                    continue
                msg = chunk.get("message") or {}
                delta = msg.get("content", "")
                if delta:
                    content_parts.append(delta)
                    try:
                        await stream_cb(delta)
                    except Exception as e:  # consumer failure must not kill the turn
                        log.debug("ollama_stream_consumer_failed", error=str(e))
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    name = fn.get("name") or ""
                    args = fn.get("arguments", "")
                    if isinstance(args, dict):
                        args = json.dumps(args)
                    args = args or ""
                    if (
                        cur_name is None
                        or (name and name != cur_name)
                        or (args and self._args_complete_json(cur_args))
                    ):
                        if cur_name is not None:
                            tc_groups.append((cur_name, cur_args))
                        cur_name = name
                        cur_args = args
                    else:
                        cur_args += args
                if chunk.get("done"):
                    stats = {k: v for k, v in chunk.items() if k not in ("message", "done")}
                    break
        except httpx.TimeoutException as e:
            # v2.0.14-rc5 wording parity: timeouts stringify EMPTY, so the
            # message must name the knob and the path explicitly.
            _s = local_chat_read_timeout_s()
            raise ModelProviderError(
                f"[ollama] the model did not respond within {_s:.0f}s (read timeout) "
                f"{label}. Raise CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S, use a smaller "
                "model, or lower the context window (CORPUSMIND_OLLAMA_NUM_CTX)."
            ) from e
        except httpx.HTTPError as e:
            raise ModelProviderError(
                f"[ollama] chat request failed: {type(e).__name__}: {e}"
            ) from e
        finally:
            await r.aclose()
        if cur_name is not None:
            tc_groups.append((cur_name, cur_args))
        msg_out: dict[str, Any] = {"content": "".join(content_parts)}
        if tc_groups:
            msg_out["tool_calls"] = [
                {"function": {"name": n, "arguments": a}} for n, a in tc_groups
            ]
        out: dict[str, Any] = {
            "model": model_name,
            "message": msg_out,
            "done": True,
            "streamed": True,
            **stats,
        }
        return out

    # --- chat (native /api/chat) ---
    async def chat(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        tools: list[dict[str, Any]] | None = None,
        # v1.2.14 (P2.5): lowered from 120s to 60s. Combined with the
        # per-tool 45s budget (P2.4) and the 180s overall turn deadline
        # (P2.3), worst-case chat time is now bounded at 180s instead of
        # 4*120 + 3*45 = 615s. Override per-call via the timeout kwarg.
        timeout: float | None = 60.0,
        json_mode: bool = False,
        max_tokens: int | None = None,
        native_tools: bool | None = None,
        # v2.0.14-rc6: async callback receiving answer-token deltas as they
        # decode (streaming UX). None (default) keeps the byte-identical
        # non-streamed request/response. Only the NATIVE paths stream it —
        # /v1 fallbacks keep the plain contract.
        stream_cb: Callable[[str], Awaitable[None]] | None = None,
    ) -> ChatResponse:
        model_name = model or self.default_model
        is_qwen3 = self._is_qwen3(model_name)

        # v2.0.14-rc4: resolve the context window from the user's hardware
        # (RAM ladder) and the model's trained context, with the env override
        # still winning. Logged when it CHANGES, not per request.
        num_ctx, ctx_profile = await self._resolve_num_ctx(model_name)
        self._log_ctx_profile(ctx_profile)

        # v2.0.14-rc5: small-model decode cap — a ≤3B model decodes at
        # 10-25 tok/s on CPU, so num_predict=2048 cannot fit the read
        # window; its answers rarely need 2048 tokens anyway. Computed here
        # (not inside the payload literal) so the async probe stays legal.
        num_predict = max_tokens or (1024 if is_qwen3 else 2048)
        if await self._is_small_model(model_name):
            num_predict = min(num_predict, 1024)

        # Build /api/chat request body. NOTE: "messages" is rebuilt per
        # attempt below — the shrink-retry paths mutate the wire list when
        # the server reports a context-overflow 400.
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [_build_ollama_message(m) for m in messages],
            "stream": False,
            "think": False,  # Disable thinking for ALL models (harmless for non-Qwen3)
            "options": {
                "temperature": temperature,
                # v1.2.0 Lens round: vision call sites pass max_tokens=2048 —
                # rich JSON claim sets (visual grammar, discourse lenses) were
                # getting truncated at 512, degrading to the single-claim
                # fallback in the defensive parser.
                # v2.0.8 (B10): default raised 512→2048 — grounded answers
                # were routinely cut at 512.
                # v2.0.14-rc4: num_ctx is now RESOLVED (env > RAM ladder >
                # model's trained context) instead of a fixed 8192 — see
                # _resolve_num_ctx.
                "num_predict": num_predict,
                "num_ctx": num_ctx,
            },
        }
        # v2.0.8 (B10): keep_alive is a TOP-LEVEL /api/chat field — inside
        # options it was silently ignored.
        # v2.0.14-rc6: default 5m → 30m. Every /api/chat call pins the model
        # anyway; the 5m default unloaded it after a short pause and the
        # NEXT turn paid the full cold load (30-120 s on Windows) again —
        # felt as "the assistant got slow between questions". The env knob
        # still wins; Ollama evicts on RAM pressure regardless.
        payload["keep_alive"] = os.environ.get("CORPUSMIND_OLLAMA_KEEP_ALIVE", "30m")

        # v2.0.14-rc6: stream the native /api/chat calls when a delta
        # callback is wired (streaming UX). The /v1 fallbacks below stay
        # non-streamed — they only ever run for tool-schema rejections.
        payload["stream"] = stream_cb is not None

        # Issue 2b: Ollama's native /api/chat supports a "format": "json"
        # field that forces the model to return valid JSON. This is critical
        # for confidence.py and query_suggestions.py, which ask the model
        # for structured JSON output. Without it, small local models
        # routinely wrap JSON in prose or ```json fences, causing
        # json.loads() to fail silently and fall back to a hardcoded 0.5
        # confidence — making the "low confidence → answer MCQ first"
        # gating effectively random.
        if json_mode:
            payload["format"] = "json"

        # v2.0.8 (B10): tool calls run on the NATIVE /api/chat endpoint
        # (Ollama >= 0.4). /v1/chat/completions cannot set options.num_ctx
        # at all. /v1 remains the FALLBACK when the server rejects the
        # tool payload (older releases, proxies).
        # v2.0.9 compat (review 0.1): the v2.0.9 wire contract — one /v1
        # attempt with tools, one 400-retry without — is the DEFAULT.
        # The native tools path is opt-in: the assistant tool loop passes
        # native_tools=True, or set CORPUSMIND_OLLAMA_NATIVE_TOOLS=1.
        native_tools_eff = native_tools if native_tools is not None else (
            os.environ.get("CORPUSMIND_OLLAMA_NATIVE_TOOLS", "0") == "1"
        )
        if tools and native_tools_eff:
            # Same defense-in-depth as the /v1 fallback: strip the
            # non-portable JSON-Schema keywords older Ollama releases 400 on.
            payload["tools"] = sanitize_tools_for_compat(tools)
            # v2.0.14-rc4: a context-overflow 400 is NOT a tool-schema
            # problem — the rc3 code fell back to /v1 with the SAME
            # oversized messages, and /v1 cannot set num_ctx at all, so the
            # prompt failed AGAIN on the server's (smaller) default context
            # and the turn died as HTTP 502. Now: on a context-length 400
            # the prompt is SHRUNK (top rows of tool data, oldest turns
            # dropped) and retried on the native path — which CAN honour
            # num_ctx — before any /v1 fallback is considered.
            wire = list(messages)
            shrink_budget = prompt_budget(num_ctx)
            shrink_attempt = 0
            while True:
                payload["messages"] = [_build_ollama_message(m) for m in wire]
                try:
                    # v2.0.14-rc6: with a stream callback the SAME native
                    # request opens as a stream — deltas reach the UI while
                    # the answer decodes; shrink/retry semantics untouched
                    # (a 400 or connect failure arrives before any token).
                    if stream_cb is not None:
                        r = await stream_with_resilience(
                            self._client, "POST", "/api/chat", json=payload,
                            timeout=_local_chat_timeout(timeout),
                            label="ollama:chat_tools_stream",
                        )
                    else:
                        r = await post_with_resilience(
                            self._client, "/api/chat", json=payload,
                            # v2.0.14-rc5: the tools path now honours the local
                            # read timeout (it used to run on the raw 60 s kwarg
                            # — the exact ReadTimeout the Windows/CPU field
                            # report hit).
                            timeout=_local_chat_timeout(timeout),
                            label="ollama:chat_tools", retry_read_timeout=False,
                        )
                    r.raise_for_status()
                    break  # success — r is the final response
                except httpx.HTTPStatusError as e:
                    resp = getattr(e, "response", None)
                    status_code = getattr(resp, "status_code", 0)
                    body = ""
                    try:
                        body = resp.text[:400] if resp is not None else ""
                    except Exception:
                        body = ""
                    if looks_like_context_length_error(status_code, body) and shrink_attempt < 2:
                        shrink_attempt += 1
                        wire, rep = fit_messages_to_budget(
                            wire, shrink_budget // (2**shrink_attempt)
                        )
                        log.warning(
                            "ollama_native_context_overflow_shrunk_retry",
                            attempt=shrink_attempt,
                            budget=shrink_budget // (2**shrink_attempt),
                            dropped_turns=rep.dropped_turns,
                            trimmed_messages=rep.trimmed_messages,
                        )
                        continue
                    if status_code in (400, 404, 422):
                        log.info("ollama_tools_native_rejected_falling_back_to_v1", status=status_code)
                        return await self._chat_openai_compat(
                            messages, model=model_name, temperature=temperature,
                            tools=tools, timeout=timeout, json_mode=json_mode,
                            max_tokens=max_tokens, num_ctx=num_ctx,
                        )
                    raise
                except httpx.TimeoutException as e:
                    # v2.0.14-rc5: httpx timeouts stringify EMPTY, so this
                    # used to surface as "chat request failed: ReadTimeout: "
                    # — no number, no advice. The plain path has had the
                    # friendly wording since B12; the tools path (the
                    # SLOWEST call, and the one the field report actually
                    # hit) now matches it.
                    _s = local_chat_read_timeout_s()
                    raise ModelProviderError(
                        f"[ollama] the model did not respond within {_s:.0f}s (read timeout) "
                        "while selecting tools for this turn. Raise "
                        "CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S, use a smaller model, "
                        "or lower the context window (CORPUSMIND_OLLAMA_NUM_CTX)."
                    ) from e
                except httpx.HTTPError as e:
                    raise ModelProviderError(
                        f"[ollama] chat request failed: {type(e).__name__}: {e}"
                    ) from e
            if stream_cb is not None:
                data = await self._consume_chat_stream(
                    r, stream_cb,
                    label="while selecting tools for this turn",
                    model_name=model_name,
                )
                raw_text = json.dumps(data)
            else:
                raw_text = r.text
                try:
                    data = json.loads(raw_text)
                except json.JSONDecodeError as e:
                    raise ModelProviderError(
                        f"[ollama] failed to parse response: {e}. Raw: {_debug_raw(raw_text)}"
                    ) from e
            msg = data.get("message") or {}
            content = msg.get("content", "").strip()
            if not content and msg.get("thinking"):
                content = _strip_thinking(msg["thinking"].strip())
            if not content and not msg.get("tool_calls"):
                raise ModelProviderError(
                    f"[ollama] empty translation. Model: {model_name}. Raw: {_debug_raw(raw_text)}"
                )
            return ChatResponse(content=content, model=model_name, provider=self.name, raw=data)

        if tools:
            # v2.0.9 wire contract (review 0.1): unless the native tools
            # path was opted into above (assistant tool loop passes
            # native_tools=True, or CORPUSMIND_OLLAMA_NATIVE_TOOLS=1),
            # tools run on the OpenAI-compat /v1 machinery with its
            # 2-call 400-retry — exactly as in unmodified v2.0.9.
            return await self._chat_openai_compat(
                messages,
                model=model_name,
                temperature=temperature,
                tools=tools,
                timeout=timeout,
                json_mode=json_mode,
                max_tokens=max_tokens,
                num_ctx=num_ctx,
            )

        # Plain (tool-less) path — same shrink-retry protection: the
        # synthesis pass after big tool results can exceed the context too.
        wire = list(messages)
        shrink_budget = prompt_budget(num_ctx)
        shrink_attempt = 0
        while True:
            payload["messages"] = [_build_ollama_message(m) for m in wire]
            try:
                log.info(
                    "ollama_chat_request",
                    model=model_name,
                    messages=len(wire),
                    qwen3=is_qwen3,
                    json_mode=json_mode,
                )

                # v2.0.1: transient-failure retry (Ollama restarting under RAM
                # pressure, keep-alive drops) — see ai/resilience.py.
                # v2.0.8 (B12): LOCAL chat does NOT retry read timeouts — ONE
                # longer configurable attempt (CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S,
                # default 120 s) instead of 3x60 s, then a clear error.
                _eff_timeout = _local_chat_timeout(timeout)
                if stream_cb is not None:
                    # v2.0.14-rc6: streamed plain path — same payload, same
                    # timeout, deltas forwarded as they decode.
                    r = await stream_with_resilience(
                        self._client, "POST", "/api/chat", json=payload,
                        timeout=_eff_timeout, label="ollama:chat_stream",
                    )
                else:
                    r = await post_with_resilience(
                        self._client, "/api/chat", json=payload, timeout=_eff_timeout,
                        label="ollama:chat", retry_read_timeout=False,
                    )
                r.raise_for_status()
                break  # success — r is the final response
            except httpx.TimeoutException as e:
                # v2.0.14-rc5: same helper-sourced value as the wire timeout
                # above, so the message can never quote a different budget
                # than the one actually enforced. Also catches ConnectTimeout
                # and other TimeoutException subclasses (they used to fall
                # to the generic branch with an empty message).
                _s = local_chat_read_timeout_s()
                raise ModelProviderError(
                    f"[ollama] the model did not respond within {_s:.0f}s (read timeout). "
                    "Raise CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S, use a smaller model, "
                    "or lower num_ctx (CORPUSMIND_OLLAMA_NUM_CTX)."
                ) from e
            except httpx.HTTPError as e:
                # v1.2.10: include the exception type - httpx timeouts stringify
                # to an EMPTY message (the exact bug class the v1.2.3 embed fix
                # describes), so "[ollama] chat request failed: " used to be all
                # a user saw on a cold-start read timeout.
                # v2.0.14-rc4: a context-overflow 400 shrinks the prompt (top
                # rows of tool data, oldest turns dropped) and retries instead
                # of surfacing the 400 — corpus data is the point, so degrade
                # the payload, never the turn.
                resp = getattr(e, "response", None)
                status_code = getattr(resp, "status_code", 0)
                body = ""
                try:
                    body = resp.text[:400] if resp is not None else ""
                except Exception:
                    body = ""
                if looks_like_context_length_error(status_code, body) and shrink_attempt < 2:
                    shrink_attempt += 1
                    wire, rep = fit_messages_to_budget(
                        wire, shrink_budget // (2**shrink_attempt)
                    )
                    log.warning(
                        "ollama_context_overflow_shrunk_retry",
                        attempt=shrink_attempt,
                        budget=shrink_budget // (2**shrink_attempt),
                        dropped_turns=rep.dropped_turns,
                        trimmed_messages=rep.trimmed_messages,
                    )
                    continue
                raise ModelProviderError(
                    f"[ollama] chat request failed: {type(e).__name__}: {e}"
                ) from e

        # Capture raw response text BEFORE parsing (for debugging)
        # v2.0.14-rc6: the streamed variant builds `data` while consuming the
        # stream — the parse step below is skipped and the debug preview
        # shows the reconstructed body.
        if stream_cb is not None:
            data = await self._consume_chat_stream(
                r, stream_cb, label="", model_name=model_name,
            )
            raw_text = json.dumps(data)
            log.debug("ollama_raw_response", length=len(raw_text), preview=_debug_raw(raw_text))
        else:
            raw_text = r.text
            # Issue 13: preview gated behind CORPUSMIND_DEBUG_RAW=1
            log.debug("ollama_raw_response", length=len(raw_text), preview=_debug_raw(raw_text))

            try:
                data = json.loads(raw_text)
            except json.JSONDecodeError as e:
                raise ModelProviderError(
                    f"[ollama] failed to parse response: {e}. Raw: {_debug_raw(raw_text)}"
                ) from e

        # Extract content from /api/chat response format:
        # { "message": { "role": "assistant", "content": "...", "thinking": "..." }, "done": true }
        content = ""
        if "message" in data:
            msg = data["message"]
            content = msg.get("content", "").strip()

            # If content is empty, try thinking field (Qwen3 fallback)
            if not content and "thinking" in msg:
                thinking = msg.get("thinking", "").strip()
                if thinking:
                    log.info("ollama_content_empty_using_thinking", thinking_len=len(thinking))
                    content = _strip_thinking(thinking)
        elif "response" in data:
            # Fallback: /api/generate response format
            content = data["response"].strip()

        # Strip thinking text that may have leaked into content (Qwen3 safety net)
        if is_qwen3 and content:
            content = _strip_thinking(content)

        if not content:
            raise ModelProviderError(
                f"[ollama] empty translation. Model: {model_name}. Raw: {_debug_raw(raw_text)}"
            )

        log.info("ollama_chat_success", model=model_name, content_len=len(content))
        return ChatResponse(
            content=content,
            model=data.get("model", model_name),
            provider=self.name,
            raw=data,
        )

    async def _chat_openai_compat(
        self,
        messages: list[Message],
        *,
        model: str,
        temperature: float,
        tools: list[dict[str, Any]],
        timeout: float | None,
        json_mode: bool = False,
        max_tokens: int | None = None,
        num_ctx: int | None = None,
    ) -> ChatResponse:
        """Fallback to /v1/chat/completions for tool-calling (Ollama supports both).

        Issue 8 fix: this method previously:
          1. Didn't pass json_mode through → chat_json() with tools lost JSON format
          2. Didn't strip Qwen3 thinking text → leaked into tool-call responses
          3. Didn't handle empty content (some models return null content
             when they only want to make tool calls)
          4. Didn't include the 'name' field for tool messages → Ollama
             rejected tool-result messages with 400 Bad Request

        v2.0.14-rc4: /v1 CANNOT set options.num_ctx (Ollama's OpenAI-compat
        endpoint ignores it — the serving context is the model default, often
        as small as 2048-4096). A context-overflow 400 therefore needs a
        SHRUNK prompt, not the same messages without tools: the old retry
        dropped the tool payload but kept the oversized conversation, 400'd
        again, and the turn surfaced as HTTP 502. Overflow now shrinks first
        (top rows, oldest turns) and retries WITH tools; the legacy no-tools
        retry stays as the last resort for genuine schema rejections.
        """
        payload: dict[str, Any] = {
            "model": model,
            "messages": [_build_openai_message(m) for m in messages],
            "temperature": temperature,
            "stream": False,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        # v1.2.0: sanitize schemas for the local server (older Ollama 400s
        # on unknown JSON-Schema keywords like default/minimum/maximum).
        wire_tools = sanitize_tools_for_compat(tools) if tools else None
        if wire_tools:
            payload["tools"] = wire_tools
        # Issue 8: pass json_mode through so chat_json() works with tool calls
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        log.info(
            "ollama_openai_compat_request",
            model=model,
            messages=len(messages),
            has_tools=bool(wire_tools),
            json_mode=json_mode,
        )

        tools_fallback_used = False
        wire = list(messages)
        # Shrink budget: the native-path window when known, else the
        # conservative cross-provider default (Ollama's /v1 serving context
        # is whatever OLLAMA_CONTEXT_LENGTH/model default is — unknowable
        # from here, so stay small).
        shrink_budget = prompt_budget(num_ctx) if num_ctx else DEFAULT_PROMPT_BUDGET_TOKENS
        shrink_attempt = 0
        try:
            # v2.0.1: transient-failure retry — see ai/resilience.py. The
            # 400-with-tools fallback below is untouched: 400 is a permanent
            # status, so post_with_resilience returns it as-is for inspection.
            while True:
                payload["messages"] = [_build_openai_message(m) for m in wire]
                r = await post_with_resilience(
                    self._client,
                    "/v1/chat/completions",
                    json=payload,
                    # v2.0.14-rc5: same local read timeout as the native
                    # paths — /v1 tool rounds were also capped at the raw
                    # 60 s kwarg on slow hosts.
                    timeout=_local_chat_timeout(timeout),
                    label="ollama:chat_tools",
                )
                if r.status_code == 400:
                    server_body = r.text[:300]
                    # v2.0.14-rc4: overflow → shrink → retry WITH tools.
                    if looks_like_context_length_error(400, server_body) and shrink_attempt < 2:
                        shrink_attempt += 1
                        wire, rep = fit_messages_to_budget(
                            wire, shrink_budget // (2**shrink_attempt)
                        )
                        log.warning(
                            "ollama_v1_context_overflow_shrunk_retry",
                            attempt=shrink_attempt,
                            budget=shrink_budget // (2**shrink_attempt),
                            dropped_turns=rep.dropped_turns,
                            trimmed_messages=rep.trimmed_messages,
                        )
                        continue
                    if wire_tools:
                        # v1.2.0 no-tools fallback: some models (or older servers)
                        # reject ANY tool payload with 400 — e.g. models whose
                        # template lacks tool support. Retry ONCE without tools so
                        # the user gets an answer instead of "HTTP 502: Model call
                        # failed". The turn is then un-grounded by design; the hint
                        # tells the model to say so instead of hallucinating runs.
                        log.warning(
                            "ollama_tools_rejected_retrying_without_tools",
                            model=model,
                            server_body=server_body,
                        )
                        tools_fallback_used = True
                        fallback_messages = [
                            *wire,
                            Message(role="system", content=_TOOL_FALLBACK_HINT),
                        ]
                        retry_payload = {
                            **payload,
                            "messages": [_build_openai_message(m) for m in fallback_messages],
                        }
                        retry_payload.pop("tools", None)
                        retry_payload.pop("response_format", None)
                        r = await post_with_resilience(
                            self._client,
                            "/v1/chat/completions",
                            json=retry_payload,
                            timeout=_local_chat_timeout(timeout),
                            label="ollama:chat_tools_fallback",
                        )
                break
            r.raise_for_status()
        except httpx.TimeoutException as e:
            # v2.0.14-rc5: friendly wording on the /v1 path too (empty-string
            # httpx message otherwise).
            _s = local_chat_read_timeout_s()
            raise ModelProviderError(
                f"[ollama] the model did not respond within {_s:.0f}s (read timeout) "
                "on the /v1 tool path. Raise CORPUSMIND_LOCAL_CHAT_READ_TIMEOUT_S, "
                "use a smaller model, or lower num_ctx (CORPUSMIND_OLLAMA_NUM_CTX)."
            ) from e
        except httpx.HTTPError as e:
            server_body = ""
            resp = getattr(e, "response", None)
            if resp is not None:
                try:
                    server_body = resp.text[:300]
                except Exception:
                    server_body = ""
            raise ModelProviderError(
                f"[ollama] tool-call request failed: {e}"
                + (f" - server said: {server_body}" if server_body else "")
            ) from e

        data = r.json()
        if tools_fallback_used:
            # Marker so callers (assistant) can tell the user grounding was
            # skipped for this turn.
            data["_tools_fallback"] = True
        try:
            choice = data["choices"][0]
            msg = choice["message"]
            content = msg.get("content") or ""
        except (KeyError, IndexError) as e:
            raise ModelProviderError(f"[ollama] unexpected tool-call response: {data}") from e

        # Issue 8: strip Qwen3 thinking text that leaks into content
        if self._is_qwen3(model) and content:
            content = _strip_thinking(content)

        # Issue 8: some models return empty content when they only want to
        # make tool calls — this is valid, not an error. Return the empty
        # content and let the caller check raw["choices"][0]["message"]
        # for tool_calls.
        if not content and not msg.get("tool_calls"):
            log.warning("ollama_openai_compat_empty_content", model=model, raw=_debug_raw(data))

        return ChatResponse(
            content=content, model=data.get("model", model), provider=self.name, raw=data
        )

    # --- stream (native /api/chat with stream=true) ---
    async def stream(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> AsyncIterator[str]:
        model_name = model or self.default_model
        # v2.0.14-rc4: same resolved context window as chat() — the streaming
        # path used to run at the model's small serving default.
        num_ctx, ctx_profile = await self._resolve_num_ctx(model_name)
        self._log_ctx_profile(ctx_profile)
        payload = {
            "model": model_name,
            "messages": [_build_ollama_message(m) for m in messages],
            "stream": True,
            "think": False,
            # v2.0.14-rc6: pin the model after a streamed call too — chat()
            # always did this; stream() used to let the idle timer lapse.
            "keep_alive": os.environ.get("CORPUSMIND_OLLAMA_KEEP_ALIVE", "30m"),
            "options": {
                "temperature": temperature,
                "num_predict": 1024 if self._is_qwen3(model_name) else 512,
                "num_ctx": num_ctx,
            },
        }
        try:
            # v2.0.1: retry the connect/headers phase only (see ai/resilience.py).
            r = await stream_with_resilience(
                self._client, "POST", "/api/chat", json=payload, timeout=timeout, label="ollama:stream"
            )
            try:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                        # /api/chat streaming: { "message": { "content": "..." }, "done": false }
                        msg = chunk.get("message", {})
                        delta = msg.get("content", "")
                        if delta:
                            yield delta
                        if chunk.get("done"):
                            return
                    except json.JSONDecodeError:
                        log.debug("ollama_stream_unparsable", line=line[:200])
                        continue
            finally:
                await r.aclose()
        except httpx.HTTPError as e:
            # v1.2.10: same empty-stringify guard as the chat path above.
            raise ModelProviderError(
                f"[ollama] stream failed: {type(e).__name__}: {e}"
            ) from e

    # --- v1.2.3: embed via the modern batch endpoint /api/embed ---
    #
    # History: this used to POST one legacy /api/embeddings (single "prompt")
    # per text with a 30 s timeout and no retry. The FIRST call after Ollama
    # starts must load the model into memory (bge-m3 ≈ 1.2 GB), which alone
    # can exceed 30 s — and httpx timeouts stringify to an EMPTY message, so
    # users saw the opaque "[ollama] embed failed: " and the API layer
    # misclassified it as embedding_model_missing (409 → "run ollama pull",
    # which fixes nothing because the model IS installed). Now: batch
    # /api/embed + request-level keep_alive (model stays resident between
    # calls), 120 s default timeout, ONE automatic retry on timeout, and
    # timeouts raise EmbeddingTimeoutError (→ API 503 embedding_timeout)
    # instead of being indistinguishable from every other failure. Every
    # error message includes the exception type so it can never be empty.
    _EMBED_TIMEOUT_S = 120.0
    _EMBED_ATTEMPTS = 2
    # v1.2.5: texts per /api/embed request when a large batch is chunked —
    # see _embed_chunk_size() and embed_batch().
    _EMBED_BATCH_CHUNK = 64

    @staticmethod
    def _embed_keep_alive() -> str:
        """Request-level keep_alive so the model stays resident after each call.

        Override with CORPUSMIND_OLLAMA_EMBED_KEEP_ALIVE (Ollama duration
        string, e.g. "5m" / "1h"). Without this, Ollama unloads an idle model
        and every burst after a pause pays the cold load again.
        """
        import os

        return os.environ.get("CORPUSMIND_OLLAMA_EMBED_KEEP_ALIVE", "30m")

    def _embed_timeout(self, timeout: float | None) -> float:
        if timeout is not None:
            return float(timeout)
        # v1.2.4: honour CORPUSMIND_EMBED_TIMEOUT_S (seconds) so hosts that
        # need longer than the 120 s default for a cold model load can raise
        # it without a rebuild. Shared with semantic/vector_kwic.py, which
        # passes the same value explicitly on every Vector KWIC embed call.
        import os

        raw = os.environ.get("CORPUSMIND_EMBED_TIMEOUT_S", "").strip()
        if raw:
            try:
                return max(30.0, float(raw))
            except ValueError:
                log.warning("bad_CORPUSMIND_EMBED_TIMEOUT_S", value=raw)
        return self._EMBED_TIMEOUT_S

    def _embed_chunk_size(self) -> int:
        """v1.2.5: texts per /api/embed request when chunking large batches.

        Vector KWIC embeds up to 1500 context windows; sent as ONE request,
        a CPU-only Ollama needs minutes to answer it and the client
        ReadTimeout fires even with the model warm (the common case on
        Windows hosts without GPU compute — user field report). 64 texts
        keep each request in the seconds range on CPU while still
        amortising HTTP round-trips. Override with CORPUSMIND_EMBED_BATCH
        (integer, floor 1; a bad value silently keeps the default).
        """
        import os

        raw = os.environ.get("CORPUSMIND_EMBED_BATCH", "").strip()
        if raw:
            try:
                return max(1, int(raw))
            except ValueError:
                log.warning("bad_CORPUSMIND_EMBED_BATCH", value=raw)
        return self._EMBED_BATCH_CHUNK

    async def _post_embed_with_retry(
        self, url: str, payload: dict[str, Any], timeout_s: float, model_name: str
    ) -> httpx.Response:
        """POST an embed payload, retrying ONCE on transport errors.

        v1.2.5: the retryable set widened from timeouts-only to ANY
        httpx.TransportError — Ollama dropping the connection
        (RemoteProtocolError) or being momentarily unreachable
        (ConnectError) is often transient (crash + auto-restart under RAM
        pressure), and one cheap retry recovers it.

        httpx.TimeoutException → EmbeddingTimeoutError after the final
        attempt; other TransportErrors → EmbeddingConnectionError.
        httpx.HTTPStatusError / other HTTPError propagate to the caller (the
        404 fallback and generic wrapping live in embed_batch/_embed_legacy).
        """
        last: Exception | None = None
        for attempt in range(1, self._EMBED_ATTEMPTS + 1):
            try:
                r = await self._client.post(url, json=payload, timeout=timeout_s)
                r.raise_for_status()
                return r
            except httpx.TransportError as e:
                last = e
                log.warning(
                    "ollama_embed_transport_error",
                    attempt=attempt,
                    attempts=self._EMBED_ATTEMPTS,
                    timeout_s=timeout_s,
                    model=model_name,
                    error_type=type(e).__name__,
                    hint="cold loads exceed the timeout; dropped connections "
                    "and refused dials are often transient - keep_alive keeps "
                    "a warm model resident between attempts",
                )
        # v1.2.5: report the request size and name BOTH failure modes. The
        # message used to assume a cold model load, which mislead users who
        # had already warmed the model and were timing out on a large batch
        # against a CPU-only Ollama (Windows 11 field report).
        n_texts = len(payload.get("input") or [payload.get("prompt", "")])
        if isinstance(last, httpx.TimeoutException):
            raise EmbeddingTimeoutError(
                f"[ollama] embed timed out: {type(last).__name__} after {timeout_s:.0f}s "
                f"x{self._EMBED_ATTEMPTS} attempts (model '{model_name}', {n_texts} "
                "text(s) in the request). If the model was already warm, the batch is "
                "likely too large for CPU-only inference - narrow the search or raise "
                "CORPUSMIND_EMBED_TIMEOUT_S. Otherwise the first call after Ollama "
                "starts loads the model into memory and can take 1-2 minutes; the "
                "automatic retry also timed out, so the host may be slow or low on RAM.",
                timeout_s=timeout_s,
            ) from last
        raise EmbeddingConnectionError(
            f"[ollama] embed connection failed: {type(last).__name__} after "
            f"{self._EMBED_ATTEMPTS} attempts (model '{model_name}', {n_texts} "
            "text(s) in the request). Ollama dropped or refused the connection - "
            "it may have crashed, restarted, or is not running. Check Ollama "
            "(system tray or `ollama serve`), then press 'Warm up model' and run "
            "the search again. The model is installed; no pull is needed."
        ) from last

    async def embed(
        self,
        text: str,
        *,
        model: str | None = None,
        timeout: float | None = 120.0,
    ) -> EmbeddingResponse:
        return (await self.embed_batch([text], model=model, timeout=timeout))[0]

    async def embed_batch(
        self,
        texts: list[str],
        *,
        model: str | None = None,
        timeout: float | None = 120.0,
    ) -> list[EmbeddingResponse]:
        """Embed texts, chunking large batches into bounded /api/embed requests.

        v1.2.5: a single huge batch (Vector KWIC embeds up to 1500 windows)
        can outlast the client timeout on CPU-only hosts even when the model
        is warm. Batches larger than _embed_chunk_size() are split into
        sequential sub-requests of that size; results are concatenated in
        input order, so callers see identical output either way. Each chunk
        gets the same timeout and one automatic retry, and keep_alive pins
        the model across chunks.
        """
        chunk = self._embed_chunk_size()
        if len(texts) <= chunk:
            return await self._embed_batch_single(texts, model=model, timeout=timeout)
        out: list[EmbeddingResponse] = []
        for i in range(0, len(texts), chunk):
            out.extend(
                await self._embed_batch_single(
                    texts[i : i + chunk], model=model, timeout=timeout
                )
            )
        return out

    async def _embed_batch_single(
        self,
        texts: list[str],
        *,
        model: str | None = None,
        timeout: float | None = 120.0,
    ) -> list[EmbeddingResponse]:
        """One /api/embed request (≤ chunk size) — the pre-1.2.5 embed_batch."""
        model_name = model or "nomic-embed-text"
        timeout_s = self._embed_timeout(timeout)
        payload: dict[str, Any] = {
            "model": model_name,
            "input": list(texts),
            "keep_alive": self._embed_keep_alive(),
        }
        try:
            r = await self._post_embed_with_retry("/api/embed", payload, timeout_s, model_name)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                # Ollama < 0.1.32 has no /api/embed — fall back to the legacy
                # single-prompt endpoint (per text; same timeout/retry rules).
                return await self._embed_legacy(texts, model_name, timeout_s)
            raise ModelProviderError(
                f"[ollama] embed failed: {type(e).__name__}: {e}"
            ) from e
        except httpx.HTTPError as e:
            raise ModelProviderError(f"[ollama] embed failed: {type(e).__name__}: {e}") from e
        data = r.json()
        embs = data.get("embeddings")
        if not isinstance(embs, list) or len(embs) != len(texts):
            raise ModelProviderError(
                f"[ollama] unexpected batch embedding shape: expected {len(texts)} "
                f"vector(s), got {_debug_raw(embs)}"
            )
        return [
            EmbeddingResponse(
                vector=list(vec), model=data.get("model", model_name), provider=self.name
            )
            for vec in embs
        ]

    async def _embed_legacy(
        self, texts: list[str], model_name: str, timeout_s: float
    ) -> list[EmbeddingResponse]:
        """Pre-0.1.32 fallback: one /api/embeddings call per text."""
        out: list[EmbeddingResponse] = []
        for t in texts:
            payload = {"model": model_name, "prompt": t}
            try:
                r = await self._post_embed_with_retry(
                    "/api/embeddings", payload, timeout_s, model_name
                )
            except httpx.HTTPError as e:
                raise ModelProviderError(
                    f"[ollama] embed failed: {type(e).__name__}: {e}"
                ) from e
            data = r.json()
            try:
                vec = data["embedding"]
            except KeyError as e:
                raise ModelProviderError(
                    f"[ollama] unexpected embedding shape: {_debug_raw(data)}"
                ) from e
            out.append(
                EmbeddingResponse(
                    vector=vec, model=data.get("model", model_name), provider=self.name
                )
            )
        return out

    # --- list models (native /api/tags) ---
    async def list_models(self) -> list[str]:
        try:
            r = await self._client.get("/api/tags", timeout=10.0)
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("ollama_list_models_failed", error=str(e))
            return []
        data = r.json()
        models = data.get("models", [])
        return [m.get("name", "") for m in models if m.get("name")]

    # --- v1.2.4: model management (delete downloaded models) ---
    async def delete_model(self, name: str) -> None:
        """Delete a downloaded model from Ollama (POST /api/delete)."""
        try:
            r = await self._client.request(
                "DELETE", "/api/delete", json={"model": name}, timeout=30.0
            )
        except httpx.HTTPError as e:
            raise ModelProviderError(
                f"[ollama] delete failed: {type(e).__name__}: {e}"
            ) from e
        if r.status_code == 404:
            raise OllamaModelNotFoundError(
                f"Model '{name}' is not installed in Ollama (already deleted "
                "or never downloaded)."
            )
        if r.status_code != 200:
            body = ""
            try:
                body = str(r.json().get("error", ""))
            except Exception:
                body = r.text[:200]
            raise ModelProviderError(
                f"[ollama] delete failed: HTTP {r.status_code}: {body or 'unknown error'}"
            )
        log.info("ollama_model_deleted", model=name)

    # --- v1.2.0: model capability lookups (tool support) ---
    async def _tags_models(self) -> list[dict[str, Any]]:
        """Raw /api/tags model entries, cached for 30 s (best-effort)."""
        now = time.monotonic()
        if self._tags_cache is not None and (now - self._tags_cache_at) < 30.0:
            return self._tags_cache
        try:
            r = await self._client.get("/api/tags", timeout=10.0)
            r.raise_for_status()
            self._tags_cache = r.json().get("models", [])
            self._tags_cache_at = now
        except httpx.HTTPError as e:
            log.debug("ollama_tags_lookup_failed", error=str(e))
        return self._tags_cache or []

    async def supports_tools(self, model: str | None = None) -> bool:
        """Whether the model advertises the 'tools' capability.

        Ollama ≥ 0.5 lists per-model ``capabilities`` in /api/tags;
        embedding/vision-only models 400 on tool payloads, so the caller
        should skip tools for them. Older Ollama (no capability info)
        returns True — the no-tools fallback in ``_chat_openai_compat``
        covers whatever that version still rejects.
        """
        wanted = model or self.default_model
        for m in await self._tags_models():
            name = m.get("name", "")
            if model_name_matches(name, wanted):
                caps = m.get("capabilities")
                if not caps:
                    return True  # older Ollama — no capability info
                return "tools" in caps
        return True

    async def pick_default_model(self) -> str | None:
        """First tool-capable model, else first model, else None.

        Auto-selection used to take the FIRST installed model, which is
        frequently an embedding model (e.g. nomic-embed-text) — every
        grounded turn then died with a 400.
        """
        models = await self._tags_models()
        if not models:
            return None
        for m in models:
            caps = m.get("capabilities")
            if caps and "tools" in caps and m.get("name"):
                return m["name"]
        return models[0].get("name")

    async def supports_vision(self, model: str | None = None) -> bool:
        """Whether the model advertises the 'vision' capability (v1.2.0).

        Ollama lists per-model ``capabilities`` in /api/tags (e.g.
        ["vision", "tools", "completion"]). Older Ollama versions omit
        the field entirely — fall back to a name heuristic (vl/vision/
        llava/moondream/gemma…) rather than guessing True, because calling
        a text-only model with image bytes fails in confusing ways.
        """
        wanted = model or self.default_model
        for m in await self._tags_models():
            name = m.get("name", "")
            if model_name_matches(name, wanted):
                caps = m.get("capabilities")
                if caps:
                    return "vision" in caps
                break  # found the model but no capability info → name heuristic
        return _name_suggests_vision(wanted)

    async def pick_vision_model(self) -> str | None:
        """First vision-capable model, else first name-hint match, else None.

        Returns None when nothing looks vision-capable — the vision
        endpoints turn that into an actionable 400 ("ollama pull
        qwen3-vl:2b") instead of silently calling a text-only model.
        """
        models = await self._tags_models()
        if not models:
            return None
        for m in models:
            caps = m.get("capabilities")
            if caps and "vision" in caps and m.get("name"):
                return m["name"]
        for m in models:
            name = m.get("name", "")
            if name and _name_suggests_vision(name):
                return name
        return None

    # --- health (multi-URL with fallback) ---
    async def health(self) -> bool:
        """
        Multi-URL health check with 5-second timeout.

        Tries in order:
          1. Configured base_url /api/tags
          2. http://127.0.0.1:11434/api/tags (IPv4 explicit)
          3. http://localhost:11434/api/tags (fallback)
        """
        urls = [
            f"{self.base_url}/api/tags",
            "http://127.0.0.1:11434/api/tags",
            "http://localhost:11434/api/tags",
        ]

        for url in urls:
            try:
                r = await self._client.get(url, timeout=5.0)
                if r.status_code == 200:
                    log.info("ollama_health_ok", url=url)
                    return True
                log.warning("ollama_health_status", url=url, status=r.status_code)
            except httpx.HTTPError as e:
                log.warning("ollama_health_failed", url=url, error=str(e))
                continue

        log.warning("ollama_health_all_failed")
        return False


# --------------------------------------------------------------------------- #
# Concrete providers (LM Studio, Cloud)
# --------------------------------------------------------------------------- #


class LMStudioProvider(_OpenAICompatibleProvider):
    name = "lmstudio"
    # v1.2.14-8 (r8, P0-3a): LM Studio serves /api/v0/models with per-model
    # type (llm|vlm|embeddings) + state (loaded|not-loaded) — the primary
    # source for chat-model auto-selection.
    v0_models_enabled = True
    # v2.0.8 (B12): local provider — one longer attempt, no read retry.
    retry_read_timeouts = False

    def _wire_messages(self, messages: list[Message]) -> list[Message]:
        """v2.0.8 (B13): LM Studio rejects CONSECUTIVE user messages and a
        TRAILING system message (both produced by the grounded loop). Merge
        user runs; move trailing system content into a user message.

        Implemented with explicit prev/last tail references and ``pop()``
        instead of negative positional indexing — source guard 1 bans
        negative-index lookups across engine/ai (the v1.2.7 USAS bug
        class), and the B13 commit tripped it in CI. The wire behaviour is
        unchanged and pinned by tests/test_v208_providers_b10_13.py.
        """
        wire = _flatten_tool_history(messages)
        out: list[Message] = []
        prev: Message | None = None  # the element before `last` in out
        last: Message | None = None  # the tail of out

        for m in wire:
            if m.role == "user" and last is not None and last.role == "user":
                # fold the consecutive-user run into one message
                folded = Message(
                    role="user",
                    content=(last.content or "") + "\n\n" + (m.content or ""),
                )
                out.pop()  # drop the tail being folded (no args = last)
                out.append(folded)
                last = folded  # prev unchanged
            else:
                out.append(m)
                prev, last = last, m

        if last is not None and last.role == "system":
            # TRAILING system: fold its content into the preceding user
            # message (the new tail after the pop), or re-emit it as a user
            # message when there is none.
            sys_content = last.content or ""
            out.pop()  # drop the trailing system
            if prev is not None and prev.role == "user":
                folded = Message(
                    role="user",
                    content=(prev.content or "") + "\n\n" + sys_content,
                )
                out.pop()  # replace the folded tail
                out.append(folded)
                prev, last = None, folded
            else:
                user_msg = Message(role="user", content=sys_content)
                out.append(user_msg)
                prev, last = prev, user_msg
        return out

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.lmstudio_base_url
        self.default_model = settings.lmstudio_default_model
        # v1.2.14-8 (r8, P0-3c): optional Bearer key (LM Studio behind a
        # tunnel that requires token auth). Empty → no Authorization header.
        api_key = getattr(settings, "lmstudio_api_key", "")
        if api_key:
            self.auth_header = f"Bearer {api_key}"
        super().__init__(settings)

    async def supports_vision(self, model: str | None = None) -> bool:
        """LM Studio exposes no per-model capability list — use name hints.

        /v1/models returns bare names; qwen*-vl, gemma3, llava etc. accept
        images, plain chat models don't. Users can always pass an explicit
        model name to override the heuristic.
        """
        return _name_suggests_vision(model or self.default_model)

    async def pick_vision_model(self) -> str | None:
        """First installed model whose name suggests vision support."""
        try:
            models = await self.list_models()
        except Exception:
            return None
        for name in models:
            if _name_suggests_vision(name):
                return name
        return None


class CloudProvider(_OpenAICompatibleProvider):
    """
    Opt-in cloud provider (Anthropic / OpenAI / compatible gateways).

    OFF by default (§4 Principle 1). The UI shows an unmissable indicator when
    a request is routed here (§7.5). If `cloud_disabled_hard` is set in settings,
    every method raises CloudDisabledError — this is the belt-and-suspenders
    guarantee required by §13.2 for shared/institutional machines.
    """

    name = "cloud"

    def __init__(self, settings: Settings) -> None:
        if settings.cloud_provider == "none":
            self.base_url = ""
            self.default_model = ""
            self.auth_header = None
            self._disabled = True
            super().__init__(settings)
            return

        if settings.cloud_disabled_hard:
            raise CloudDisabledError(
                "Cloud provider is hard-disabled in settings (CORPUSMIND_CLOUD_DISABLED_HARD=1)."
            )

        if not settings.cloud_api_key:
            raise CloudDisabledError(
                "Cloud provider selected but CORPUSMIND_CLOUD_API_KEY is empty."
            )

        self.base_url = settings.cloud_base_url or self._default_base_url(settings.cloud_provider)
        if settings.cloud_provider == "custom" and not settings.cloud_base_url:
            raise CloudDisabledError(
                "The 'custom' cloud provider requires a Base URL "
                "(any OpenAI-compatible endpoint, e.g. https://api.deepseek.com/v1)."
            )
        self.default_model = settings.cloud_default_model
        if not self.default_model and settings.cloud_provider == "gemini":
            # Sensible fallback so a bare API key works out of the box;
            # the OpenAI-compat /models listing can still override.
            self.default_model = DEFAULT_GEMINI_MODEL
        self.auth_header = f"Bearer {settings.cloud_api_key}"
        self._disabled = False
        super().__init__(settings)

    @staticmethod
    def _default_base_url(provider: str) -> str:
        return {
            "openai": "https://api.openai.com/v1",
            "anthropic": "https://api.anthropic.com/v1",
            # v1.2.1: Google Gemini via its OpenAI-compatible endpoint —
            # same /chat/completions wire format, Bearer auth with the
            # AI Studio key. No native SDK needed.
            "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
            # v1.2.1: any OpenAI-compatible cloud (DeepSeek, Mistral, Groq,
            # OpenRouter, xAI, Together, …) — cloud_base_url is REQUIRED.
            "custom": "",
        }.get(provider, "")

    async def pick_vision_model(self) -> str | None:
        """Cloud models are assumed multimodal-capable when explicitly set.

        The user configured ``cloud_default_model`` deliberately (gpt-4o,
        claude, gemini… — all accept images). If unset, first listed model.
        """
        return self.default_model or None

    def _default_headers(self) -> dict[str, str]:
        # Issue 7 fix: Anthropic requires an anthropic-version header on its
        # native API and accepts (documents) it on the OpenAI-compat endpoint.
        h = super()._default_headers()
        if self.settings.cloud_provider == "anthropic":
            h["anthropic-version"] = "2023-06-01"
        return h

    def _chat_payload_extras(self) -> dict[str, Any]:
        # post-v2.0.1: opt-in reasoning_effort for reasoning-style cloud
        # models (Gemini 3.x cannot turn thinking OFF; "low" keeps a grounded
        # tool round inside the chat deadline). Empty setting = field not
        # sent — gateways that don't know it may 400, so this stays opt-in
        # via CORPUSMIND_CLOUD_REASONING_EFFORT.
        effort = (self.settings.cloud_reasoning_effort or "").strip()
        return {"reasoning_effort": effort} if effort else {}

    async def _enforce(self) -> None:
        if self._disabled or self.settings.cloud_disabled_hard:
            raise CloudDisabledError(
                "Cloud provider is disabled. Enable in Settings → AI → Cloud, and acknowledge the data-leaving-device indicator."
            )

    async def chat(self, *args: Any, **kwargs: Any) -> ChatResponse:
        await self._enforce()
        return await super().chat(*args, **kwargs)

    async def stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[str]:
        await self._enforce()
        async for chunk in super().stream(*args, **kwargs):
            yield chunk

    async def embed(self, *args: Any, **kwargs: Any) -> EmbeddingResponse:
        await self._enforce()
        return await super().embed(*args, **kwargs)


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #


class ProviderRegistry:
    """
    Lazily-instantiated provider registry. The active provider is selected per
    request (so a user can route one query to local-Ollama and another to cloud
    without restarting). Defaults to `ollama`.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._instances: dict[str, ModelProvider] = {}

    def get(self, name: str | None = None) -> ModelProvider:
        name = (name or "ollama").lower()
        if name not in self._instances:
            self._instances[name] = self._build(name)
        return self._instances[name]

    def _build(self, name: str) -> ModelProvider:
        if name == "ollama":
            return OllamaProvider(self.settings)
        if name == "lmstudio":
            return LMStudioProvider(self.settings)
        if name == "cloud":
            return CloudProvider(self.settings)
        raise ModelProviderError(f"Unknown model provider: {name}")

    async def aclose(self) -> None:
        for p in self._instances.values():
            close = getattr(p, "aclose", None)
            if close:
                await close()
        self._instances.clear()

    def invalidate(self, name: str) -> None:
        """Drop a cached provider instance so the next .get() rebuilds it
        from current settings - needed after a runtime credential change."""
        self._instances.pop(name, None)
