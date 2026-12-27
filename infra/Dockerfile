# corpusmind-engine — self-hosted lab deployment image.
#
# Multi-stage build:
#   1. builder: installs Python deps + the engine in editable mode
#   2. runtime: slim copy with only what's needed to run
#
# Tag with: docker build -t corpusmind/engine:0.1.0 -f infra/Dockerfile .

FROM python:3.12-slim AS builder

WORKDIR /build

# Install build deps for any C extensions (we keep engine deps pure-Python in
# the base install; Arabic/vision extras install their own as needed).
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY engine/pyproject.toml engine/README.md /build/
COPY engine/app /build/app
COPY engine/ai /build/ai
COPY engine/api /build/api
COPY engine/ingestion /build/ingestion
COPY engine/nlp /build/nlp
COPY engine/stats /build/stats
COPY engine/discourse /build/discourse
COPY engine/sentiment /build/sentiment
COPY engine/vision /build/vision
COPY engine/multimodal /build/multimodal
COPY engine/storage /build/storage
COPY engine/reference_corpus /build/reference_corpus
COPY engine/export_queue /build/export_queue
# v1.2.0: learner (CAF/CIA/error-patterns, imported by api/learner.py) and
# semantic (Vector KWIC, imported by api/analysis.py) — both were missing
# here, so the v1.2.0 image shipped a wheel without them and the engine
# died at boot with ModuleNotFoundError: No module named 'learner'.
COPY engine/learner /build/learner
COPY engine/semantic /build/semantic

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . && \
# v1.2.10: bake the spaCy pipeline model so a freshly pulled image can
# parse/tokenize with zero out-of-band downloads (the runtime stage has no
# spacy CLI step, and /health/resources reports it). ~12 MB wheel.
# v2.0.13-1: install the PINNED model wheel instead of `spacy download`.
# `spacy download` first fetches a compatibility table over the network,
# and one transient 503 on that lookup killed the CI image build
# (run 51998827472, 2026-12-26). The pinned wheel needs no compat-table
# lookup, is exactly the version spaCy 3.8.x maps to (en_core_web_sm 3.8.0),
# and is reproducible across builds. Retries follow the same flake policy as
# the camel_data gates: an idempotent pip install, 3 attempts with backoff.
# The brace group keeps the whole block inside the && chain, so a base
# install failure stops the RUN before the retry loop can misattribute it.
    { model_ok=0; \
      for attempt in 1 2 3; do \
          pip install --no-cache-dir \
            "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" \
            && model_ok=1 && break \
            || { echo "model wheel attempt $attempt failed; backing off"; sleep $((attempt * 15)); }; \
      done; \
      [ "$model_ok" = "1" ] || { echo "en_core_web_sm wheel install failed after 3 attempts"; exit 1; }; \
      python -c "import en_core_web_sm; print('baked model OK:', en_core_web_sm.__version__)"; }


FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="corpusmind-engine"
LABEL org.opencontainers.image.description="Local-first, AI-native research environment for corpus linguistics and multimodal discourse analysis."
LABEL org.opencontainers.image.licenses="AGPL-3.0-only"
LABEL org.opencontainers.image.source="https://github.com/waleedmandour/CorpusMind"

WORKDIR /app

# Copy the venv from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# v1.2.10: bake the bundled reference-data pack (USAS tagsets, wordlists,
# reference corpora, framework YAMLs — ~1.5 MB) into the image. Before this,
# EVERY Docker deployment ran with the USAS lens 503ing and the Academic
# Word List silently degraded, because no site-packages-relative walk can
# find repo-root data and nothing mounted it. The resolver picks this up
# via CORPUSMIND_REFERENCE_DATA_DIR (see app/resource_paths.py). Labs can
# still mount a custom pack over /app/reference-data.
COPY reference-data /app/reference-data
ENV CORPUSMIND_REFERENCE_DATA_DIR=/app/reference-data

# Storage for projects — mount as a volume in production.
RUN mkdir -p /data
ENV CORPUSMIND_DATA_DIR=/data
ENV CORPUSMIND_HOST=0.0.0.0
ENV CORPUSMIND_PORT=8765

VOLUME ["/data"]

EXPOSE 8765

# Issue 4 fix: the runtime image is python:3.12-slim, which ships no curl/wget —
# the previous curl-based healthcheck could never pass. Use a stdlib probe instead.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8765/api/v1/health'); sys.exit(0)"]

CMD ["corpusmind-engine"]
