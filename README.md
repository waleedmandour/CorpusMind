# CorpusMind

[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.23216073-blue)](https://doi.org/10.5281/zenodo.23216073)
[![License: AGPL-3.0-only](https://img.shields.io/badge/License-AGPL--3.0--only-blue.svg)](https://www.gnu.org/licenses/agpl-3.0.html)
[![GitHub release](https://img.shields.io/badge/release-v2.0.13-rc1-blue)](https://github.com/waleedmandour/CorpusMind/releases)
[![CI](https://github.com/waleedmandour/CorpusMind/actions/workflows/ci.yml/badge.svg)](https://github.com/waleedmandour/CorpusMind/actions/workflows/ci.yml)

> A local-first, AI-native research environment for corpus linguistics and multimodal discourse analysis.

CorpusMind lets a linguist go from raw texts and images to publication-ready
quantitative and qualitative analysis — without writing a line of code, without
sending unpublished data to a third-party server unless they explicitly choose
to, and without losing the methodological transparency that peer review demands.

It ships as two integrated suites sharing one project system, one AI layer, and
one design language:

- **CorpusMind Text** — a next-generation corpus-analysis workbench
  (concordancing, frequency, collocation, keyness, n-grams, dispersion,
  vocabulary / POS / grammar / dependency / semantic / discourse / pragmatic /
  metaphor / sentiment analysis, with first-class Arabic support).
- **CorpusMind Vision** — an AI research assistant for multimodal discourse
  analysis, grounded in Visual Grammar (Kress & van Leeuwen), Systemic
  Functional Linguistics, Critical Discourse Analysis, Multimodal CDA, Social
  Semiotics, and Cognitive Linguistics.

Both suites are reachable from a **web app** (deployed at
[corpus-mind-web.vercel.app](https://corpus-mind-web.vercel.app/))
and from **native desktop apps** for Windows, Linux, and macOS (built with Tauri 2).
Local LLM inference via **Ollama** and/or **LM Studio** lets the AI Assistant
run entirely on the researcher's own machine.

---

## Status

**Current release: v2.0.13-rc1** — the text suite is fully functional.

**Language support (v2.0.13-rc1):**

| Language | Script | Coverage |
| --- | --- | --- |
| English (en) | Latin | Full pipeline (spaCy en_core_web_sm): POS, lemma, dependency, all tools |
| Arabic (ar) | Arabic | Full pipeline (CAMeL Tools): morphology, roots, dialect ID; no UD parse; vocab bands en-only |
| Urdu (ur) | Perso-Arabic | Tokenization + statistics (frequency/collocation/keyness/dispersion/n-grams), Vector KWIC, bundled stopwords + keyness baseline; POS/lemma/parse via optional Stanza; RTL layout |
| Hindi (hi) | Devanagari | Same as Urdu (LTR); danda sentence splitting; nukta normalization |
| Farsi/Persian (fa) | Perso-Arabic | Same as Urdu; ZWNJ-preserving normalization with documented keep/space/strip modes |

Tools a language does not support (sentiment, discourse cue lenses, vocab
bands, learner error rules outside en/ar) return an explicit
"not available for this language" status — never silent English or
Arabic fallbacks. The machine-readable registry is `GET /api/v1/languages`.

**Suite A (Text):** complete — cleaning (16 options), corpus hub, concordance,
**Vector KWIC** (semantic re-ranking, bge-m3), frequency, collocations, keyness,
dispersion, subcorpus filtering, deterministic grounded-AI layer, Ollama/LM
Studio auto-detection, multi-format + diagram export, bilingual (EN/AR) UI,
research workflow tools, the **Learner Research** suite (CAF battery, CIA
compare, error-pattern candidates, L1/CEFR facets, AI-vs-learner comparator),
and a **multi-taxonomy Discourse page** (Hyland 2005 metadiscourse, Halliday &
Hasan 1976 cohesion, Martin & White 2005 Appraisal, and the CLAWS/USAS
semantic tagset — each result cites its taxonomy).

**Suite B (Vision):** the dedicated vision desktop experience is the
companion repo **CorpusMind Lens** at
[waleedmandour/CorpusMind-Lens](https://github.com/waleedmandour/CorpusMind-Lens).
The engine in THIS repository still carries the full vision/multimodal API
surface the Lens shell is built on (36 REST routes across `api/vision.py`
and `api/visual_corpus.py`: image ingestion with OCR, Visual Grammar,
multimodal alignment, Vision-LM describe with a consent-gated ethical
guardrail, batch analysis) — only the Lens desktop shell lives elsewhere.

**Both apps:** a web app + a Tauri 2 desktop shell (CorpusMind here,
CorpusMind Lens in its own repo), 1238+ backend tests, ruff-clean,
self-hosted Docker image. The two apps connect via the versioned
Companion-Mode API when both are installed.

**Desktop installers** for every release — Windows (NSIS `.exe` + `.msi`),
Linux (`.deb` + `.AppImage`) and macOS (Apple Silicon + Intel `.dmg`) — are
built automatically for every release tag and attached to
[GitHub Releases](https://github.com/waleedmandour/CorpusMind/releases)
together with the User Guide PDF. Each installer bundles the
analysis engine as a local sidecar, so the desktop apps run fully offline.

<details>
<summary><strong>Phase history (Phase 0 → 6)</strong></summary>

The build-out narrative lives in [CHANGELOG.md](CHANGELOG.md); the README
no longer duplicates it (it went stale twice).

</details>

### Experimental API surface (v1.1.0)

The engine ships several endpoint clusters whose UI surfaces are not yet
implemented; they are exposed for API consumers and marked **experimental**
until then (Issue 15). UI presence and API surface now match for all
non-experimental features:

- Phase-5 multimodal discourse frameworks (CDA, persuasion, framing,
  narrative, visual metaphor, emotion, cultural, opt-in facial analysis)
- Phase-6 collaboration (saved searches, bookmarks, favorites, share, sync)
- Open-access corpus search/download
- Research workflow (frequency-list import/export, compare-concordance)
- Bilingual alignment (`/bilingual/align`, `/parallel-concordance`)
- Export queue (`/export/jobs*`)
- AI conversation history endpoints (used by future Assistant history UI)

---

## Non-Negotiable Design Principles

These translate the [research-basis gap analysis](docs/AI_AGENT_BUILD_PROMPT.md#3-research-basis) into concrete engineering mandates. Do not trade these away for convenience.

1. **Local-first, cloud-optional.** By default, corpus text, images, and AI queries never leave the user's machine. Cloud LLM providers are an explicit, per-project, opt-in fallback with a visible indicator whenever active.
2. **Grounded AI, never a bare chatbot.** Every AI Assistant answer that makes an empirical claim must carry a citation back to a concordance line ID, an image region, or a computed statistic the engine can reproduce on demand.
3. **Effect size and significance, always together.** A "key" word is never reported as important on frequency-of-occurrence-in-a-huge-corpus grounds alone — Log Ratio, %DIFF, Simple Maths, and Odds Ratio ride alongside log-likelihood, and significance is reported with exact per-word p-values plus Benjamini–Hochberg-corrected q-values (`q_bh < 0.05`), never per-word thresholds alone.
4. **Zero-code, not zero-transparency.** Every one-click automatic output (a POS tag, a keyness list, a "power relation" score) is inspectable: the user can always see which model / formula / version produced it, and can export that as citeable methodology text.
5. **Interpretive claims are hypotheses, framework-lensed, not facts.** Anything in the CDA / MCDA / ideology / power / persuasion family is labeled with the theoretical framework that produced it and phrased as *"under a [Framework] reading, X may indicate Y"* — never as a bare assertion.
HEAD
6. **Arabic is a first-class citizen, not a bolt-on.** RTL layout, dialect-aware tooling, and the CAMeL Tools backend (morphology, dialect ID, diacritization) are part of the core architecture from day one. Farasa and SinaTools have defined interface stubs in `nlp/arabic/pipeline.py` but are not wired yet — installing either raises `NotImplementedError`; use CAMeL Tools.
7. **Practical scale, honestly stated.** Scale envelopes beyond interactive consumer-hardware use are measured on standardized CI runners and reported in `docs/BENCHMARK_REPORT.md` (1M/10M-token ingest, KWIC, keyness; peak memory tracks vocabulary inventory, not token count). Currently tested with corpora up to ~100K tokens on consumer hardware. Analysis queries run as per-query SQL over the token table with bounded in-memory sets (v1.2.10: frequent-node collocations use a bounded self-join rather than a per-query token-stream load; concordance fetches are capped). On ~100K tokens expect roughly a second per collocation query and a few seconds per concordance query; when a whole classroom queries at once, CPU-bound requests serialize and waits stretch accordingly (Student Mode surfaces this in the UI). A SQLite FTS5 positional index for production-scale corpora (millions of tokens) is a roadmap item, not yet implemented.
8. **Reproducibility is a feature.** Every project pins the exact tokenizer, tagger, model, and formula versions used, and can emit a "Methods" paragraph for a paper's methodology section.
9. **Consent and restraint around biometric-adjacent features.** Facial/body "age group," "gender presentation," "emotion," "gaze," and dominance/submission inference ship as an opt-in module, disabled by default, and never perform identity recognition or re-identification of real individuals.

---

## Quickstart

### Prerequisites

- Python 3.12+
- Node.js 20+ (for the web frontend)
- [Rust + Cargo](https://rustup.rs/) (only if you want to build the Tauri desktop app)
- [Ollama](https://ollama.com/) **or** [LM Studio](https://lmstudio.ai/) for local LLM inference

### 1. Run the engine

```bash
cd engine
python3 -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
corpusmind-engine            # serves on http://127.0.0.1:8765
```

Health check:

```bash
curl http://127.0.0.1:8765/api/v1/health
# {"status":"ok","engine":"corpusmind-engine","version":"2.0.13-rc1"}
```

### 2. Run the web frontend

```bash
cd web
npm install
npm run dev                  # serves on http://localhost:5173
```

Open http://localhost:5173 — the app talks to the engine on :8765 by default.

**Live demo:** The web app is also deployed at
[corpus-mind-web.vercel.app](https://corpus-mind-web.vercel.app/).
Note: the demo needs a running engine instance to function. Point it at
your engine by setting `VITE_ENGINE_URL` during build or in the Vercel
environment variables. See [docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md) for
Vercel deployment instructions.

### 3. Run the desktop app (Tauri 2)

```bash
cd desktop/src-tauri
cargo tauri dev
```

On first launch the desktop app spawns `corpusmind-engine` as a sidecar
process. Ollama is not bundled: if you install it separately
(https://ollama.com), the app discovers it on PATH or standard install
locations.

### 4. Optional: classroom server (Student Mode)

The desktop app can open a read-only classroom server so students on
phones/tablets follow along in a normal browser (v1.2.9+):

- Open **Settings → Student Mode — Classroom Server** and pick a mode:
  **Secure** (HTTPS with the app's own local CA — students do a one-time
  certificate-trust step) or **Simple** (plain HTTP, trusted networks only).
- Flip the **ON/OFF switch** at the top of the card. The classroom is a
  per-session feature: it is always OFF when the app launches, and only
  runs while the switch is ON. The status badge inside the card shows
  whether the bundled Caddy proxy is actually running. Config (ports,
  classroom model, parallelism, seat cap) is editable in place.
- Students scan the QR / open the join link. The token scopes them to
  read-only analysis plus AI chat on this machine's corpora, seat-capped
  (≤ 20) and anonymously audited (aliases S-1, S-2 … — no names, no IPs).

**The Ollama network warning.** If the card warns that *Ollama is
reachable on your local network*, that is Ollama's own bind — not anything
the app changed — and every device on the LAN can query your models
directly. To fix it, keep Ollama on its default loopback bind: quit
Ollama, set `OLLAMA_HOST=127.0.0.1:11434` (or turn off *Expose Ollama to
the network* in Ollama's settings) and start it again. The warning is
dismissible (the dismissal persists; it re-arms only if the exposed
address changes) and re-checks periodically.

**Troubleshooting.** If the classroom server fails to start, the error
message now includes the proxy's own log tail; the full log lives at
`<data-dir>/server-mode/caddy-stdout.log` (by default
`%USERPROFILE%\.corpusmind\server-mode\caddy-stdout.log` on Windows,
`~/.corpusmind/server-mode/caddy-stdout.log` elsewhere).

### 5. Try the grounded-AI round-trip

```bash
curl -X POST http://127.0.0.1:8765/api/v1/ai/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"ping the engine to prove tool-calling works","provider":"ollama"}'
```

The response includes `grounded: true` and a `tool_calls` array. The UI renders
grounded answers with citations; ungrounded answers (no tool was invoked) get a
visible badge — this is the load-bearing implementation of Principle 2.

### 6. End-to-end Phase 1 workflow (create → upload → analyze → export)

```bash
# Create a project + corpus
PID=$(curl -s -X POST http://127.0.0.1:8765/api/v1/projects \
  -H "Content-Type: application/json" \
  -d '{"name":"My Research","language":"en"}' | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")

CID=$(curl -s -X POST http://127.0.0.1:8765/api/v1/projects/$PID/corpora \
  -H "Content-Type: application/json" \
  -d '{"name":"Corpus A","language":"en"}' | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")

# Upload text files (drag-drop in the UI; here via curl)
curl -X POST http://127.0.0.1:8765/api/v1/corpora/$CID/documents \
  -F "files=@some_text.txt" -F "files=@another.docx"

# Concordance search
curl -X POST http://127.0.0.1:8765/api/v1/corpora/$CID/concordance \
  -H "Content-Type: application/json" \
  -d '{"query":"research","level":"lemma","window":5,"limit":20}'

# Collocations
curl -X POST http://127.0.0.1:8765/api/v1/corpora/$CID/collocations \
  -H "Content-Type: application/json" \
  -d '{"node":"research","level":"lemma","window":5,"min_freq":2}'

# Frequency with STTR
curl -X POST http://127.0.0.1:8765/api/v1/corpora/$CID/frequency \
  -H "Content-Type: application/json" -d '{"unit":"word","limit":50}'

# Export — multi-format (xlsx, csv, tsv, txt, json)
curl -X POST "http://127.0.0.1:8765/api/v1/corpora/$CID/export/frequency?fmt=csv" \
  -H "Content-Type: application/json" -d '{"unit":"word","limit":200}' -o frequency.csv

# Collocation network diagram (SVG or PNG)
curl -X POST http://127.0.0.1:8765/api/v1/corpora/$CID/export/collocations.network.svg \
  -H "Content-Type: application/json" -d '{"node":"research","level":"lemma","window":5,"min_freq":2}' -o network.svg

# Auto-drafted Methods Section PDF
curl http://127.0.0.1:8765/api/v1/corpora/$CID/methods.pdf -o methods.pdf
```

Or just open http://localhost:5173 and use the ribbon UI — Text Suite tab has
Manage / Concordance / Analyze sub-tabs.

---

## Architecture

```
corpusmind/
├── engine/            # corpusmind-engine — Python (FastAPI) service
│   ├── ingestion/     # upload, cleaning, encoding/language detection
│   ├── nlp/           # tokenization, POS, lemmatization, dependency parsing
│   │   ├── general/   # spaCy / Stanza pipelines (ur/hi/fa via Stanza when installed)
│   │   ├── arabic/    # CAMeL Tools backend (Farasa/SinaTools stubs planned)
│   │   ├── languages.py  # per-language capability registry (GET /api/v1/languages)
│   │   ├── normalizers.py  # ar/fa/ur/hi normalization (SQL scalars mirror these)
│   │   └── script_detect.py  # heuristic language detection guard
│   ├── stats/         # frequency, collocation, keyness, dispersion, n-grams  ← 21 formulas
│   ├── discourse/     # metadiscourse, stance/appraisal, metaphor (MIP/MIPVU), sentiment
│   ├── vision/        # OCR, object/scene detection, composition/color analysis
│   ├── multimodal/    # image-text alignment, cross-modal meaning, visual grammar scoring
│   ├── ai/            # ModelProvider abstraction, RAG index, tool-calling layer, prompt templates
│   ├── storage/       # corpus index, project DB, annotation store, versioning
│   └── api/           # REST routes (227 operations), OpenAPI schema
├── web/               # corpusmind-web — single frontend (web + embedded in Tauri)
│   ├── src/
│   └── public/
├── desktop/           # corpusmind-desktop — Tauri 2 project
│   ├── src-tauri/
│   │   ├── tauri.conf.json   # sidecar + capability config
│   │   └── src/              # Rust: sidecar lifecycle, OS integration
│   └── binaries/             # platform-tagged sidecar executables
├── shared/            # shared TS types / OpenAPI-generated client
├── reference-data/    # bundled reference corpora, wordlists, framework prompt templates
├── docs/              # architecture, methodology, the build prompt itself
└── infra/             # Docker Compose for self-hosted engine, CI
```

The single most important architectural call: **a headless engine, multiple shells.**
A browser app is sandboxed code — it cannot itself run spaCy / Stanza / CAMeL
Tools pipelines or a local LLM. A Tauri desktop app can. So we build one backend
service (`corpusmind-engine`) that does all heavy lifting, one frontend
(`corpusmind-web`) that talks only to its HTTP API, and ship that
frontend three ways: as a web app, embedded in Tauri, and as a self-hosted
multi-user engine for labs.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the living diagram.

---

## Statistical Transparency

Every formula is implemented to the precise, named definition in
[docs/METHODOLOGY.md](docs/METHODOLOGY.md) — and is unit-tested against
published worked examples. A wrong constant in a keyness formula is a silent,
serious validity bug, so this is treated as a release-blocking test category.

| Measure | Use | Definition |
| --- | --- | --- |
| MI (Church & Hanks 1990) | Collocation | `log2(O / E)`, `E = R·C / N` |
| T-score | Collocation | `(O − E) / sqrt(O)` |
| Log-likelihood / G² (Dunning 1993) | Collocation, keyness | `2 · Σ Oᵢⱼ · ln(Oᵢⱼ / Eᵢⱼ)` |
| Dice | Collocation | `2·f(x,y) / (f(x) + f(y))` |
| LogDice (Rychlý 2008) | Collocation | `14 + log2( 2·f(x,y) / (f(x) + f(y)) )` |
| Chi-square | Collocation, keyness | Pearson χ² on the 2×2 table |
| Fisher's exact test (v1.0.1) | Collocation | two-tailed hypergeometric tail on the 2×2 table, computed in log-space |
| Delta P (Gries 2013; Ellis 2007) | Collocation (directional) | `P(y|x) − P(y|¬x)`, both directions |
| Log Ratio (Hardie 2014) | Keyness effect size | `log2( (f1/N1) / (f2/N2) )` |
| %DIFF (Gabrielatos & Marchi 2012) | Keyness effect size | `((norm_f1 − norm_f2) / norm_f2) × 100` |
| Simple Maths (Kilgarriff 2009) | Keyness score | `(norm_f1 + SMOOTH) / (norm_f2 + SMOOTH)` |
| Odds Ratio | Keyness effect size | `(f1 · (N2−f2)) / (f2 · (N1−f1))` |
| Juilland's D | Dispersion | `1 − (CV / sqrt(n−1))` across n parts |
| Gries' DP (2008) | Dispersion | `0.5 · Σ |observed_proportionᵢ − expected_proportionᵢ|` |
| Gries' DP-norm (Lijffijt & Gries 2012; Gries 2020) | Dispersion | `DP / (1 − min(sᵢ))`; equals `DP·n/(n−1)` for equal parts |
| STTR | Lexical variation | TTR over fixed-size chunks, averaged |
| HD-D (McCarthy & Jarvis 2010) | Lexical diversity | (Σ_types (1 − P(X=0))) / 42, P(X=0) hypergeometric |

All statistics are **computed by these pure functions**, never by an LLM. The AI Assistant calls these same deterministic `compute_*` functions and feeds the pre-computed numbers to the LLM for interpretation only — the LLM never computes a statistic. This keeps every result reproducible and defensible under peer review.

### Long-context grounding runs (Ollama)

The grounded-AI layer sends corpus-derived context with every question. As of
v2.0.2 the engine does not yet expose Ollama's `num_ctx` option, so prompts
longer than the server's default context (4k tokens on current Ollama builds)
are silently truncated before generation. Runs that need the full context —
benchmarks, long-corpus classrooms — must start the Ollama server with
`OLLAMA_CONTEXT_LENGTH=16384` (a server-level environment variable, set
*before* `ollama serve`). The measured effect of this truncation on grounding
fidelity is documented in
[docs/BENCHMARK_REPORT.md §4 (F7)](docs/BENCHMARK_REPORT.md), and benchmark
plans record the context length per run. Making `num_ctx` configurable from
the engine environment is on the roadmap for the next planned release (it
did not ship in v2.0.3).
When reproducing a grounding run locally, `python scripts/record_ollama_env.py --model
qwen2.5:3b` writes the same `ollama_env.json` provenance artifact (release
pin, model config digest, server-side context length) that CI attaches to
every committed grounding result.

### Export formats

Every analysis result (concordance, frequency, collocation, keyness) can be exported in **5 formats** via a unified `?fmt=` query parameter:

| Format | Use case | Extension |
| --- | --- | --- |
| **Excel** | Styled spreadsheet, opens in Excel/Google Sheets | `.xlsx` |
| **CSV** | Universal comma-separated, any tool | `.csv` |
| **TSV** | Tab-separated, paste into Excel/Sheets | `.tsv` |
| **Plain text** | Fixed-width table for emails / quick view | `.txt` |
| **JSON** | Structured, for programmatic use / re-import | `.json` |

Collocation results also export as **diagrams**:
- **SVG** (`.svg`) — vector, scales to any size, for papers/posters/slides
- **PNG** (`.png`) — raster 1600×1200, for Word docs / social media (requires `pip install -e ".[export]"` + libcairo)

Plus the **Methods PDF** — an auto-drafted methodology paragraph naming the exact tools, model versions, and formulas used, for pasting into a manuscript's Methods section.

---

## Licensing

CorpusMind is released under the **GNU Affero General Public License v3.0**
(`AGPL-3.0-only`). See [LICENSE](LICENSE).

The AGPL was chosen deliberately:

- It is a strong copyleft license: anyone who modifies CorpusMind and exposes
  it over a network (e.g., a hosted research service) must release their
  modifications under the same AGPL terms. This protects the research-software
  mission from silent proprietary forks.
- It is compatible with the permissive licenses of our core NLP dependencies
  (spaCy = MIT, Stanza = Apache-2.0, CAMeL Tools = MIT, SinaTools = Apache-2.0).
- It aligns with open-science norms: peer review of methodology requires that
  the exact code producing a result be inspectable — including by users of a
  hosted instance.

A permissive relicense (MIT / Apache-2.0) is available to the project owner on
request, but only after a review of the then-current dependency graph. See
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for the full list of
bundled dependencies and their licenses.

---

## Documentation

- [docs/AI_AGENT_BUILD_PROMPT.md](docs/AI_AGENT_BUILD_PROMPT.md) — the full product specification (source of truth)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — living architecture diagram
- [docs/METHODOLOGY.md](docs/METHODOLOGY.md) — exact statistical formulas, for researcher-facing transparency
- [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) — licenses of bundled models, wordlists, and reference corpora
- [CONTRIBUTING.md](CONTRIBUTING.md) — how to contribute
- [CHANGELOG.md](CHANGELOG.md) — what changed, when

---

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, then
open an issue or pull request. Please be aware that all contributions will be
released under the AGPL-3.0-only license; contributors retain their copyright
but grant a license under the project's terms (see the
[Developer Certificate of Origin](https://developercertificate.org/) section in
CONTRIBUTING.md).

---

## Authors

- **Dr. Waleed Mandour** - Sultan Qaboos University, ORCID: [0000-0002-9262-5993](https://orcid.org/0000-0002-9262-5993) - Lead Architect and Assistant Lecturer of English Language
- **Prof. Wesam Ibrahim** - Princess Nourah Bint Abdulrahman University, ORCID: [0000-0003-0710-6038](https://orcid.org/0000-0003-0710-6038) - Co-author, corpus linguistics and discourse analysis methodology

## Citation

If you use CorpusMind in your research, please cite it as:

> Mandour, W., & Ibrahim, W. (2026). *CorpusMind: A local-first, AI-native
> research environment for corpus linguistics and multimodal discourse
> analysis* (Version 2.0.13-rc1) [Computer software]. Zenodo.
> https://doi.org/10.5281/zenodo.23216073
>
> Dr. Waleed Mandour, Sultan Qaboos University, ORCID: 0000-0002-9262-5993
> Prof. Wesam Ibrahim, Princess Nourah Bint Abdulrahman University, ORCID: 0000-0003-0710-6038

**BibTeX:**

```bibtex
@software{mandour_2026_corpusmind,
  author       = {Mandour, Waleed and Ibrahim, Wesam},
  title        = {{CorpusMind: Local-first, AI-native research environment
                   for corpus linguistics and multimodal discourse analysis}},
  month        = dec,
  year         = 2026,
  version      = {2.0.13-rc1},
  publisher    = {Zenodo},
  doi          = {10.5281/zenodo.23216073},
  url          = {https://doi.org/10.5281/zenodo.23216073}
}
```

**Versioned DOIs:** The DOI above (10.5281/zenodo.23216073) is the
*concept DOI* of the Zenodo–GitHub integration (re-linked 2026-10) — it is
stable across releases and always resolves to the latest version deposited on
Zenodo. It is a concept record, not itself a version record: the family's
first deposit is v1.2.11-rc1 (2026-10-07; Zenodo API, conceptrecid
23216073). Version DOIs pin a single deposit:
v2.0.2 → [10.5281/zenodo.23852351](https://doi.org/10.5281/zenodo.23852351);
v2.0.1 → [10.5281/zenodo.23785435](https://doi.org/10.5281/zenodo.23785435);
v2.0.0 → [10.5281/zenodo.23763019](https://doi.org/10.5281/zenodo.23763019);
v1.2.10 → [10.5281/zenodo.23052753](https://doi.org/10.5281/zenodo.23052753);
v0.1.0 → [10.5281/zenodo.21226650](https://doi.org/10.5281/zenodo.21226650).
(v1.2.11–v1.2.14 were tagged on GitHub and ARE deposited under the current
family's concept DOI; the pre-2026-10 family's concept DOI,
10.5281/zenodo.21226649, remains valid but resolves to
v1.2.10, its latest deposit.)
Cite the concept DOI in general; cite a version DOI when you need to
reproduce results from one specific deposited release.

**Downloads:** Binary installers are hosted on
[GitHub Releases](https://github.com/waleedmandour/CorpusMind/releases)
for fast, direct downloads. The Zenodo record provides the permanent
DOI for citation and archival. Both are kept in sync.

## Acknowledgements

CorpusMind stands on the shoulders of a substantial open-source ecosystem,
including (but not limited to) spaCy, Stanza, CAMeL Tools, SinaTools,
Farasa, FastAPI, Tauri, React, Ollama, and LM Studio.
The methodology draws on the corpus-linguistics and multimodal-discourse
literature cited inline throughout the spec — Kress & van Leeuwen, Halliday,
Fairclough, van Dijk, Wodak, Machin & Mayr, Barthes, Peirce, Lakoff & Johnson,
Martin & White, Toulmin, Aristotle, Hyland, Biber, Gabrielatos & Marchi, Hardie,
Kilgarriff, Church & Hanks, Dunning, Rychlý, Gries, and Juilland.

The development of CorpusMind was assisted by an AI agent (Super Z, built on
the GLM model by Z.ai) which served as a full-stack engineering collaborator
across all six phases of the build: scaffolding the monorepo, implementing the
FastAPI engine, the React web app, the Tauri 2 desktop shell, the grounded-AI tool
surface, the Arabic NLP pipeline (CAMeL Tools integration), the vision suite
(image analysis, Visual Grammar, multimodal alignment), the multimodal discourse
analyses (CDA, persuasion, framing, narrative, metaphor, emotion, cultural),
and the collaboration/accessibility/encryption features. All AI-generated code
was reviewed, tested, and committed by the human authors.

## Funding Disclaimer

This project is **not funded by any institution, grant, or commercial entity**.
CorpusMind was developed independently by the authors out of a sense of
responsibility to the linguist community and to researchers in corpus
linguistics, discourse analysis, and multimodal studies who need an
open-access, local-first, AI-native research environment but cannot afford
commercial subscriptions or cannot send unpublished data to third-party
cloud services. The software is released free of charge under the GNU
Affero General Public License v3.0 (AGPL-3.0-only), and will remain free
and open-source in perpetuity. The authors bear all development and
maintenance costs personally. If you find CorpusMind useful in your
research, please cite it using the DOI above (10.5281/zenodo.23216073)
and consider contributing bug reports, feature requests, or pull requests
on GitHub.

---

*Built with ❤ to the Academic Community.*

---
