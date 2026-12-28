"""
CorpusMind engine configuration.

All settings are environment-driven so the same code runs:
  - as a Tauri sidecar (localhost, single user)
  - as a self-hosted lab service (configurable host/port)
  - in CI / tests (overrides via env)
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Single source of truth for the Gemini fallback model (post-v2.0.1): used by
# `gemini_model` below, by CloudProvider's bare-key default in ai/providers.py,
# and asserted in tests. The web UI (SettingsView.tsx, UserGuideView.tsx)
# repeats the literal — TSX cannot import a Python constant.
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CORPUSMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Process / network ---
    host: str = "127.0.0.1"
    port: int = 8765
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    # Issue 8: shared bearer token for non-loopback deployments. When the
    # engine binds a non-loopback host AND this is set, every /api request
    # (except /api/v1/health) must present "Authorization: Bearer <token>".
    # Unset (default) keeps the local-first no-auth experience; the shared
    # bearer model means "shared trust boundary" — see infra/docker-compose.yml.
    auth_token: str = ""

    # v1.2.9 Student Mode (classroom server): a second, lower-privilege
    # bearer token. When set, requests that reach the engine through the
    # classroom proxy (they carry the X-CorpusMind-Classroom header, which
    # only the locally-bundled Caddy sidecar injects) must present either
    # this token (role=student, read/analysis routes only) or the teacher
    # token (full access). Direct loopback requests — the teacher's own
    # desktop app — remain trusted teacher access. See app/server_mode.py.
    # In the packaged app this is normally managed at runtime by the
    # server-mode config file, not by editing env vars.
    student_token: str = ""

    # --- Storage ---
    data_dir: Path = Field(default=Path.home() / ".corpusmind", description="Root for projects, indices, caches.")
    db_url: str = ""  # empty → defaults to sqlite under data_dir

    # --- Model providers (§11.4) ---
    # All off until first use; the desktop shell spawns Ollama on demand.
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_default_model: str = "llama3.2:3b"
    lmstudio_base_url: str = "http://127.0.0.1:1234/v1"
    lmstudio_default_model: str = "local-model"
    # v1.2.14-8 (r8, P0-3c): optional Bearer token for LM Studio servers
    # behind a tunnel that require one. Empty (default) sends no
    # Authorization header — the stock local-server experience.
    lmstudio_api_key: str = ""
    # v1.2.1: "gemini" routes through Google's OpenAI-compatible endpoint;
    # "custom" accepts ANY OpenAI-compatible cloud API (DeepSeek, Mistral,
    # Groq, OpenRouter, xAI, Together, …) via cloud_base_url.
    cloud_provider: Literal["anthropic", "openai", "gemini", "custom", "none"] = "none"
    cloud_api_key: str = ""
    cloud_default_model: str = ""
    cloud_base_url: str = ""  # override for proxies / Azure / Bedrock-compatible gateways
    # post-v2.0.1: opt-in reasoning_effort sent on every cloud chat request
    # (OpenAI-compatible `reasoning_effort` field). Gemini 3.x models cannot
    # turn thinking off, and unbounded thinking blew the grounded tool round
    # past the chat deadline (G-040, probe 2026-10-30); "low" keeps the round
    # inside the budget. Empty string (default) = field NOT sent, because
    # gateways that don't know the field may 400. Non-empty values are sent
    # verbatim ("minimal" | "low" | "medium" | "high", gateway-dependent).
    cloud_reasoning_effort: str = ""

    # --- Smart Troubleshooting (Gemini) ---
    # Optional. When set, the /api/v1/troubleshoot/interpret endpoint uses
    # Google's Gemini API to interpret backend errors and suggest fixes.
    # The key is stored in the engine environment (never exposed to the
    # browser). Get a free key at https://aistudio.google.com/apikey.
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL

    # --- Reproducibility ---
    enable_methods_export: bool = True

    # --- Persuasion Index optional resources (v1.2.9) ---
    # persuasion-index 0.3.0 resolves its optional resources (concreteness,
    # LIWC, NRC-VAD) through ITS OWN env vars (PI_CONCRETENESS_FILE,
    # PI_MWE_CONCRETENESS_FILE, PI_LIWC_FILE, PI_NRC_VAD_FILE), falling back
    # to files inside its package tree. Those files are license-restricted
    # ("obtain from the official source; not redistributed") so the engine
    # can never bundle them. Instead the engine bridges a single, stable,
    # update-surviving folder — CORPUSMIND_PI_RESOURCES_DIR, defaulting to
    # <data_dir>/pi-resources/ — onto PI's supported env vars at startup
    # (see discourse/pi_resources.py). Users of the packaged desktop app
    # drop the official downloads into that folder and restart; no shell or
    # env-var editing required.
    pi_resources_dir: str = ""
    # Per-resource explicit overrides (win over the resources dir).
    pi_concreteness_file: str = ""
    pi_mwe_concreteness_file: str = ""
    pi_liwc_file: str = ""
    pi_nrc_vad_file: str = ""

    # --- Layered sentiment (v1.2.8, review #8) ---
    # Directory holding user-configured emotion lexicons (our converted
    # TSVs: nrc-emolex-en.tsv / nrc-emolex-ar.tsv). NRC's Terms of Use
    # forbid redistribution, so the app cannot ship the data; the user
    # converts the official download once with
    # scripts/build_sentiment_lexicons.py and points this setting at the
    # output. When unset, the emotion layer runs on the bundled starter
    # lexicon and the API reports coverage honestly.
    sentiment_lexicon_dir: str = ""

    # --- Embeddings (v1.2.0 Vector KWIC) ---
    # Model used by OllamaProvider.embed() when the caller does not name one.
    # Chain: request model → this setting (env CORPUSMIND_EMBEDDING_MODEL)
    # → the hardcoded default below. bge-m3 is multilingual (100+ languages,
    # strong Arabic) and is the recommended model for Vector KWIC.
    embedding_model: str = "bge-m3"

    # --- Privacy / safety ---
    # If True, any request that would route to CloudProvider returns 403.
    # Belt-and-suspenders alongside the UI's cloud indicator (§7.5).
    cloud_disabled_hard: bool = False

    # --- v1.2.14-8 (r8, P0-2): assistant confidence-layer policy ---
    # The grounded assistant can run a post-answer confidence assessment
    # (+ MCQ generation when confidence is low) — two EXTRA LLM calls after
    # the answer already exists. "auto" (default) runs the layer only for
    # CLOUD providers and skips it for local models (ollama / lmstudio),
    # where those extra calls are the slowest and the answer must not wait
    # on them. "on" forces the layer everywhere; "off" disables it. When
    # the layer runs it is capped by CORPUSMIND_CONFIDENCE_TIMEOUT_S (15 s)
    # and can never delay or discard the persisted answer.
    confidence_layer: Literal["auto", "on", "off"] = "auto"

    # --- v2.0.13-rc1: configurable analysis guardrails -------------------------
    # The balanced-comparison and coverage thresholds are HEURISTICS, not
    # cited constants — they are configurable so a study can justify its own
    # cut-offs (and the AI layer reads the same values, so warnings always
    # match what the endpoints enforce).
    comparison_min_docs: int = 5          # CORPUSMIND_COMPARISON_MIN_DOCS
    comparison_min_tokens: int = 2000     # CORPUSMIND_COMPARISON_MIN_TOKENS
    metadata_min_coverage_pct: float = 60.0  # CORPUSMIND_METADATA_MIN_COVERAGE_PCT

    # --- CORS (for the web app running in a browser pointed at a non-localhost engine) ---
    # NOTE: the Tauri desktop webview sends a real `Origin` header and this
    # CORSMiddleware enforces it like for any other client — Tauri does NOT
    # bypass CORS for plain window.fetch() calls made from the frontend (only
    # Rust-side reqwest calls bypass it). The webview's origin differs per OS:
    #   - macOS / Linux (Tauri v2 default): tauri://localhost
    #   - Windows (Tauri v2 default, useHttpsScheme=false): http://tauri.localhost
    #   - Windows (if useHttpsScheme=true is ever enabled): https://tauri.localhost
    # Omitting the Windows origin silently breaks Engine/Ollama detection (and
    # every other API call) ONLY on Windows desktop builds.
    # v1.2.15: Annotated[..., NoDecode] — pydantic-settings would otherwise
    # JSON-decode the env string BEFORE any validator runs and raise
    # SettingsError for the friendlier comma-separated form. With NoDecode
    # the raw string reaches _parse_cors_origins, which accepts both forms.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "https://localhost",
            # v1.2.15: the project's own hosted web app. Runtime engine attachment
            # (web Settings → Engine Connection) points the hosted app at an
            # engine the user controls — most commonly the desktop sidecar on
            # 127.0.0.1:8765. Without this origin the browser rejects every
            # response before the app can read it. CORS is an allow-list, not
            # authentication: non-loopback deployments still require
            # CORPUSMIND_AUTH_TOKEN (enforced in app/main.py).
            "https://corpus-mind-web.vercel.app",
        ]
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, v: Any) -> Any:
        # pydantic-settings hands env vars over as raw strings (NoDecode).
        # Accept BOTH documented forms:
        #   CORPUSMIND_CORS_ORIGINS=["https://a.example"]          (JSON)
        #   CORPUSMIND_CORS_ORIGINS=https://a.example,https://b.example
        # A plain list (default_factory / init kwargs) passes through.
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                import json

                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return [str(o).strip() for o in parsed if str(o).strip()]
            return [origin.strip() for origin in text.split(",") if origin.strip()]
        return v

    @property
    def sqlite_url(self) -> str:
        if self.db_url:
            return self.db_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{self.data_dir / 'corpusmind.db'}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
