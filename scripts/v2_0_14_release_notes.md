# CorpusMind v2.0.14 — Release notes

**v2.0.14 is the final release of the 2.0.14 line.** It ships everything
the six pre-releases built — the streaming assistant ("show the words as
they decode"), the CPU TIME budgets, the shrinking behaviours, the
keep_alive fix, metadata & analysis handling — plus four field-request
tweaks that complete the picture: **STTR in the CAF report**, a
**faster/higher-quality embedding model for Vector KWIC**,
**مدونة as the Arabic term for corpus**, and **Documents, Readability and
Compare groups in the sidebar**. Stored token output and the API contract
are unchanged from rc6; installers carry `2.0.14` and the tag is
`v2.0.14` (a stable release, no pre-release marker).

## 1. CAF report: STTR joins the Learner Research battery

The CAF report reported raw TTR alongside MATTR, MTLD, HD-D and Guiraud —
but skipped **STTR**, the size-robust lexical-diversity default the
statistics service and the methods export already use. `compute_caf` now
computes the standard STTR (mean TTR over consecutive 1000-token chunks,
trailing short chunk dropped, raw-TTR fallback below one chunk — Baker
1988 / Richards 1987) from the same lowered token stream, right between
TTR and MATTR:

- Flows through the API, `caf_delta` (CIA Compare) and the AI tool
  snapshot untouched — the index registry is field-iterating.
- Visible in the overall index table (label + value + description) and
  the per-group comparison table; the served `formulas` map and the
  Baker (1988) citation ship with every report, per §4 Principle 3.
- METHODOLOGY.md §CAF battery lists STTR; the learner tests pin the
  value and the served formula.

## 2. Vector KWIC: Qwen3-Embedding-0.6B — faster, and better

bge-m3 (568M params, 1.2 GB) is the slowest step of a Vector KWIC run on
low-RAM machines. **Qwen3-Embedding-0.6B** (Alibaba, Apache 2.0) ships
the same 1024-dim multilingual embeddings — 100+ languages, strong
Arabic — at **639 MB (Q8_0, ~half the download)** and outscores bge-m3
on MTEB multilingual retrieval:

- **Settings → Models** gains the catalogue card (verified against
  ollama.com/library/qwen3-embedding:0.6b), so it installs and
  auto-warms through the existing one-click pull flow.
- The **Vector KWIC model picker** offers it between bge-m3 and
  nomic-embed-text, with bilingual labels.
- The engine's model chain (`resolve_embed_model`, per-model vector
  cache, canonical `:latest`-stripping) accepts the tagged name as-is;
  switching models invalidates the vector cache naturally, as before.
- User Guide (EN + AR §13.4) now recommends `qwen3-embedding:0.6b` for
  multilingual corpora before the smaller English-only nomic.

## 3. Arabic: the term for corpus is مدونة — everywhere

Terminology decision for v2.0.14: the Arabic word for *corpus* is
**مدونة** (replacing ذخيرة لغوية and its recurring دخـ typo variants).
مدونة is feminine like ذخيرة, so every compound reads naturally:
المدونة المرجعية (reference corpus), المدونة النشطة, مدوناتك.

- **112 i18n strings** migrated — sidebar groups, corpus panels, the
  Method Report, Arabic-tools mode, reference corpora, vision/Lens,
  assistant, statuses — with the redundant **لغوية** qualifier dropped
  where it directly followed the noun (kept for the *discipline* name
  "corpus linguistics").
- **The academic glossary** (`arabic-glossary.ts`, the terminology
  source of truth) now returns مدونة for *corpus*, recording ذخيرة
  لغوية as the literature variant.
- The **14 prefabbed Arabic assistant queries** use مدونة.
- **Every Arabic surface says Arabic now**: the analysis empty state
  (was hardcoded English), the corpus dashboard tiles (Tokens / Types /
  TTR / Sentences / Documents / Language + hint), the Upload & Manage /
  Add Reference Corpus / Documents headings, and the Compare-groups
  toolbar — all wired to bilingual keys. **Documents = الوثائق,
  Readability = قابلية القراءة, Compare groups = مقارنة المجموعات.**
- USER_GUIDE_AR.md: 25 occurrences migrated.

## 4. Documents, Readability and Compare groups join the sidebar

The three corpus-level metrics were reachable only from the analysis
tool-card strip — with hardcoded English labels. They are now
first-class navigation targets:

- New nav targets routed to their analysis tabs; the **Analysis Tools**
  sidebar group gains the three entries (icons match their cards),
  and the **Command Palette** exposes the same jumps.
- The tool cards carry the sidebar i18n keys, so labels are bilingual
  and card ↔ sidebar highlighting stays in lockstep.
- Each panel gained a proper title; sidebar → card → panel all read
  الوثائق / قابلية القراءة / مقارنة المجموعات in Arabic and Documents /
  Readability / Compare groups in English.

## Verification

- Web (Node 20): `tsc --noEmit` clean; eslint 0 errors; **97/97 vitest**;
  production `vite build` OK.
- Engine: the learner CAF suites pass with the new STTR assertions
  (`caf.sttr` equals raw TTR below one chunk, exact mean-of-full-chunks
  verified on 2,500 tokens; API test pins `sttr` in the served
  formulas); the model-catalogue well-formedness checks pass with the
  Qwen3 card; Arabic glossary/i18n changes are covered by the UI
  regression suite. The full engine gate (Python 3.12) runs in the
  release workflow before any installer is built — a red gate blocks
  the release.
- Storage and the API contract are unchanged; corpora annotated by
  rc1–rc6 open as-is.

## Upgrade notes

- Same install flow as rc6 (Windows MSI/NSIS, macOS aarch64/x64, Linux
  AppImage). The Settings → Models card installs
  `qwen3-embedding:0.6b` with one click; existing bge-m3 vector caches
  stay valid and model-scoped.
- Arabic-locale users will see the new term مدونة immediately; no data
  migration is involved (stored corpora keep their names).
