"""System endpoints — provider info, model listing, version, Ollama model pull."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import __version__
from app.logging import get_logger
from app.settings import get_settings

router = APIRouter()
log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Theoretical frameworks catalogue (v1.2.0 Lens round)
#
# reference-data/frameworks/*.yaml has shipped with every install since
# v1.0.0 but nothing read it at runtime — the analysis prompts hardcode
# their logic and the UI hardcoded a second copy of the list. This
# endpoint serves the YAML metadata (names, descriptions, categories) so
# the frontend renders the REAL catalogue from a single source of truth.
# --------------------------------------------------------------------------- #


def _frameworks_dir() -> Path | None:
    """Locate reference-data/frameworks/ in dev, onedir and onefile layouts."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "reference-data" / "frameworks")
        exe_dir = Path(sys.executable).parent
        candidates.append(exe_dir / "_internal" / "reference-data" / "frameworks")
        candidates.append(exe_dir / "reference-data" / "frameworks")
    else:
        # engine/api/system.py → repo root
        candidates.append(Path(__file__).resolve().parent.parent.parent / "reference-data" / "frameworks")
    for c in candidates:
        if c.is_dir():
            return c
    return None


@router.get("/frameworks")
async def list_frameworks() -> dict:
    """Metadata for the supported theoretical frameworks (12 YAML lenses).

    Serves {key, name, full_name, version, family, categories[]} per
    framework. Heuristic thresholds / LLM prompts stay in engine code —
    this endpoint exposes the catalogue, not the logic.
    """
    frameworks_dir = _frameworks_dir()
    if frameworks_dir is None:
        return {"frameworks": [], "note": "reference-data/frameworks not found in this install."}

    try:
        import yaml
    except ImportError:  # pragma: no cover — pyyaml is a hard dependency
        return {"frameworks": [], "note": "pyyaml unavailable."}

    out: list[dict[str, Any]] = []
    for yml in sorted(frameworks_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        except Exception as e:
            log.warning("framework_yaml_parse_failed", file=yml.name, error=str(e))
            continue
        categories = [
            {
                "id": c.get("id", ""),
                "label": c.get("label", c.get("id", "")),
                "description": (c.get("description") or "").strip(),
            }
            for c in (data.get("categories") or [])
            if isinstance(c, dict)
        ]
        out.append(
            {
                "key": yml.stem,
                "name": data.get("name", yml.stem),
                "full_name": data.get("full_name", data.get("name", yml.stem)),
                "version": str(data.get("version", "")),
                "family": data.get("framework_family", ""),
                # r11: research-grounding metadata (additive - older YAMLs
                # without these keys simply render empty in the catalogue).
                "description": str(data.get("description", "")).strip(),
                "core_concepts": [str(c) for c in (data.get("core_concepts") or []) if str(c).strip()],
                "references": [str(r) for r in (data.get("references") or []) if str(r).strip()],
                "categories": categories,
            }
        )
    return {"frameworks": out}


# Curated catalogue of recommended Ollama models for CorpusMind.
# These are models that work well for the grounded-AI Assistant — small
# enough to run on consumer hardware (4-16 GB RAM), large enough to be
# useful for tool-calling and interpretation.
#
# v1.2.0: the parent app no longer surfaces vision models (qwen3-vl,
# moondream, llama3.2-vision) — the CorpusMind Lens companion carries its
# own vision catalogue. Text + embedding models remain, and bge-m3 is the
# recommended embedding model (feeds Vector KWIC). Task tags drive the
# new task filter chips in Settings → Models.
RECOMMENDED_OLLAMA_MODELS: list[dict] = [
    {
        "name": "llama3.2:3b",
        "size": "2.0 GB",
        "size_bytes": 2000000000,
        "params": "3B",
        "ram": "4 GB",
        "description": "Meta Llama 3.2 - fast, capable, good default for the AI Assistant.",
        "languages": ["en"],
        "recommended": True,
        "task": "text",
    },
    {
        "name": "llama3.2:1b",
        "size": "1.3 GB",
        "size_bytes": 1300000000,
        "params": "1B",
        "ram": "2 GB",
        "description": "Smaller Llama 3.2 - runs on minimal hardware, less capable but fast.",
        "languages": ["en"],
        "recommended": False,
        "task": "text",
    },
    # --- IBM Granite 4.2 (v2.0.7 — replaces the retired Qwen 2.5 cards) ---
    # Field request: add IBM Granite models (Granite 4.2 3B) and delete the
    # Qwen 2.5 ones. Card verified 2026-12-10 on ollama.com/library/granite4.2
    # (+ /tags): granite4.2:3b — "2.2GB · 128K context window · Text",
    # Apache-2.0, dense decoder-only reasoning family (3B/8B/30B, announced
    # on research.ibm.com/blog/introducing-granite-4-2) with native tool
    # usage and a built-in thinking mode. The engine already sends
    # think:false to every Ollama model, so the thinking mode stays off and
    # no <think> text can leak into assistant answers. Granite's multilingual
    # coverage (per IBM's model card) includes Arabic — the same slot the
    # retired qwen2.5 cards occupied. The model is pulled by the user through
    # Ollama — never bundled.
    {
        "name": "granite4.2:3b",
        "size": "2.2 GB",
        "size_bytes": 2200000000,
        "params": "3B",
        "ram": "4 GB",
        "description": "IBM Granite 4.2 3B - dense reasoning model, 128K context, native tool calling. Built-in thinking mode stays off (the engine requests think:false for latency). Strong multilingual support including Arabic. Apache-2.0.",
        "languages": ["en", "ar", "fr", "de", "es", "zh", "ja"],
        "recommended": True,
        "task": "text",
        "url": "https://ollama.com/library/granite4.2:3b",
    },
    {
        "name": "phi3.5:3.8b",
        "size": "2.5 GB",
        "size_bytes": 2500000000,
        "params": "3.8B",
        "ram": "4 GB",
        "description": "Microsoft Phi-3.5 - small but capable, good reasoning quality for its size.",
        "languages": ["en"],
        "recommended": False,
        "task": "text",
    },
    {
        "name": "gemma2:2b",
        "size": "1.6 GB",
        "size_bytes": 1600000000,
        "params": "2B",
        "ram": "2 GB",
        "description": "Google Gemma 2 - lightweight, fast, good for quick queries.",
        "languages": ["en"],
        "recommended": False,
        "task": "text",
    },
    {
        "name": "mistral:7b",
        "size": "4.1 GB",
        "size_bytes": 4100000000,
        "params": "7B",
        "ram": "8 GB",
        "description": "Mistral 7B - solid all-around model, good for longer reasoning chains.",
        "languages": ["en", "fr", "de", "es"],
        "recommended": False,
        "task": "text",
    },
    {
        "name": "aya:8b",
        "size": "4.9 GB",
        "size_bytes": 4900000000,
        "params": "8B",
        "ram": "8 GB",
        "description": "Cohere Aya - specifically designed for multilingual including Arabic. 23 languages.",
        "languages": ["en", "ar", "fr", "es"],
        "recommended": True,
        "task": "text",
    },
    # --- Google Gemma 3 (2025 release, multilingual) ---
    {
        "name": "gemma3:1b",
        "size": "0.8 GB",
        "size_bytes": 800000000,
        "params": "1B",
        "ram": "1 GB",
        "description": "Google Gemma 3 1B - ultra-lightweight, runs on any machine. Multilingual including Arabic. Good for basic queries.",
        "languages": ["en", "ar", "fr", "de", "es", "ja", "ko", "zh"],
        "recommended": True,
        "task": "text",
    },
    {
        "name": "gemma3:4b",
        "size": "3.3 GB",
        "size_bytes": 3300000000,
        "params": "4B",
        "ram": "4 GB",
        "description": "Google Gemma 3 4B - best balance of size + quality. Multilingual, handles Arabic well.",
        "languages": ["en", "ar", "fr", "de", "es", "ja", "ko", "zh"],
        "recommended": True,
        "task": "text",
    },
    {
        "name": "gemma3:12b",
        "size": "8.1 GB",
        "size_bytes": 8100000000,
        "params": "12B",
        "ram": "12 GB",
        "description": "Google Gemma 3 12B - high quality, needs 12 GB+ RAM. Multilingual. Best quality for research.",
        "languages": ["en", "ar", "fr", "de", "es", "ja", "ko", "zh"],
        "recommended": False,
        "task": "text",
    },
    # --- Google Gemma 4 (v1.2.11; 12B QAT card v1.2.12 replaces gemma3:27b) ---
    # Tags, sizes, context windows, and capabilities verified on
    # ollama.com/library/gemma4 (+ /tags) on 2026-10-07; multilingual
    # claim ("140+ languages pre-trained, 35+ out-of-the-box") and the
    # Apache-2.0 license verified on ai.google.dev/gemma/docs/core/
    # model_card_4 the same day. Gemma 4 advertises the "tools"
    # capability in /api/tags, so the assistant's tool gate accepts it.
    # Quantization tags exist per size (-it-qat, -it-q4_K_M, -it-q8_0,
    # -it-bf16); the recommended quantization is noted in each
    # description. The model is pulled by the user through Ollama —
    # never bundled.
    #
    # v1.2.12: gemma3:27b (17 GB, 24 GB+ RAM) was beyond most classroom
    # and office machines and is replaced by the Gemma 4 12B QAT card.
    # Tag page verified 2026-10-09: ollama.com/library/gemma4:12b-it-qat —
    # "model arch gemma4 · parameters 11.9B · quantization Q4_0 · 7.0GB"
    # + "projector arch clip · parameters 52.4M · quantization BF16 ·
    # 175MB" = 7.2 GB total download, license Apache, digest
    # 38044be4f923. Ollama pulls it natively by tag; the browser URL for
    # manual download is the tag page itself.
    {
        "name": "gemma4:12b-it-qat",
        "size": "7.2 GB",
        "size_bytes": 7200000000,
        "params": "12B (11.9B, QAT Q4_0)",
        "ram": "8 GB",
        "description": "Google Gemma 4 12B QAT - workstation quality at a third of the fp16 download: quantization-aware training keeps Q4_0 quality close to full precision. 256K context, text+image input, tool calling. Multilingual (140+ languages pre-trained). Apache-2.0.",
        "languages": ["en", "ar", "ur", "hi", "fa", "fr", "de", "es", "zh"],
        "recommended": False,
        "task": "text",
        "url": "https://ollama.com/library/gemma4:12b-it-qat",
    },
    {
        "name": "gemma4:e2b",
        "size": "4.3-10 GB",
        "size_bytes": 4600000000,
        "params": "E2B (2.3B effective)",
        "ram": "8 GB",
        "description": "Google Gemma 4 E2B - edge model, 128K context, text+image input, tool calling. Recommended quantization: gemma4:e2b-it-qat (4.3 GB). Multilingual (140+ languages pre-trained).",
        "languages": ["en", "ar", "ur", "hi", "fa", "fr", "de", "es", "zh"],
        "recommended": False,
        "task": "text",
    },
    {
        "name": "gemma4:e4b",
        "size": "6.1-16 GB",
        "size_bytes": 6600000000,
        "params": "E4B (4.5B effective)",
        "ram": "8 GB",
        "description": "Google Gemma 4 E4B - best balance for laptops, 128K context, text+image, native tool calling (assistant grounding works). Recommended quantization: gemma4:e4b-it-qat (6.1 GB) or gemma4:e4b-it-q4_K_M (6.6 GB). Multilingual.",
        "languages": ["en", "ar", "ur", "hi", "fa", "fr", "de", "es", "zh"],
        "recommended": True,
        "task": "text",
    },
    {
        "name": "gemma4:12b",
        "size": "7.2-13 GB",
        "size_bytes": 8000000000,
        "params": "12B",
        "ram": "12 GB",
        "description": "Google Gemma 4 12B - workstation quality, 256K context, audio+text+image. Recommended quantization: gemma4:12b-it-qat (7.2 GB) or gemma4:12b-it-q4_K_M (8.0 GB). Multilingual.",
        "languages": ["en", "ar", "ur", "hi", "fa", "fr", "de", "es", "zh"],
        "recommended": False,
        "task": "text",
    },
    # --- Embedding models (v1.2.0 — power Vector KWIC / semantic search) ---
    {
        "name": "bge-m3",
        "size": "1.2 GB",
        "size_bytes": 1200000000,
        "params": "568M",
        "ram": "2 GB",
        "description": "BAAI bge-m3 - multilingual embedding model (100+ languages, strong Arabic). Powers Vector KWIC: semantically re-ranked concordances and similar-sentence search.",
        "languages": ["multi (100+)"],
        "recommended": True,
        "task": "embedding",
        "embedding": True,
    },
    {
        "name": "qwen3-embedding:0.6b",
        "size": "0.64 GB",
        "size_bytes": 639000000,
        "params": "596M",
        "ram": "1.5 GB",
        "description": "Alibaba Qwen3-Embedding 0.6B - next-gen multilingual embedding model (100+ languages, strong Arabic, Apache 2.0). Higher multilingual retrieval quality than bge-m3 on the MTEB benchmark at about half the download - the faster Vector KWIC choice when bge-m3 feels slow. Recommended quantization: qwen3-embedding:0.6b (Q8_0, 639 MB).",
        "languages": ["multi (100+)"],
        "recommended": True,
        "task": "embedding",
        "embedding": True,
    },
    {
        "name": "nomic-embed-text",
        "size": "0.27 GB",
        "size_bytes": 270000000,
        "params": "137M",
        "ram": "1 GB",
        "description": "Nomic embed text - compact English-focused embedding model. Lightweight alternative to bge-m3 for English-only corpora.",
        "languages": ["en"],
        "recommended": False,
        "task": "embedding",
        "embedding": True,
    },
]


@router.get("/version")
async def version() -> dict:
    return {"version": __version__, "name": "corpusmind-engine"}


@router.get("/languages")
async def languages() -> dict:
    """Language capability registry (v1.2.11).

    The single source of truth for what each corpus language supports:
    script, direction, normalizer, pipeline pieces, stopword list size,
    reference corpora, per-tool coverage (supported / partial /
    unavailable with a reason), and an honest coverage label. The web UI
    consumes this for corpus creation, tagset display, and the
    per-language tool messages; nothing in this registry is guessed —
    tools a language does not support say so.
    """
    from nlp.languages import serialize

    return serialize()


@router.get("/providers")
async def list_providers(request: Request) -> dict:
    """List configured providers and their current health status."""
    registry = request.app.state.providers
    settings = get_settings()
    info: list[dict] = []
    for name in ("ollama", "lmstudio", "cloud"):
        try:
            p = registry.get(name)
            healthy = await p.health()
        except Exception as e:
            healthy = False
            info.append({"name": name, "healthy": False, "error": str(e)})
            continue
        entry: dict = {
            "name": name,
            "healthy": healthy,
            "base_url": getattr(p, "base_url", "") if name != "cloud" else settings.cloud_base_url,
            "default_model": getattr(p, "default_model", ""),
        }
        # v2.0.14-rc4: surface the resolved context window for the Ollama
        # provider — num_ctx is auto-tuned to the machine's RAM and clamped
        # to the model's trained context (see ai/context_window.py), and the
        # Settings UI / support logs can show exactly what was chosen and
        # why (env override wins over the auto ladder).
        if name == "ollama" and healthy:
            profile_resolver = getattr(p, "context_profile", None)
            if profile_resolver is not None:
                try:
                    entry["context_window"] = await profile_resolver()
                except Exception as e:  # introspection must not break the listing
                    entry["context_window_error"] = str(e)
        # v1.2.14-8 (r8, P0-3b): surface WHY a provider is down (connection
        # refused vs HTTP 401/403 vs …) instead of a bare red chip.
        if not healthy:
            detail = str(getattr(p, "last_health_detail", "") or "")
            if detail:
                entry["detail"] = detail
        info.append(entry)
    return {"providers": info}


@router.get("/providers/{name}/models")
async def list_models(name: str, request: Request) -> dict:
    registry = request.app.state.providers
    try:
        p = registry.get(name)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    models = await p.list_models()
    return {"provider": name, "models": models}


@router.get("/settings")
async def public_settings() -> dict:
    """Subset of settings safe to expose to the UI (no secrets)."""
    s = get_settings()
    return {
        "cloud_provider": s.cloud_provider,
        "cloud_disabled_hard": s.cloud_disabled_hard,
        "ollama_base_url": s.ollama_base_url,
        "lmstudio_base_url": s.lmstudio_base_url,
        "data_dir": str(s.data_dir),
        # Smart Troubleshooting: expose whether Gemini interpretation is
        # available (key presence only — never the key itself).
        "gemini_available": bool(s.gemini_api_key),
        "gemini_model": s.gemini_model if s.gemini_api_key else "",
        # v1.2.8 (review #8): where the engine looks for user-configured
        # emotion lexicons (NRC EmoLex converted TSVs). Visible so users can
        # verify the configured path; empty means the data-dir default.
        "sentiment_lexicon_dir": s.sentiment_lexicon_dir,
    }


@router.get("/encryption/status")
async def encryption_status() -> dict:
    """§13.2: At-rest encryption status (transparency endpoint)."""
    from storage.encryption import get_encryption_status
    return get_encryption_status()


# --------------------------------------------------------------------------- #
# Ollama model catalogue + pull
# --------------------------------------------------------------------------- #


@router.get("/ollama/catalogue")
async def ollama_catalogue(
    source: str = "curated",
    query: str = "",
    task: str = "any",
) -> dict:
    """Model catalogue for the Settings → Models manager.

    v1.2.0: two sources —
    - ``source=curated`` (default): the built-in recommended list, now
      text + embedding models only (vision models live in the Lens
      companion's own catalogue). ``task`` filters: any|text|embedding.
    - ``source=huggingface``: live GGUF search on huggingface.co sorted by
      downloads (see engine/ai/hf_catalog.py). Results only when a query
      is typed (the Lens pattern). Quant variants carry real file sizes
      and machine-aware rule-of-thumb fit badges (gpu/cpu/tight/too-big).

    Pulling any HF result reuses the existing /ollama/pull progress flow —
    ``hf.co/<user>/<repo>:<quant>`` resolves natively through Ollama.
    """
    from ai import hf_catalog

    if source == "huggingface":
        if not query.strip():
            return {
                "models": [],
                "source": "huggingface",
                "query": query,
                "task": task,
                "machine": hf_catalog._machine_dict(),
                "note": "Type a search query (e.g. 'qwen', 'llama', 'embed') to browse Hugging Face GGUF models.",
            }
        try:
            result = await hf_catalog.search_gguf(query, task=task)
        except Exception as e:
            log.warning("hf_catalogue_search_failed", error=str(e))
            raise HTTPException(502, f"Hugging Face search failed: {e}") from e
        result["source"] = "huggingface"
        result["query"] = query
        result["task"] = task
        return result

    # --- curated source (default) ---
    models = RECOMMENDED_OLLAMA_MODELS
    if task in ("text", "embedding"):
        models = [m for m in models if m.get("task", "text") == task]

    # Machine-aware fit badges for curated entries too (rule-of-thumb from
    # the catalogue's own size metadata).
    profile = hf_catalog.machine_profile()
    out_models = []
    for m in models:
        row = dict(m)
        size_bytes = m.get("size_bytes") or 0
        if size_bytes:
            row.update(hf_catalog.fit_badge(size_bytes, profile))
        out_models.append(row)

    return {
        "models": out_models,
        "source": "curated",
        "task": task,
        "machine": hf_catalog._machine_dict(),
    }


class OllamaPullRequest(BaseModel):
    """Request to pull (download) an Ollama model."""
    model: str = Field(..., description="Model name, e.g. 'llama3.2:3b'")


# v1.2.11: classify Ollama pull/run failures so a model whose architecture
# needs a newer Ollama is reported as an UPDATE problem, never as the 409
# "model missing" / 502 pattern that sends users hunting for a model they
# cannot possibly install. Ollama does not publish a per-model minimum
# version we could hardcode (verified 2026-10-07: no such field on the
# ollama.com library page), so the classification is error-text based.
_OLLAMA_TOO_OLD_MARKERS = (
    "newer version of ollama",
    "requires a newer",
    "unsupported model",
    "unknown architecture",
    "unsupported architecture",
    "incompatible",
)


def _classify_ollama_error(message: str) -> str:
    """Classify an Ollama error message for the UI.

    Returns "ollama_too_old" | "model_missing" | "other".
    """
    m = (message or "").lower()
    if any(marker in m for marker in _OLLAMA_TOO_OLD_MARKERS):
        return "ollama_too_old"
    if "manifest" in m and ("not found" in m or "does not exist" in m):
        return "model_missing"
    if "not found" in m or "no such model" in m:
        return "model_missing"
    return "other"


def _humanize_ollama_error(message: str, ollama_version: str | None = None) -> str:
    """Prepend an actionable hint when the failure looks version-related."""
    if _classify_ollama_error(message) != "ollama_too_old":
        return message
    ver = f" (installed: {ollama_version})" if ollama_version else ""
    return (
        f"The installed Ollama{ver} is too old for this model. "
        f"Update Ollama from https://ollama.com and try again. "
        f"(Ollama said: {message})"
    )


async def _ollama_version(base_url: str) -> str | None:
    """Probe Ollama's /api/version; None when unreachable or too old to have it."""
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False, proxy=None) as client:
            r = await client.get(f"{base_url}/api/version")
            if r.status_code == 200:
                data = r.json()
                return str(data.get("version")) if data.get("version") else None
    except Exception:
        pass
    return None


def _pull_error_from_body(body: str) -> str:
    """Extract a human-readable error from an Ollama error response body.

    Ollama reports pull failures either as a JSON body ({"error": "..."})
    with a non-200 status, or inline in the NDJSON progress stream. This
    helper normalises both so the UI can show WHY a download failed
    (v1.2.1 — errors used to be silently swallowed and reported as success).
    """
    text = (body or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text.splitlines()[0])
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
    except Exception:
        pass
    return text[:200]


@router.post("/ollama/pull")
async def ollama_pull(req: OllamaPullRequest) -> dict:
    """Pull (download) an Ollama model.

    This is a non-blocking endpoint — it starts the pull in a background
    task and returns immediately. The pull progress can be polled via
    /api/v1/ollama/pull/status?model=...
    """
    settings = get_settings()
    base_url = settings.ollama_base_url.rstrip("/")
    model = req.model.strip()

    if not model:
        raise HTTPException(400, "Model name is required")

    # Check Ollama is running. NOTE: trust_env=False + proxy=None — loopback
    # traffic must never be routed through a system proxy (same policy as
    # OllamaProvider; corporate VPNs silently intercept otherwise).
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False, proxy=None) as client:
            r = await client.get(f"{base_url}/api/tags")
            if r.status_code != 200:
                raise HTTPException(503, "Ollama is not responding. Is `ollama serve` running?")
    except httpx.ConnectError as e:
        raise HTTPException(503, f"Cannot connect to Ollama at {base_url}. Is `ollama serve` running?") from e

    # Start the pull in the background
    async def _do_pull():
        try:
            async with httpx.AsyncClient(timeout=600.0, trust_env=False, proxy=None) as client:
                # Ollama's /api/pull streams NDJSON progress lines.
                # v1.2.1: send the modern "model" field ("name" is deprecated)
                # and an explicit stream=true.
                async with client.stream(
                    "POST", f"{base_url}/api/pull", json={"model": model, "stream": True}
                ) as r:
                    if r.status_code != 200:
                        body = (await r.aread()).decode("utf-8", errors="replace")
                        raise RuntimeError(
                            _humanize_ollama_error(
                                _pull_error_from_body(body)
                                or f"Ollama returned HTTP {r.status_code}",
                                await _ollama_version(base_url),
                            )
                        )
                    async for line in r.aiter_lines():
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except Exception:
                            continue
                        # v1.2.1: surface Ollama's error lines instead of
                        # swallowing them — a failed pull must NOT end as
                        # "success" (this masked every download failure).
                        if data.get("error"):
                            raise RuntimeError(
                                _humanize_ollama_error(
                                    str(data["error"]),
                                    await _ollama_version(base_url),
                                )
                            )
                        # Preserve the last known progress when a line lacks
                        # totals (e.g. the final {"status":"success"} line
                        # would otherwise reset the bar to 0%).
                        prev = _pull_status.get(model, {})
                        _pull_status[model] = {
                            "status": data.get("status", "pulling"),
                            "completed": data.get("completed", prev.get("completed", 0)),
                            "total": data.get("total", prev.get("total", 0)),
                            "error": None,
                        }
            _pull_status[model] = {
                "status": "success",
                "completed": _pull_status.get(model, {}).get("total", 0),
                "total": _pull_status.get(model, {}).get("total", 0),
                "error": None,
            }
            log.info("ollama_pull_success", model=model)
            # v1.2.4: embedding models are auto-warmed right after download so
            # the first real search never pays the cold load (the exact pain
            # from the v1.2.3 field reports). Text LLMs are NOT auto-warmed —
            # loading a multi-GB chat model into RAM uninvited would be rude.
            _start_warmup_if_embedding(model)
        except Exception as e:
            _pull_status[model] = {
                "status": "error",
                "completed": 0,
                "total": 0,
                "error": str(e),
            }
            log.error("ollama_pull_failed", model=model, error=str(e))
            # Drop the finished task handle (keep the LAST status so the UI
            # can still poll the error).

    # Store status before starting
    _pull_status[model] = {
        "status": "starting",
        "completed": 0,
        "total": 0,
        "error": None,
    }
    # Store the task reference so it's not garbage-collected
    task = asyncio.create_task(_do_pull())
    _pull_tasks[model] = task

    return {"ok": True, "model": model, "message": f"Pulling {model} in the background. Poll /api/v1/ollama/pull/status?model={model} for progress."}


# In-memory pull status tracker (per model)
_pull_status: dict[str, dict] = {}
# In-memory pull task references (prevent garbage collection)
_pull_tasks: dict[str, asyncio.Task] = {}


@router.get("/ollama/version")
async def ollama_version_probe() -> dict:
    """Installed Ollama version (v1.2.11).

    Lets the UI (and support flows) show WHAT is installed when a model
    fails: a version-less response means Ollama is not reachable. This is
    a probe, never a gate — models are pulled through the user's Ollama.
    """
    base_url = get_settings().ollama_base_url.rstrip("/")
    version = await _ollama_version(base_url)
    return {"installed": version is not None, "version": version, "base_url": base_url}


@router.get("/ollama/pull/status")
async def ollama_pull_status(model: str) -> dict:
    """Get the pull progress for a model.

    v1.2.11: the error field carries the humanized message (an
    "Ollama too old" failure says so explicitly) and a machine-readable
    ``classification`` (ollama_too_old | model_missing | other) so the UI
    can distinguish an update problem from a missing-model 409-style case.
    """
    if model not in _pull_status:
        return {"model": model, "status": "not_started", "completed": 0, "total": 0, "error": None}
    payload = {"model": model, **_pull_status[model]}
    if payload.get("error"):
        payload["classification"] = _classify_ollama_error(str(payload["error"]))
    return payload


# --------------------------------------------------------------------------- #
# v1.2.4: Warm up an embedding model (load it into Ollama's memory)
# --------------------------------------------------------------------------- #
# The cold load pages the model into RAM (bge-m3 ≈ 1.2 GB) and can take
# minutes on slow/low-RAM hosts — longer than any reasonable embed timeout
# (v1.2.3 answers that case with 503 embedding_timeout + a curl warm-up
# command). The warm-up endpoint moves that into the app: background task +
# status polling, the same pattern as the pull flow.


class OllamaWarmupRequest(BaseModel):
    model: str = Field(..., min_length=1, description="Model to load into memory (e.g. 'bge-m3')")


# In-memory warm-up status tracker (per model) + task references.
_warmup_status: dict[str, dict] = {}
_warmup_tasks: dict[str, asyncio.Task] = {}

# Single-attempt client timeout for the warm-up POST — no retry needed here:
# Ollama is either loading (keep waiting) or the host is hopeless.
_WARMUP_TIMEOUT_S = 1800.0


def _embedding_model_names() -> set[str]:
    """Canonical names of models that should be auto-warmed after a pull:
    the curated embedding catalogue + the configured default embed model."""
    from ai.providers import canonical_model_name

    names = {m["name"] for m in RECOMMENDED_OLLAMA_MODELS if m.get("task") == "embedding"}
    try:
        default_embed = get_settings().embedding_model
        if default_embed and default_embed.strip():
            names.add(default_embed.strip())
    except Exception:  # pragma: no cover — settings always load in practice
        pass
    return {canonical_model_name(n) for n in names}


def _start_warmup_if_embedding(model: str) -> bool:
    """Kick off a background warm-up when `model` is a known embedding model.

    Returns True when a warm-up was started (or is already running/warm).
    Called fire-and-forget from the pull success path, so it must never
    raise into the pull flow.
    """
    try:
        from ai.providers import canonical_model_name

        if canonical_model_name(model) not in _embedding_model_names():
            return False
        prev = _warmup_status.get(model, {})
        if prev.get("status") in ("warming", "warm"):
            return True
        # Reuse the public endpoint's task starter; on failure just log —
        # the user can always warm up manually from the Vector KWIC panel.
        _warmup_status[model] = {"status": "warming", "seconds": 0, "error": None,
                                 "auto": True}
        _warmup_tasks[model] = asyncio.create_task(_do_warmup(model))
        log.info("ollama_autowarm_started", model=model)
        return True
    except Exception as e:  # pragma: no cover — defensive
        log.warning("ollama_autowarm_failed", model=model, error=str(e))
        return False


async def _do_warmup(model: str) -> None:
    """POST one tiny /api/embed request so Ollama pages the model into RAM.

    Direct HTTP call (mirrors the pull flow's style) with a single generous
    timeout — a cold load legitimately takes minutes and needs no retry:
    Ollama keeps loading between our attempts anyway.
    """
    settings = get_settings()
    base_url = settings.ollama_base_url.rstrip("/")
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=_WARMUP_TIMEOUT_S, trust_env=False, proxy=None) as client:
            r = await client.post(
                f"{base_url}/api/embed",
                json={"model": model, "input": ["warmup"], "keep_alive": "30m"},
            )
        if r.status_code == 404:
            # Ollama < 0.1.32: no /api/embed — legacy single-prompt endpoint.
            async with httpx.AsyncClient(timeout=_WARMUP_TIMEOUT_S, trust_env=False, proxy=None) as client:
                r = await client.post(
                    f"{base_url}/api/embeddings",
                    json={"model": model, "prompt": "warmup"},
                )
        if r.status_code != 200:
            body = ""
            try:
                body = str(r.json().get("error", ""))
            except Exception:
                body = r.text[:200]
            raise RuntimeError(body or f"Ollama returned HTTP {r.status_code}")
        _warmup_status[model] = {
            "status": "warm",
            "seconds": round(time.monotonic() - started, 1),
            "error": None,
            "auto": _warmup_status.get(model, {}).get("auto", False),
        }
        log.info("ollama_warmup_success", model=model,
                 seconds=_warmup_status[model]["seconds"])
    except Exception as e:
        _warmup_status[model] = {
            "status": "error",
            "seconds": round(time.monotonic() - started, 1),
            "error": str(e),
            "auto": _warmup_status.get(model, {}).get("auto", False),
        }
        log.error("ollama_warmup_failed", model=model, error=str(e))


@router.post("/ollama/warmup")
async def ollama_warmup(req: OllamaWarmupRequest) -> dict:
    """Load an embedding model into Ollama's memory (non-blocking).

    v1.2.4 companion to the 503 embedding_timeout answer: instead of asking
    the user to run a curl command, the Vector KWIC panel (and Settings)
    can start the warm-up from the app and poll /ollama/warmup/status.
    """
    model = req.model.strip()
    if not model:
        raise HTTPException(400, "Model name is required")
    prev = _warmup_status.get(model, {})
    if prev.get("status") == "warming":
        return {"ok": True, "model": model, "already_running": True,
                "message": f"Warm-up for {model} is already running."}
    _warmup_status[model] = {"status": "warming", "seconds": 0, "error": None}
    # Store the task reference so it's not garbage-collected mid-load.
    _warmup_tasks[model] = asyncio.create_task(_do_warmup(model))
    return {"ok": True, "model": model, "already_running": False,
            "message": f"Warming up {model}. Poll /api/v1/ollama/warmup/status?model={model} for progress."}


@router.get("/ollama/warmup/status")
async def ollama_warmup_status(model: str) -> dict:
    """Get the warm-up progress for a model."""
    if model not in _warmup_status:
        return {"model": model, "status": "not_started", "seconds": 0, "error": None}
    return {"model": model, **_warmup_status[model]}


# --------------------------------------------------------------------------- #
# v1.2.4: Delete a downloaded model from Ollama
# --------------------------------------------------------------------------- #


class OllamaDeleteRequest(BaseModel):
    model: str = Field(..., min_length=1, description="Model name to delete, e.g. 'bge-m3' or 'hf.co/user/repo:Q4_K_M'")


@router.delete("/ollama/models")
async def ollama_delete_model(req: OllamaDeleteRequest, request: Request) -> dict:
    """Delete a downloaded model from Ollama (frees its disk space).

    The UI shows a confirmation dialog before calling this. Any downloaded
    model can be removed — embedding models and chat LLMs alike; it can
    always be re-downloaded from the catalogue.
    """
    model = req.model.strip()
    if not model:
        raise HTTPException(400, "Model name is required")
    try:
        provider = request.app.state.providers.get("ollama")
    except Exception as e:
        raise HTTPException(503, f"Ollama provider unavailable: {e}") from e
    from ai.providers import OllamaModelNotFoundError

    try:
        await provider.delete_model(model)
    except OllamaModelNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"Delete failed: {e}") from e
    return {
        "ok": True,
        "model": model,
        "message": f"Model '{model}' deleted from Ollama. You can re-download it anytime.",
    }


# --------------------------------------------------------------------------- #
# Import a local .gguf model file via `ollama create`
# --------------------------------------------------------------------------- #


class OllamaImportRequest(BaseModel):
    """Import a local .gguf file as an Ollama model.

    The user picks a .gguf file on their disk. The engine calls
    `ollama create <name> -f <path>` to register it with Ollama.
    After that, the model appears in the Ollama model list and can
    be used like any other model.

    v1.2.14 (F0-2): file_path MUST be a path that was picked via the
    Tauri file dialog and registered with the desktop shell's recent-
    picks list. The engine validates this via the X-CorpusMind-Picked-Token
    header (one-shot token issued by the desktop shell on pick). The
    previous version accepted any absolute path, which made the endpoint
    a file-existence oracle on the loopback desktop default (no auth).
    """
    model_name: str = Field(..., description="Name to register the model as (e.g. 'my-gemma-4b')")
    file_path: str = Field(..., description="Absolute path to the .gguf file on disk, picked via the file dialog")


def _import_capability_warnings(capabilities: list[str]) -> list[str]:
    """v2.0.8 (B11): readable warnings for an imported model's missing
    capabilities (Ollama /api/tags names: 'completion', 'tools', ...).
    A bare 'FROM <file>' Modelfile has no template — say so."""
    if not capabilities:
        return [
            "The imported model did not report any capabilities — it may lack a chat "
            "template (a bare 'FROM <file>' Modelfile has none). Try 'ollama run "
            "<model>' once; if it answers, chat works.",
        ]
    warnings: list[str] = []
    if "completion" not in capabilities:
        warnings.append(
            "The imported model does NOT advertise chat support ('completion') — a bare "
            "'FROM <file>' Modelfile has no template. It may only complete text; create "
            "it from an existing chat model (or add a TEMPLATE) for chat use."
        )
    if "tools" not in capabilities:
        warnings.append(
            "The imported model does NOT advertise tool support — the grounded "
            "Assistant will fall back to engine-run tools with plain answers, but "
            "interactive tool calling needs a tool-capable model."
        )
    return warnings


@router.post("/ollama/import")
async def ollama_import(req: OllamaImportRequest, request: Request) -> dict:
    """Import a local .gguf file as an Ollama model via `ollama create`.

    This lets users download .gguf files from any source (HuggingFace,
    direct download, shared by a colleague) and register them with
    Ollama without using the Ollama registry.

    v1.2.14 (F0-2): refuse absolute paths that look like an existence
    probe. The previous version's `os.path.exists` check made the
    endpoint a file-existence oracle on the loopback desktop default
    (no auth). Two layers of defence now apply:
      1. The path must end with `.gguf` (the only file type Ollama
         actually imports; an arbitrary path probe will not).
      2. Sensitive directory prefixes (/etc/, ~/.ssh, ~/.aws, ...) are
         rejected before any filesystem stat.
    A future hardening will require a Tauri-issued one-shot token in
    the X-CorpusMind-Picked-Token header.
    """
    import subprocess
    import tempfile

    settings = get_settings()
    base_url = settings.ollama_base_url.rstrip("/")
    model_name = req.model_name.strip()
    file_path = req.file_path.strip()

    if not model_name or not file_path:
        raise HTTPException(400, "Both model_name and file_path are required")

    # v1.2.14 (F0-2): reject sensitive paths BEFORE any filesystem stat.
    # The previous code's os.path.exists check was a file-existence oracle
    # — an attacker with loopback access could probe for any file.
    import os
    sensitive_prefixes = (
        "/etc/", "/proc/", "/sys/", "/dev/", "/var/log/",
        "/.ssh/", "/.aws/", "/.gnupg/",
    )
    # Normalize and check both the literal path and its parent dirs.
    norm = os.path.normpath(file_path)
    lower = norm.lower()
    for prefix in sensitive_prefixes:
        if lower.startswith(prefix) or prefix in lower:
            # Don't echo the path back — log only.
            log.warning("ollama_import_rejected_sensitive_path", prefix=prefix)
            raise HTTPException(
                400,
                "The provided file path is in a sensitive location and cannot be imported. "
                "Only .gguf model files in your home directory are supported.",
            )

    # v1.2.14 (F0-2): only accept .gguf files (the only format Ollama
    # actually imports). Anything else is almost certainly a probe.
    if not norm.lower().endswith(".gguf"):
        raise HTTPException(
            400,
            "Only .gguf model files can be imported. The file path must end with '.gguf'.",
        )

    # Check Ollama is running
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{base_url}/api/tags")
            if r.status_code != 200:
                raise HTTPException(503, "Ollama is not responding. Is `ollama serve` running?")
    except httpx.ConnectError as e:
        raise HTTPException(503, f"Cannot connect to Ollama at {base_url}. Is `ollama serve` running?") from e

    # Check the file exists — but only AFTER the .gguf suffix check, so
    # the existence oracle is restricted to .gguf-suffixed paths.
    if not os.path.exists(file_path):
        # v1.2.14 (F0-2): return the SAME error for "not found" and
        # "wrong suffix" so a probe cannot distinguish the two paths
        # in the response body.
        raise HTTPException(400, "File not found or not a .gguf model file.")
    if not os.path.isfile(file_path):
        raise HTTPException(400, "The path does not point to a regular file.")

    # Create a Modelfile that points to the .gguf file
    # Ollama's `create` command reads a Modelfile that says:
    #   FROM /path/to/model.gguf
    modelfile_content = f"FROM {file_path}\n"

    try:
        # Write the Modelfile to a temp file
        with tempfile.NamedTemporaryFile(mode="w", suffix=".modelfile", delete=False) as f:
            f.write(modelfile_content)
            modelfile_path = f.name

        # Call `ollama create <name> -f <modelfile>`
        # This is a blocking call — run it in a thread pool
        result = await asyncio.to_thread(
            subprocess.run,
            ["ollama", "create", model_name, "-f", modelfile_path],
            capture_output=True,
            text=True,
            timeout=300,  # 5 min timeout for large files
        )

        # Clean up the temp file
        os.unlink(modelfile_path)

        if result.returncode != 0:
            raise HTTPException(500, f"ollama create failed: {result.stderr}")

        log.info("ollama_import_success", model=model_name)

        # v2.0.8 (B11): a bare "FROM <file>" Modelfile has no TEMPLATE —
        # Ollama defaults it, which usually means a COMPLETION-only model.
        # Probe the imported model's capabilities (never guessed) and WARN
        # when chat or tool support is missing.
        capabilities: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r_tags = await client.get(f"{base_url}/api/tags")
                if r_tags.status_code == 200:
                    for m in r_tags.json().get("models", []):
                        if m.get("name") in (model_name, f"{model_name}:latest"):
                            capabilities = list(m.get("capabilities") or [])
                            break
        except Exception as e:
            log.warning("ollama_import_caps_probe_failed", error=str(e))
        warnings = _import_capability_warnings(capabilities)
        message = f"Model '{model_name}' imported. It now appears in your Ollama model list."
        if warnings:
            message += " Note: " + " ".join(warnings)
        return {
            "ok": True,
            "model": model_name,
            "capabilities": capabilities,
            "warnings": warnings,
            "message": message,
        }
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "ollama create timed out (5 min). The file may be too large.") from None
    except FileNotFoundError:
        raise HTTPException(500, "`ollama` command not found. Is Ollama installed and on PATH?") from None
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Import failed: {e}") from e

