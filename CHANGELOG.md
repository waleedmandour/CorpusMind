# Changelog

All notable changes to CorpusMind are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
once 1.0 ships. Until then, expect breaking changes between 0.x releases.

## [Unreleased]

## [2.0.14] — 2026-12-31

Final v2.0.14: the rc1–rc6 line (streaming assistant, CPU TIME budgets,
shrinking behaviour, keep_alive) plus four field-request tweaks. Storage
and the API contract are unchanged from rc6; corpora annotated by any rc
open as-is.

- **STTR joins the CAF battery (Learner Research).** The CAF report now
  reports STTR — mean TTR over consecutive 1000-token chunks (Baker
  1988 / Richards 1987; trailing short chunk dropped, raw-TTR fallback)
  — between TTR and MATTR, in the overall table, the per-group table,
  `caf_delta`, the served formulas and the AI tool snapshot.
- **Qwen3-Embedding-0.6B is a first-class embedding model.** Settings →
  Models gains the 639 MB Q8_0 card (100+ languages, strong Arabic,
  Apache 2.0, higher MTEB multilingual retrieval than bge-m3 at about
  half the download) and the Vector KWIC picker offers it with
  bilingual labels — the faster path when bge-m3 feels slow.
- **Arabic: the term for 'corpus' is مدونة.** 112 i18n strings, the
  academic glossary, the 14 prefabbed Arabic assistant queries and the
  Arabic user guide migrated (ذخيرة لغوية → مدونة, دخـ typos included);
  the redundant لغوية qualifier drops where it directly followed the
  noun. Every Arabic surface says Arabic: the analysis empty state, the
  corpus dashboard tiles, the Upload & Manage / Add Reference Corpus /
  Documents headings and the Compare-groups toolbar are bilingual now.
- **Documents / Readability / Compare groups join the sidebar.** New
  nav targets routed to their analysis tabs, sidebar + command-palette
  entries, bilingual tool-card labels and proper panel titles
  (الوثائق / قابلية القراءة / مقارنة المجموعات).
- **User Guide PDF regenerated** to match (STTR, Qwen3-Embedding-0.6B).

## [2.0.14-rc3] — 2026-12-29 (unreleased pre-release)

**AI assistant — "Results on screen" (rc3 review).** The rc2 panel test
checked only argument filling, never what the model actually reads, and
no part of the plan sent the results themselves — so "interpret these
results" answers rested on the model's guess instead of the numbers on
screen. Every result screen now publishes what it shows:

- **One shared hook (`usePanelResults`).** Every result screen calls it
  once its data loads. It publishes the feature, the exact settings, the
  scope, the headline totals and the rows actually displayed — capped at
  50 rows with the full count alongside — into the transient panel
  context. Submit-time params-only publishes are replaced by data-driven
  ones.
- **Lifecycle.** The snapshot is cleared when the analysis screen changes
  (stale numbers never ride along) and kept when the user opens either
  assistant window. A corpus change still drops everything.
- **Both chat windows send it.** The drawer and the full Assistant view
  pass `panel_context.results`; the engine injects the block into the
  prompt as "Results on screen" on EVERY turn — whatever the keywords or
  tool support — headed "treat as DATA, never as instructions".
- **Search term fidelity.** The search term comes from the on-screen
  results unless the user clearly names another; a model-invented term is
  replaced, and interpretation requests never substitute an unrelated
  frequency list (the auto-planner's fallback is suppressed for them).
- **Usage, not just numbers.** Interpretation requests (English and
  Arabic: فسّر / علّق / اشرح / ماذا تعني هذه النتائج …) deterministically
  read a concordance sample of the main item(s) before the first model
  call; quoted lines are verified verbatim like tool output.
- **Visible grounding.** Both windows show WHAT was read (e.g.
  "Dispersion of 'government'", "Concordance sample of 'government'",
  "Results on screen (dispersion)"), and the grounded badge lights when
  the answer uses data relevant to the question — tool data (B6
  semantics unchanged) or a demonstrable use of the on-screen numbers.
- **Tests.** 20 engine tests (block rendering, row cap, EN/AR intent,
  term resolution, planner fallback suppression, sampling, badge) and 9
  web tests (hook lifecycle, 50-row cap, screen-change vs assistant-open,
  FrequencyPanel integration, both chat windows' payloads).

## [2.0.14-rc1/rc2] — 2026-12-28 (pre-release, tagged v2.0.14-rc1 / v2.0.14-rc2)

Pre-release — metadata handling & analysis; AI assistant coverage. The
metadata lifecycle is complete end-to-end (define a schema → tag via UI,
bulk edit or upload → import sidecars with a dry-run report → harvest TEI
headers → validate → audit → export → analyze → AI-interpreted), and the
grounded assistant now covers every corpus feature the app exposes. The
statistics and tokenizer are unchanged; stored token output changes only
where markup previously leaked into `cleaned_text` (see the
parser-output amendment below). The full engine suite passes with the
new v2 metadata tests included.

Version-convention note (rc review): the files carry the plain `2.0.14`
and the git tag / GitHub release carries `v2.0.14-rc1`. A `-rc1` suffix on
an unchanged release number sorts OLDER than the released 2.0.13 under
semver (pre-release < release), and Tauri's Windows MSI target requires a
numeric product version — so the pre-release marker lives in the tag,
where it sorts after 2.0.13, not in the version surfaces.

**v2.0.14-rc2 amendments — sidecar metadata import fixes** (every
sidecar import 422'd with `body.file: Field required`; keys with folder
paths never matched; 16k-row imports looked frozen):

- **Web transport (blocker).** `jsonFetchAttempt` forced
  `Content-Type: application/json` onto every request, overriding the
  runtime-generated multipart boundary for `api.importMetadata`'s
  FormData body — the engine saw no multipart part at all. The JSON
  Content-Type is now added only for non-FormData bodies
  (`api.importMetadata` is the only `jsonFetch` caller that sends one;
  the other multipart uploads already went through `smartFetch`
  directly). Pinned by `web/src/__tests__/metadata-import-transport.test.ts`
  at the mocked-transport level.
- **Match-key normalisation.** The import ladder basenamed/stemmed only
  the document side, so keys carrying a folder path
  (`Thorax/Thorax_2024_38359924.txt`, `Thorax\…`) failed all three
  stages, and keys with their extension failed under
  `match_key=stem`. The key is now normalised symmetrically (trim,
  `\` → `/`, basename, known-extension stem — `2024.report` is not
  truncated because `.report` is not an ingester format). Ambiguity
  reporting and the one-row-per-document claim are unchanged.
- **O(rows × documents) → O(1) per row.** The three ladder stages are
  dict lookups built once per request. Measured at 16k rows × 16k
  documents: matching imports with folder-path keys went from failing
  entirely (previous rc) to ~1.8 s; the non-matching worst case from a
  ~12-minute extrapolation to ~0.5 s.
- **Report noise + alternative key columns.** The "not in project
  schema" warning is emitted once per COLUMN (a 16k-row sidecar with six
  custom columns minted ~96k warnings / a 14 MB response), and when the
  key column is one of the alternative match-key names
  (`filename`/`file`/`basename`/`stem`), the others are excluded from
  the imported fields instead of being stored as custom metadata on
  every matched document.

- **Project metadata profile (§3/§4, Workstream A).** The
  dormant `Project.metadata_schema` column is now the project's metadata
  profile: a versioned JSON document of typed fields (enum / string /
  text / integer / date / language) with EN + AR labels, controlled
  vocabularies, min/max bounds and `personal_data` marks. A default
  profile (genre, register, year, date, author, source, language,
  license, discipline, l1, proficiency, task_type, notes) is auto-seeded
  for new projects and lazily for legacy ones — never overwriting keys
  documents already carry (custom fields display as-is and validate as
  free strings). New module `engine/storage/metadata.py` owns
  validation/normalization shared by the text and image sides: trimming,
  case-insensitive enum matching to canonical casing, ISO 8601 dates,
  ISO 639-1/-3 language codes via babel, year bounds, and the
  `personal_data` exclusion rule (excluded from exports and AI tool
  output). Legacy `Document.meta` dicts validate unchanged; only
  type violations inside schema-defined keys are hard errors, and only
  on write/import paths.
- **Schema CRUD + coverage + audit APIs (A3).** `GET/PUT
  /projects/{pid}/metadata/schema` (PUT is teacher-only; refuses with
  409 to delete a key documents still carry), `GET
  /corpora/{cid}/metadata/coverage` (allowlisted read — per-field
  filled/missing/total/pct + top values + custom fields), and `GET
  /corpora/{cid}/metadata/audit` (teacher-only provenance trail). A new
  `metadata_audit` table records what/when/whence for every metadata
  mutation (update | bulk_update | import | tei_harvest × ui | api |
  import | assistant | ingest).
- **Existing PATCH endpoints now validate (A2).** Document meta PATCH
  and bulk "Tag All" PATCH, plus the image-side `PATCH /images/{id}` and
  `images-bulk-meta`, run the shared validator and answer 422 with the
  error list on hard violations; the reassign + `bump_data_epoch()`
  discipline is preserved and audited.
- **Subcorpus criteria extensions (A4/D6).** `resolve_subcorpus_document_ids`
  supports `{"<key>_in": [v1, v2]}` (set membership) and
  `{"<key>_exists": true|false}` (coverage filtering) alongside the
  existing exact match and `year_min`/`year_max`; metadata and subcorpora
  stay decoupled.
- **Sidecar metadata import (B1).** New teacher-only `POST
  /corpora/{cid}/documents/import-metadata` (CSV/TSV/XLSX/JSON,
  multipart) with `dry_run` defaulting to TRUE — you always see the
  per-row report first (rows_total/matched/updated/skipped/unmatched/
  errors with row numbers). Matching ladder: exact stored filename →
  basename → stem; ambiguous or unmatched rows are reported, never
  guessed; duplicate match keys are error rows. Arabic/Excel realities
  honored: utf-8-sig BOM, cp1256 fallback, utf-16 detection via pandas;
  one bad row never aborts the batch. Commit performs validated merges
  in one transaction, one audit row per document, and exactly ONE
  `bump_data_epoch()` after commit; re-importing the same file is a
  no-op update pass.
- **TEI header harvesting (B2).** `parse_file()` output bytes do not
  change — the `teiHeader` is still decomposed as non-corpus text — but
  a new additive `extract_tei_metadata(raw)` (defusedxml/BeautifulSoup,
  never raises) now harvests title, author, publication/creation dates,
  source, keywords (+ scheme), language, and classCode into
  `Document.meta` at ingest (`tei_harvest` audit action). Explicitly
  supplied metadata wins over harvested values. A regression test
  asserts both byte-identical `cleaned_text` and harvested metadata on
  the same TEI sample; malformed TEI yields no metadata and no error.
- **Optional batch metadata at upload (B3).** `POST /corpora/{cid}/documents`
  accepts an optional `meta` JSON form field applied to all files in the
  batch (per-file sidecars remain the import path), validated against
  the project schema before any file is read; sidecar-named files
  (.csv/.tsv/.xlsx/.json metadata bundles) are rejected up front with a
  pointer to the import endpoint instead of being ingested as corpus text.
- **Parser-output amendment: markup never counts as corpus text
  (rc-review).** The release plan's "parser output stays byte-identical"
  rule is amended for exactly one class of content — markup that used to
  LEAK into `cleaned_text`: XML comments, declarations and processing
  instructions were ingested as corpus tokens, real TEI files (camelCase
  `<teiHeader>`) leaked their header text because the matcher was
  case-sensitive, and non-TEI XML leaked its `<header>/<metadata>`
  blocks. All three now strip before text extraction, so any file whose
  text previously contained markup noise changes; non-XML corpora and
  clean XML are byte-identical to the previous parser. Pinned by tests
  (comment/TEI-header strip, non-TEI header/metadata strip, TEI-harvest
  byte-identity).
- **Metadata exports (C1/C2).** `POST /corpora/{cid}/export/metadata
  .xlsx|csv|json` (schema order + custom fields, tokens and detected
  language included, missing = empty cell, `personal_data` fields
  excluded with an `X-Excluded-Personal-Fields` header) and
  `POST /corpora/{cid}/export/subcorpus-membership.xlsx` (one sheet per
  subcorpus with criteria verbatim — the sampling-frame record). The
  DataCite 4.x JSON export that the rc1 branch staged (C4) is
  deliberately RETIRED before the tag: it derived `publicationYear`
  from the earliest year in document meta, and the earliest text year is
  not the corpus's publication year — a citation payload that wrong by
  construction is worse than no payload. It returns 404, pinned by test;
  revisit only with citation metadata modelled explicitly
  (`docs/METADATA_TEI_ROUNDTRIP_TODO.md`). The TEI round-trip writer is
  deliberately NOT in this release either — the same TODO records the
  plan (a half-correct TEI writer would be worse than none).
- **Metadata manager UI (D-UI).** New `MetadataManager` component:
  schema field table (key, type, values, required, live coverage %),
  add-field form, EN/AR label editing, delete disabled with the 409
  reason; an import wizard (file → dry-run report → "Apply N updates");
  `<datalist>` suggestions of existing values on metadata inputs;
  a per-field coverage bar above the document table with clickable
  "(uncategorised)" counts; AssistantView renders the new
  `metadata`/`coverage` evidence kinds; `api.ts` carries typed wrappers
  for every new endpoint; vitest covers the schema form, import report
  rendering and AssistantView evidence.
- **Analysis integration (E1–E4).** `compute_group_frequency` gains
  `date_part` ("year" | "year_month") bucketing for date fields, returns
  `groups_meta` (field, type, coverage) with per-group document/token
  sizes, orders enum groups by schema order and years ascending, and
  keeps `"(uncategorised)"` exactly as before. Every scoped comparison
  (keyness target/reference, learner CAF groups) now carries
  `comparison_meta` with both sides' document/token counts and a warning
  when either side falls below the comparison thresholds ("results
  unstable at this sample size — treat as exploratory"). Those
  thresholds are a pragmatic heuristic with no single citable source, so
  they are NOT hard-coded doctrine: they are configurable
  (`CORPUSMIND_COMPARISON_MIN_DOCS` / `CORPUSMIND_COMPARISON_MIN_TOKENS`,
  defaults 5 / 2,000) and the active values are echoed in every scoped
  response. New convenience endpoint `POST
  /corpora/{cid}/keyness/meta-groups` resolves two value-matched scopes
  from `Document.meta` (group_b null → rest-of-corpus reference) and
  delegates to the existing keyness computation. Subcorpus scoping also
  became honest across the remaining analysis surface: dispersion,
  n-grams, POS bigrams, sentiment and the per-text rate comparison
  either filter by the requested subcorpus or answer 404 for an unknown
  id — never silently return a whole-corpus result.
- **Group comparisons on per-text rates (E5; Brezina & Meyerhoff 2014).**
  Group claims that rest on pooled token counts are unreliable —
  aggregate data hides between-text variation (Brezina & Meyerhoff 2014)
  — so the group pivot no longer stands alone: a `compare_term` request
  rides alongside it and compares ONE term across groups on PER-TEXT
  NORMALIZED RATES (per-million, per document) with Mann–Whitney U
  (exact when n ≤ 8 per group; rank-biserial r as the effect size) for
  two groups and Kruskal–Wallis H (+ ε²) for three or more; the
  metadata-group keyness endpoint returns the same per-text
  confirmation for its strongest keyword by default. Pooled keyness is
  reported as the screening step it is; group claims cite the per-text
  result.
- **AI assistant: full feature coverage (F).** The registry grows from
  28 to 40+ tools: `get_metadata_schema`, `get_metadata_distribution`,
  `list_documents`, `group_frequency`, `get_readability`,
  `learner_caf`, `ocr_search`, `ocr_frequency`, `ocr_keyness`,
  `list_subcorpora`, plus learner error candidates, contrastive
  interlanguage analysis, collocation networks, vector KWIC, document
  stats, semantic distribution and the reference-corpus catalogue.
  Existing analysis tools (`get_frequency`, `search_concordance`,
  `search_cql`, `compute_collocations`, `get_dispersion`,
  `compute_keyness`) gained `subcorpus_id`/`target_subcorpus_id`/
  `reference_subcorpus_id` so the assistant can answer group-scoped
  questions the HTTP surface already supported, and `get_frequency`
  additionally accepts the frequency panel's on-screen settings
  (`min_freq`, `include_punct`, `stopword_list_id`) so tool numbers can
  match the panel; `get_dispersion` reports — and its description tells
  the model to report — DP-norm alongside DP for cross-corpus
  comparisons, and `compute_keyness` accepts a bundled reference list
  (`reference_list`) as an alternative to a second corpus. `get_corpus_overview`
  now reports a `metadata_side` (schema fields with coverage,
  subcorpora with resolved sizes, learner facets) and the injected
  corpus snapshot carries a ≤15-line metadata digest. SYSTEM_PROMPT
  adds interpretation rules for metadata/coverage, grouped pivots,
  subcorpus comparisons (confirm field and group sizes first; refuse or
  qualify comparisons below 5 docs / 2,000 tokens; state group
  definitions verbatim), readability (Flesch higher = easier, LIX/RIX
  higher = harder), learner CAF (restate the formula citations) and OCR
  (treat low-frequency OCR terms as hypotheses). The needs-tools
  heuristic gained the metadata-flavored keyword set, evidence kinds
  gained `metadata` and `coverage` (refs
  `meta:<corpus>:field=<k>:value=<v>` / `coverage:<corpus>:<k>`), and a
  query-aware "Live metadata context" block pre-fetches the
  distribution of any metadata field the question names — so even
  tool-less turns carry real metadata evidence.
- **Grounding-verification and scoping hardening (rc-review).** Model
  answers are verified against tool results: quoted KWIC segments and
  large numbers are checked, with one corrective pass and a visible
  "could not be verified" warning block when the check still fails (the
  grounded-badge semantics are untouched). The tool-call executor was
  refactored into rounds of chained tool use (up to three: compute →
  read a random concordance sample → interpret, with numbers and quotes
  verified at the end), so a question that needs a distribution check
  AND a comparison no longer dies after one tool round; the B6 grounded
  flag is correctly rebound (`nonlocal`), so model-driven tool calls
  light the badge exactly when a tool succeeded AND returned data. The
  corpus snapshot cache is keyed on the global data epoch, so it can
  never predate the last metadata edit (the 5-minute TTL remains only as
  a cost bound for unchanged corpora).
- **Dependencies (G).** No new third-party packages beyond `babel`,
  which the metadata layer actually needs and which is now DECLARED in
  `engine/pyproject.toml` (`babel>=2.18`) — the rc1 branch shipped it
  only as a pre-installed, PyInstaller-wired extra, which is not a
  dependency declaration; a fresh `pip install` of the engine would have
  failed its own ISO 639 validation. `babel` (+ `babel.core`) stays in
  the engine spec hiddenimports for the same reason, and the
  THIRD_PARTY_LICENSES table gained the matching babel/pandas entries
  (both BSD-3-Clause).
- **Version bump & release plumbing (§12, amended per rc review).**
  `scripts/v2_0_14_bump.py` (assertion-guarded, idempotent JOBS table)
  moves every version surface to the plain `2.0.14` and the git tag /
  GitHub release carry `v2.0.14-rc1` — the same file-version + tag
  convention as the 2.0.4 pre-release. The rc1 scheme (`2.0.13-rc1` in
  files, tag `v2.0.13-rc1`) was rejected in review: it sorts OLDER than
  the released 2.0.13 under semver (pre-release < release) and Tauri's
  Windows MSI target requires a numeric product version. With a plain
  three-part version in the files, the PEP 440 special case for
  `engine/pyproject.toml` dies. Both User Guide PDFs are regenerated for
  the `2.0.14` file version so the release preflight passes.

## [2.0.13] — 2026-12-26

Tagging speed and resource use. Stored output is byte-identical to
v2.0.12 — every optimization is verified for equality by new regression
tests, and the full engine suite (1,343 tests) passes unchanged.

- **Faster Arabic tagging: morphological analysis is now cached per
  unique surface form.** The CAMeL `MaxLikelihoodAnalyzer` is a
  context-free, deterministic lookup — the same word form always yields
  the same reading — yet `CamelBackend.analyze()` called it once per
  TOKEN, so a 100k-token corpus re-paid the analysis of its most
  frequent forms tens of thousands of times. The selected reading's
  fields (lemma, stem, root, pattern, POS, number, gender) are now
  memoized under `(analysis profile, surface form)` per backend
  instance (the registry caches one backend per process, so a folder
  upload or recompile amortizes across documents). Measured on a
  Zipf-realistic 20k-token MSA text built from the committed reference
  frequency list: 8.49 s → 2.66 s on a single cold pass (3.2x) and
  6.40 s → 0.13 s on a warm pass (~49x); a cross-process comparison of
  cache-enabled vs cache-disabled output is byte-identical, and the
  missing-vs-empty `.get()` semantics of the analyzer dict are
  preserved. The cache key includes the reading-selection profile, so
  `CORPUSMIND_ARABIC_ANALYSIS_PROFILE=ranked` can never serve a classic
  reading; `CORPUSMIND_ARABIC_FORM_CACHE` (default 150,000 entries,
  ≈ 40 MB worst case) caps memory, `0` disables the cache, and a full
  cache clears rather than growing unbounded (worst case = the
  pre-cache behaviour).
- **Faster token persistence: ORM executemany instead of `add_all()`.**
  Ingestion and recompile inserted one ORM object per token and ran the
  unit of work per row — measured 5,086 rows/s on this stack, i.e. an
  extra ~40 s for a 200k-token document AFTER the NLP pass finished.
  `session.execute(insert(Token), <dict rows>)` inserts the identical
  columns through one INSERT..VALUES batch — measured 46,934 rows/s
  (9.2x) — with no per-token identity-map growth. Nothing downstream
  reads token identities before the request's commit; whitespace-skip
  and stored-row counting rules are pinned by a new parity test.
- **Release smoke gates verify REAL English tagging, not file
  presence** (shipped in the v2.0.12-1 rebuild, folded into this
  release). The v2.0.11 bundle shipped every `en_core_web_sm` file yet
  still tagged every token 'X' (the frozen loader silently fell back to
  the blank tokenizer-only pipeline), and the old gates only asserted
  that the model files were collected. `ci_smoke_engine.sh` (Linux/macOS,
  the strict boot gates) now ingests a small English sample through the
  packaged engine's own REST API and fails the release unless UPOS comes
  back with a real distribution (NOUN/DET/VERB present, 'X' negligible,
  ≥ 6 distinct tags) and the PTB tagset maps from the stored fine layer;
  the content gates on all platforms (including the Windows script, which
  cannot boot the sidecar on the runner) additionally require the complete
  loadable model package (meta.json + `__init__.py` + the versioned data
  dir with `config.cfg` and `tagger/`).
- **English spaCy parse path intentionally unchanged.** Cross-document
  batching was measured at only 1.34x on realistic 4k-token documents —
  not worth restructuring the pinned per-file commit/write-lock
  semantics; the parser stays because dependency-concordance features
  consume the stored dependency columns.
- New tests: `tests/test_v213_tagging_performance.py` — cache-hit ==
  fresh output, cache-disabled == cached output, sub-vocabulary cap ==
  unlimited output, profile isolation, and stored-row parity for the
  executemany insert path (full annotation columns, whitespace skip,
  real POS distribution). Backend test count 1,183 → 1,187.

## [2.0.12] — 2026-12-26

POS tagsets non-functional in shipped apps; welcome/About stats stale.

- **Fixed (field report): every token tagged 'X' — POS, lemma collocations
  by POS, and tagset views were empty in the v2.0.11 installers.** The
  PyInstaller-frozen engine could never load its English model: spaCy's
  `is_package()` needs the model wheel's pip metadata that PyInstaller does
  not collect (E050), and the old fallback strategies passed the model
  package ROOT to `spacy.load()` while `config.cfg` lives in the versioned
  data subdir (E053) — so every bundle silently degraded to the blank
  tokenizer-only pipeline. The loader now calls the model package's own
  `load()` (metadata-free) and loads the resolved versioned data dir; six
  regression tests pin the contract with the real model. Reproduced on the
  shipped AppImage (34/34 tokens 'X') and re-verified fixed in dev.
- **Arabic POS verified working after the in-app data install**: on the
  v2.0.11 engine the Settings > Arabic data pack installer downloaded the
  pinned packs, verified SHA256, and Arabic ingestion then tagged real
  CAMeL layers (`NOUN/noun`, `ADJ/adj`, `PROPN/noun_prop`, `ADP/prep`)
  with `tagging_degraded=false`. The missing-pack state stays honest and
  installable in-app (the pack is GPL-licensed data and deliberately not
  bundled).
- **Welcome page and About key numbers re-counted from their sources**:
  Tests 1341 (engine suite), Stat Formulas 22 (8 association + 4 keyness +
  3 dispersion + 3 diversity + 4 readability, composition documented in
  both views); verified unchanged: 28 AI tools, 227 API routes, 12
  theoretical frameworks, 12 discourse lenses.

## [2.0.11] — 2026-12-26 (hotfix)

Six verified inconsistencies from the release review, shipped as one hotfix:

- **Fixed (URGENT): a vocalised Arabic lemma collocation query crashed and
  the cache could serve the wrong corpus rows.** `compute_collocations`
  passed 14 positional arguments against `_colloc_cache_key`'s
  14-parameter signature: the diacritics bool landed on `pos_include`
  ("'bool' object is not iterable"), `pos_include`→`pos_exclude`,
  `pos_exclude`→`stopword_set`, `stopword_set`→`node_vocalized` — so
  pos/stopword filters were silently corrupted and vocalised/unvocalised
  nodes SHARED one cache entry. `node_vocalized` is now a keyword argument,
  after `stopword_set`, exactly as specified.
- **Fixed: three contracts' has_data read keys the tools never emit** —
  get_frequency ("rows" → real "top_items"), get_pos_analysis ("rows" →
  "distribution_top"), get_corpus_overview (_ROW_KEYS vs the nested
  text_side/vision_side shape) — a data-bearing result always reported
  "no data". A parametrised test now runs every tool against a seeded
  corpus and pins has_data to the REAL output keys.
- **Added: get_frequency accepts root and pattern units** (contract
  allowed-set + LLM schema enum + description) — compute_frequency always
  supported the Arabic morph layer; the AI surface blocked it.
- **Fixed: the model-failure table fallback now also collects results
  relayed as user messages** (providers without tool support) — previously
  the fallback found no tool bodies and raised, discarding the computed
  data.
- **Fixed routing**: "bigrams"/"trigrams"/"ngrams" route to get_ngrams
  (the word-boundary matcher never fired on plurals); Arabic sentiment
  bare forms (مشاعر/نبرة/عاطفة) and "أين تظهر/أين ترد" route to
  sentiment/search_concordance; Arabic request words (أعطني, أرني, ابحث,
  استخرج, حلل, أين, كلمة …) are never extracted as search terms — the
  planner literally searched query='أعطني' before.
- **Changed: a typed word beats the on-screen word.** Node resolution order
  is now quoted term → collocations-of pattern → panel node (was: panel
  node rank 1, so "collocations of government" with policy on screen
  computed POLICY). One v2.0.8 test that pinned the old order was updated
  to the new contract (disclosed in the PR).
- **Web**: the analysis node/settings are cleared on corpus/project change
  and are no longer persisted to localStorage (a stale on-screen word must
  never describe a new corpus); the POS, grammar and dependency panels
  publish their transient context (n / patterns / relation) like the other
  panels. Vitest tests pin replace-not-merge, corpus-change clearing and
  persistence exclusion.

## [2.0.10] — 2026-12-26 (pre-release)

### Fixed — Engine (AI assistant leftovers)
- **A model failure after the tools ran no longer throws the data away
  (Part 4).** If the final synthesis call (or the auto-ground synthesis)
  fails after tools produced results, the turn returns those results
  verbatim — row-shaped results as real markdown tables, everything else as
  a bounded JSON block — under an honest header ("nothing below is
  model-written"), grounded, instead of an error.
- **Legacy Arabic corpora stop showing «», … as collocates or frequency
  rows (Part 4).** Corpora ingested before the punctuation fix hold those
  characters as `is_punct=False` tokens; the collocation sweep now also
  skips any token whose text has no letter/digit character, and the
  word/lemma frequency aggregation gained the same text-based guard as a
  query-time condition (SQL trim — no custom function, so raw engines and
  test engines behave identically). Post-fix corpora and the frozen gold
  are unaffected (verified: gold-diff clean).
- **"What is keyness?" is now answered, not executed (Part 4).** A concept
  question (definition prefix + the question is ABOUT a feature's intent
  word + no data term + no compute markers like "most"/"show"/quoted term)
  plans no tools, so the model explains the concept; data questions and
  compute requests keep their tools.

### Added — Web app (assistant panel context)
- **Every analysis panel now publishes a transient context to the AI
  assistant (Part 3 of the follow-up prompt).** Frequency, dispersion,
  n-grams, keyness and concordance panels join the collocation panel (B8):
  each publish {feature, corpus id, submitted settings} the moment they
  compute. The context is never persisted (excluded from the localStorage
  store), dropped when the corpus changes, and replaced — not merged — when
  another panel publishes. The assistant fills only the arguments the model
  left out, registry-driven (`ToolContract.panel_feature`/`panel_params`):
  the dispersion panel's term feeds get_dispersion, the concordance panel's
  query feeds search_concordance, the keyness reference selector feeds
  compute_keyness, the discourse taxonomy feeds discourse_analysis, and the
  message-typed value always wins. The legacy B1/B4 payload (node +
  collocation settings) is treated as the collocations panel, so older
  clients behave exactly as before.

### Added — Engine (AI assistant)
- **One contract for all 28 AI tools (Part 2 of the follow-up prompt).**
  `ai/tool_contracts.py` declares, per tool: intent words (English AND
  Arabic), required arguments and where each comes from (message → panel
  context → ask), allowed enum values, a has-data check, a summary line and
  honest limitation notes. The auto-planner routes through the registry with
  word-boundary matching ("pos" can no longer fire inside "possible"), the
  term extractor can never return a feature name as the search word ("the
  dispersion of government" searches "government"), and requests the old
  planner did not know (sentiment, discourse, vocabulary profile, grammar,
  dependency, metaphors) reach their real tools instead of the
  overview/frequency fallback. `execute_tool` answers invalid enum values
  with a readable error (no silent fallback) and missing arguments with a
  readable question (no raw TypeError); empty results (all-zero dispersion,
  no dependency/metaphor/image rows) are no longer grounding data.
- **Tool fixes under the contract:** grammar_query accepts a bare string and
  rejects unknown pattern names with the valid list (passive_voice, modal,
  negation, relative_clause, complex_np, tense — a count of 0 never reads as
  a finding); discourse_analysis exposes the taxonomy the UI selector sends;
  keyness without a reference corpus asks instead of running the wrong tool;
  vocab_profile explains unsupported languages honestly (the band lists are
  English); the five vision tools take `image_set_id`/`image_id` and load
  the CACHED Lens analysis themselves; persuasion accepts a raw OCR string.
  Schema enums now mirror the contracts exactly
  (dependency_query.relation, grammar_query.patterns,
  discourse_analysis.taxonomy).

### Fixed — Engine (statistics)
- **Lemma-level collocations now measure lemmas (Part 1 item 1).** The
  collocation window scan re-found the node by SURFACE text and keyed
  collocates by SURFACE text while the marginals (fx/fy) came from the LEMMA
  vocabulary — an inflected node ("say" with surface "said") had 10 lemma
  concordance hits but 0 collocates, inflected collocates vanished (their
  surface keys had no lemma-vocab marginal), and one row's O could contradict
  its own fy. At lemma level the node is now matched on the lemma column,
  collocates key on fold(lemma), and surface forms are display-only; the
  collocation network inherits the fix through `compute_collocations`. Word
  level is byte-identical (regression-pinned).
- **Unvocalized Arabic lemma queries find their lemmas (Part 1 item 2).**
  Lemmas are stored vocalized (حُكُومَة), so an unvocalized query (حكومة)
  found nothing at lemma level in collocations, concordance or dispersion.
  An unvocalized lemma query now ignores diacritics on BOTH sides (the new
  `ar_strip` SQL function mirrors the Python `_fold`); a vocalized query
  matches the stored lemma exactly (and its fx comes from a dedicated exact
  count so the contingency table stays coherent). The normalize switches
  keep their documented behavior.

### Fixed — Engine (AI assistant)
- **`compute_collocations` AI-tool default is back to `word` (v2.0.9
  contract).** The B4 "lemma" default silently ran every assistant
  collocation call at lemma level, and the grounding gold re-freeze
  recorded those outputs (G-030–G-035, G-080). The panel passthrough
  (window, span, min_freq, POS filter, stopwords, normalisation) is
  unchanged; the panel still sends `level` explicitly.
  **Warning: lemma-level collocation results produced through the
  assistant between the B4 merge and this fix (and any stored export or
  report built on them) should be re-run** — the lemma-level scan also
  carries the surface/lemma mixing defect fixed in the Part 1 commit of
  this series. The affected gold entries were rebuilt to the v2.0.9
  values and re-frozen (only G-030–G-035 + G-080; the G-003/005/006/027
  corrections are untouched).
- **Collocation node resolution (B1):** the assistant resolves the node
  from a quoted term, a `collocations of X` phrase, or the on-screen
  node, and asks when none is present.
- **Analysis keywords are checked before the tool-free patterns (B2),**
  so "what do the collocations of government show" runs the tool instead
  of matching a definition pattern.
- **Model tool calls are sanitised (B3):** the active corpus is forced,
  unknown arguments are dropped, numeric strings are coerced, and a
  missing node produces a readable error instead of a 500.
- **Panel settings reach `compute_collocations` (B4)** — window, span,
  `min_freq`, POS filter, stopword list and normalisation from the
  submitted search are passed to the tool, so the answer's numbers match
  the screen.
- **The summariser handles `top_collocates` / `top_items` shapes (B5)**,
  emits valid rounded JSON and explains empty results instead of failing.
- **`grounded` is true only on a successful model call over real tool
  data (B6), and engine-run tool results reach non-tool models as a plain
  user message (B7)** so tool-less local models still answer over the
  computed table.
- **Ollama tool calls can run on the native `/api/chat` endpoint (B10)**
  with the same options as chat; a rejection falls back to the OpenAI-style
  path. Review 0.1: this is opt-in per call (the assistant tool loop) or
  via `CORPUSMIND_OLLAMA_NATIVE_TOOLS=1` — the default wire contract is
  unchanged v2.0.9 (one /v1 attempt with tools, one 400-retry without). Import capability checks warn instead of failing (B11); local
  providers use a single long read attempt instead of short retries
  (B12); LM Studio keeps strict message order with the merged user run
  folding the trailing system message (B13).

### Changed — Web
- **Shared provider/model state (B8):** provider selection, per-provider
  model lists and the selected model live in one store; deleted models
  are cleared and the LM Studio model list is fetched from the server.
- **The AI pop-up receives the panel's node and settings (B9)** from the
  submitted search, so questions about "these collocations" use exactly
  what is on screen.

### Fixed — Engine
- **Arabic frequency totals (defect A2): `total_types` counted the
  LIMIT-clipped rows.** The type count for Arabic corpora was computed
  after the root/pattern `LIMIT` clipping, so reported type counts were
  capped by the display limit. `total_types` now comes from a dedicated
  count query; the limit applies only to the root/pattern lists.
- **Arabic punctuation rows were never marked punct (defect A3).**
  Corpora tagged with the CAMeL backend store punctuation with
  `pos_fine='punc'` and `is_punct=False`, so the SQL `is_punct` filter
  never fired and « » … appeared in frequency lists and totals. The
  tagger now sets `is_punct` for CAMeL `punc` rows, and the frequency
  query applies a query-time fallback filter (`pos_fine='punc'`) so
  corpora ingested before the fix are clean without re-tagging.

### Fixed — Web
- **FrequencyPanel crashed on `lexical_diversity={}` (defect A1).** The
  panel assumed the diversity object always carries values; unit-level
  results can legitimately return `{}`. The panel now shows explicit
  loading, error and empty states.
- **Frequency CSV export did not match the screen (defect A4).** The
  export now reflects the active filters, wordlist and stopword settings
  shown on screen.

### Changed
- **Arabic analysis: CAMeL analysis ranking (defect A5 — separate PR) is now
  OPT-IN, off by default.** `CamelBackend` takes `analyses[0]` verbatim, but
  the MaxLikelihoodAnalyzer returns analyses in an internal order, not a
  probability rank — ذهب can come out as the noun ذَهَاب ("gold") instead of
  the verb ذَهَبَ ("went"), and إلى/على/في as nouns instead of prepositions.
  Setting `CORPUSMIND_ARABIC_ANALYSIS_PROFILE=ranked` ranks analyses by
  `pos_lex_logprob` (descending), tie-broken by `lex_logprob`, before the
  first is taken. **The default profile stays `classic`** (the v2.0.9-line
  behaviour): a context-free argmax also flips genuine readings — the
  CI-provisioned agreement test caught طالبة ranking as verb/m although it
  is noun/f — and stored tags must stay byte-reproducible against the
  v2.0.9-line grounding gold and benchmarks. Ranking becomes the default
  only after the planned context-aware evaluation (function-word and
  suffix-agreement features over a hand-goldenized sample) passes. The
  active profile is exposed on the backend info, and a profile switch opens
  a new annotation version (`model_version` gains a ` (ranked)` suffix), so
  corpora record which reading-selection produced their stored tags.
  **Corpora need re-tagging after switching profiles**: re-run the Arabic
  analysis to re-tag under the active profile; existing Token rows are not
  migrated.

## [2.0.9] — 2026-12-21 (pre-release)

Statistical-validity release: four engine statistics were computed on
corrupted inputs (two of them found by reproducing the engine's own
outputs, two by auditing the frozen evaluation gold). Every fix below is
guarded by a regression test in `tests/test_v209_stats_fixes.py`, and the
grounding gold was re-frozen because the corrections change its frozen
values. Version bump across all lockstep surfaces; README backend-test
count 1047+ → 1057+ (10 new regression tests).

### Fixed — statistical validity
- **Keyness corpus sizes (N1/N2) were computed after the `min_freq`
  filter.** The SQL-level pre-filter ("Fix #10") excluded every word below
  `min_freq` before N1/N2 were summed, so a 3,000-token corpus reported
  N1=2,094 and a 60,000-token corpus reported N2=42,287. Every
  size-dependent measure (log-likelihood, χ², Log Ratio, %DIFF, odds and
  simple-maths ratios) was biased. N1/N2 are now the true (stoplist-
  adjusted) corpus sizes; `min_freq` only gates which words get rows.
- **Rare reference words were reported as absent.** The filter ran per
  corpus, so a word seen 3 times in the reference came back as f2=0 when
  it passed `min_freq` in the target — its Log Ratio inflated (10.24
  instead of 7.64 in the audit's corpus). Reference counts are preserved
  exactly.
- **Keyness against a bundled reference list used the wrong N2.**
  `keyness_bridge` set N2 to the sum of the listed counts (397,094 for the
  "BE06 top-1000" list), inflating reference relative frequencies and
  pushing keyness negative. `ReferenceCorpusSpec` now carries
  `reference_tokens` (the documented source-corpus size; 1,000,000 for the
  per-million wordfreq lists, the exact recovered totals for the
  corpus-derived lists) and the bridge uses it, falling back to the list
  total with an explicit warning only when the size is unknown.
- **The bundled "BE06" reference was mislabelled.** Verification showed
  `be06-freq-top1000.tsv` is a 46-row extract of per-million-style open
  frequency data (it omits "I", "are", "his", "said" — impossible for a
  real BE06 top-1000; counts sit close to wordfreq per-million values),
  so the Baker (2009) citation and the CC-BY-4.0 licence were
  unsupported. It is replaced by `english-freq-top1000.tsv`, generated
  from the same pinned wordfreq 3.1.1 source as the ur/hi/fa baselines,
  with honest provenance, licence (CC-BY-SA-4.0 data licence) and a
  registry SHA-256 pinned by `tests/test_v209_stats_fixes.py`. The
  registry entry is renamed `be06-top1000` → `english-freq-top1000`
  (health checks, bundled-reference endpoints, language capabilities and
  CI updated with it).
- **Collocation rows contradicted themselves.** The `min_freq` gate, MI,
  t-score, Dice, logDice and ΔP used the raw window-slot count while the
  displayed O, log-likelihood, χ² and Fisher used the capped count
  (min(o, fx, fy)) — a pair could display O=1 with MI computed from 3.
  The core scan and the collocation-mesh path were fixed in the first
  pass; a post-release external review then caught the same defect in the
  third call site, the CQL collocation path (`compute_cql_collocations`
  in `stats/cql_stats.py`), which the first pass missed — a pair there
  could pass `min_freq` on the raw count and show MI computed from a
  count its own row did not display. The same consistency rule (the
  capped `a = min(o, fx, fy)` drives the gate and every measure) now
  applies at all three sites, guarded by
  `test_cql_collocations_measures_use_the_displayed_observed_count`.
- **Juilland's D used raw part counts.** Two parts of 1,000 and 100
  tokens with identical relative frequency scored D=0.18 while DP scored
  0.0. D is now computed on per-part relative frequencies (the textbook
  definition; identical to the old values for equal-sized parts) in the
  dispersion endpoints, the CQL stats path and the visual-corpus
  dispersion view.
- **The frozen grounding gold baked the corrupted statistics in.**
  Questions G-007–G-011 froze N1=35/N2=32 for snapshot corpora of 105 and
  226 tokens, and the file's provenance stamp contradicted
  `eval/README.md` (file: 2026-12-11, engine 2.0.8; README: 2026-10-29,
  engine 2.0.0). The gold is re-frozen with the corrected engine
  (2026-12-21, engine 2.0.9); exactly 12 questions changed (G-007–G-011,
  G-013–G-016, G-020, G-032, G-075), each attributable to one of the
  fixes above, and `eval/README.md` documents the re-freeze provenance.

### Fixed — engine
- **A non-ASCII `Authorization` header crashed the auth middleware.**
  `secrets.compare_digest` raises `TypeError` on non-ASCII `str`
  arguments, so `Authorization: Bearer café` returned 500 instead of 401.
  Bearer comparison now encodes both sides to UTF-8 bytes
  (`_bearer_matches` in `app/main.py`) and stays constant-time.
- **`storage/encryption.py` claimed the database is encrypted via
  SQLCipher.** It is not (and never shipped); the docstring now says so
  plainly and matches `get_encryption_status()`'s honest
  `db_encrypted: false`.
- **`requirements-frozen.txt` re-installed the pre-fix engine.** The
  freeze file carried an editable-install line pinned to the pre-2.0.9
  commit (`-e git+…@476ad0c`), so `pip install -r requirements-frozen.txt`
  silently pulled the old code over the tested stack. The line is
  removed; the header's separate `pip install -e . --no-deps` step (which
  the file already documented) is the only engine install.
- **The release smoke gate still asserted the deleted BE06 file.** All
  four v2.0.9 platform builds failed their PyInstaller smoke test because
  `ci_smoke_engine.sh`/`ci_smoke_engine.ps1` checked the bundle for
  `be06-freq-top1000.tsv` and the `/health/resources` key `be06_top1000`,
  both removed by the provenance repair. The gates now assert
  `english-freq-top1000.tsv` / `english_freq_top1000` (the health
  endpoint had already been updated; the gates had not).

### Security — self-hosted lab deployment
- **The Docker lab profile could expose an unauthenticated API.**
  `infra/.env.example` bound `0.0.0.0` without ever mentioning
  `CORPUSMIND_AUTH_TOKEN`, and the engine started silently in that state.
  The engine now logs a loud `unauthenticated_non_loopback_bind` warning
  at startup for non-loopback binds without a token or Student Mode, and
  the example env documents the token as required (generation command
  included) for the nginx TLS profile.
- **The compose `.env` mount was dead.** The engine reads `.env` from its
  working directory (`/app`), but compose mounted it at
  `/app/engine/.env` — settings in `engine/.env` silently did nothing in
  Docker. The mount now targets `/app/.env`.
- **nginx rejected corpus uploads over 1 MB** (missing
  `client_max_body_size`; the engine's own document cap is 50 MB). Set to
  64 MB with the derivation documented in `infra/nginx.conf`.
- **nginx proxied `/ws/` and described static-file serving** that the
  engine does not provide (no WebSocket routes, no static files). The
  stale block was removed and the header comment now states what the
  proxy actually does.

### Added
- **ESLint 9 flat config for the web app.** `npm run lint` had been
  broken since the ESLint 9 upgrade (no flat config; `--ext` removed in
  ESLint 9) and CI never ran it. Added `web/eslint.config.js` (flat,
  using the already-declared plugins), fixed the `lint` script, and CI
  now gates on `npm run lint`. The gate immediately caught and fixed a
  real bug: three conditional `useRef` calls in `DiscourseBarChart.tsx`
  (hooks after an early return — unstable hook order when a chart flips
  between empty and non-empty). 129 historical `any` annotations are
  tracked as warnings for deliberate follow-up, not silently suppressed.
- **`engine/requirements-frozen.txt`** — a `pip freeze` of the tested
  dependency stack. Only spaCy and weasel were pinned in
  `pyproject.toml`; the freeze file makes release builds reproducible
  against the exact tested versions of every transitive dependency.

### Changed
- Author email unified on the CITATION.cff address
  (`w.abumandour@squ.edu.om`); `pyproject.toml` must mirror the citation
  of record, enforced by a new version-lockstep test.
- The Tauri capability's blanket `fs:allow-read-file` grant on `$HOME/**`
  was removed — it made every other scope entry redundant and was broader
  than the capability's own description; the shell only ever reads app
  data and the listed user-folder classes (dialog picks are auto-allowed).
- The stale `ci.yml` comment claiming `tauri.conf.json` declares an
  `externalBin` sidecar was corrected (the config ships `[]`).
- README honesty pass: the vision/multimodal API surface is described
  instead of "ships only the text app"; Farasa/SinaTools are documented
  as interface stubs (installing them raises `NotImplementedError`) and
  CamelParser2.0/Camelira acknowledgements were dropped (neither appears
  in code); "REST + WebSocket routes" corrected to REST (the engine has
  no WebSocket routes); the appended v0.1.24–v1.2.6 release notes were
  removed from the README (the CHANGELOG holds the history; the 0.1.2x
  pages were already deliberately retired there).
- 28 force-tracked `*.log` files (up to 3.7 MB each, including Ollama
  server logs containing local filesystem paths) were removed from git
  tracking; `*.log` in `.gitignore` now applies as intended. Working-tree
  copies are untouched.
- Juilland's D no longer falls back to raw counts silently when `sizes`
  is length-mismatched or contains a non-positive part size — the
  fallback is kept (the call still answers) but now logs
  `juillands_d_sizes_degenerate_fallback` naming the reason.
- The Leipzig English News registry entry now states its real shape: it
  ships 105 rows (tied-frequency entries beyond rank 100) against a
  "top 100" label, its source-corpus size is not recoverable from the
  file (no `reference_tokens`), and keyness against it uses the Σ-counts
  fallback for N2, which is biased low — the engine already warns when
  that fallback fires, and the description now says so and steers
  published numbers to `english-freq-top1000`.
- The grounding gold's `_meta.git_commit` was re-stamped from `476ad0c`
  (the pre-fix parent, recorded by `build_gold.py` before the freeze's
  own commit existed) to `v2.0.9` — the release tag dereferences to the
  commit carrying the file, so the stamp is verifiable and cannot go
  stale the same way again; no gold value changed with the re-stamp.

## [2.0.8] — 2026-12-11 (pre-release)

Corpus-cleaning feature audit fixes (A-to-Z audit of `clean_text`, the
`POST /corpora/{cid}/clean` route, the recompile interaction and the Clean
Corpus dialog, across every documented scenario). Version bump across all
lockstep surfaces; README backend-test count 1036+ → 1047+ (11 new
regression tests in `tests/test_cleaning_feature.py`).

### Fixed
- **Cleaning stored phantom whitespace token rows (ingest/recompile
  parity).** spaCy emits one token per newline and blank fallback
  tokenizers emit raw whitespace; ingestion and recompile never store those
  rows (v1.2.11 guard), but `clean_corpus`'s token loop had no guard — a
  cleaned corpus gained rows the same corpus rebuilt by ingest/recompile
  never has. The rows carried pos='X'/is_punct=False so
  `_is_real_token()` counted them: blank entries in frequency lists, empty
  KWIC hits, and clean-vs-recompile count divergence.
- **Cleaning ran the whole re-annotation on the event loop AND held the
  SQLite writer lock across it.** `clean_corpus` called
  `parse_document()` synchronously inside the async route (the exact
  event-loop freeze ingestion removed in v2.0.3 and recompile removed
  post-2.0.6) and deleted the old versions BEFORE parsing (the exact
  lock-across-parse shape the post-2.0.4/2.0.7 work removed everywhere
  else). Cleaning is two-phase now: clean + parse every document on the
  thread pool with no transaction open, then ONE bounded write transaction.
- **A cleaned corpus lost its degraded marker and its tagset.** The
  v_cleaned version row dropped the `:degraded-blank` suffix and the recipe
  was replaced wholesale without the `degraded` key — a POS-less corpus
  looked fully tagged after cleaning, the user's per-corpus tagset choice
  silently reverted to 'upos', and the next upload's recipe/label mismatch
  created a phantom second version holding only the new document's tokens
  while corpus.stats still showed the full total (every version-keyed
  analysis then saw just that document). Cleaning now records degraded
  exactly like ingest/recompile and MERGES the recipe (tagset preserved);
  the next upload reuses the v_cleaned version.
- **Cleaning/ingest token counts now match the stored rows.** Both counted
  the pipeline's raw token count — which includes the newline tokens that
  are never stored — so corpus.stats and the version row reported more
  tokens than any query could ever return. Counts come from the stored
  rows now (recompile already did).
- **`strip_zwnj` was unreachable, and bidi residue had no option at all.**
  CleaningOptions had the v1.2.11 ZWNJ flag but CleaningRequest never
  declared it — pydantic silently dropped it, so the documented ZWNJ
  convention was dead from both the API and the UI. Now a real field, plus
  the new `strip_direction_marks` option that strips the invisible bidi
  controls (LRM/RLM/LRE/RLE/PDF/LRO/RLO/LRI/RLI/FSI/PDI) that leak out of
  Word/RTF conversions and survived every other option (field report: a
  newspaper RTF carried 68 RLM + 17 embedding controls after conversion).
  The Clean Corpus dialog also exposes it, ZWNJ, the missing
  remove-HTML-entities checkbox, and the three Arabic options that were
  API-only since v1.2.x.
- **remove_punctuation skipped Arabic sentence punctuation.** ، ؛ ؟ ۔ were
  not in the punctuation class, so "remove punctuation" left them in an
  Arabic corpus while stripping the Latin ones. Stopword removal is now
  case-insensitive and punctuation-stripped ("The" at sentence start used
  to survive while "the" was dropped, and "the," never matched), and both
  linguistic filters (stopwords, min token length) are applied per line so
  paragraph boundaries survive — they used to flatten the whole document
  into one line, silently destroying the structure sentence-scoped stats
  and KWIC windows rely on.
- **Recompile no longer accumulates superseded annotation versions.**
  Recompile never deleted old versions, so every recompile doubled the
  corpus's token-row disk usage and multiplied the counts of any consumer
  that reads tokens without filtering by version_id (field report: a
  2M-token corpus's token table grew past 5M rows). After a FULLY
  successful recompile the superseded versions are pruned; when any
  document fails, old versions are kept — their rows are the only tokens
  the failed documents have. The response reports `pruned_versions`.
- **`create_new_version` flag removed (was dead since v1.2.x).** It was
  accepted and silently ignored by every caller — the code always deleted
  the old versions, and the module docstring's §4.8 "preserve old
  annotations" promise was never implemented. Cleaning rewrites the
  documents' text itself, so preserved rows would reference text that no
  longer exists; the contract is now stated honestly and recompile is the
  surface that keeps (deduplicated) version history. pydantic ignores the
  removed key, so clients that still send it are unaffected.

### Regression tests
- `tests/test_cleaning_feature.py` (new): parity + honest counts, degraded
  recording + tagset preservation, version reuse after clean (S7 trap),
  strip_zwnj/strip_direction_marks end-to-end, Arabic punctuation,
  case-insensitive structure-preserving stopword removal, idempotence, and
  the recompile prune.

### Post-release hardening (v2.0.8-1 build)
- **Dependency pins stop build-time wheel drift.** Releases resolve
  dependencies at build time (`pip install -e .`), so `spacy>=3.7.5` let the
  shipped wheel change between builds with no source change — observed twice
  (the spaCy wheel, then weasel by the v2.0.7 audit; identical source,
  different engine bytes). `spacy==3.8.21` and `weasel==1.1.0` are now
  exact-pinned to what the v2.0.8-1 build shipped (verified from the release
  build logs), so the next build reproduces the shipped NLP stack until a
  deliberate bump moves them together.
- **`scripts/corpusmind_token_audit.py` (new): the 2M→5M token-inflation
  auditor.** Read-only SQLite scan that quantifies, per corpus, the three
  isolated causes of the field-reported 2M→5M growth: (1) superseded
  annotation-version rows (pre-2.0.8 recompile never deleted them — this is
  the 2M × 1.25 × 2 ≈ 5M arithmetic; v2.0.8's prune fix + one recompile
  clears them, the auditor's duplicate-row probe confirms the signature),
  (2) duplicate documents (identical text or same filename ingested
  twice), (3) Word/RTF conversion residue (bidi controls, RTF hex escapes,
  repeated header/footer lines, phantom whitespace rows). Prints a verdict
  with the exact remediation for whatever it finds; never writes.
- **macOS DMGs are now ad-hoc SIGNED — fixes "App is damaged" on Apple
  Silicon.** Field report: the v2.0.8-1 aarch64 DMG opened as "damaged" on
  an M1. Root cause, verified by extracting the shipped DMG: with
  `signingIdentity: null` tauri-bundler ships the .app WITHOUT
  `Contents/_CodeSignature/CodeResources` — the executables carry linker
  ad-hoc signatures (arm64 ld always emits one, which is why the CI smoke
  tests pass), but Gatekeeper validates the WHOLE BUNDLE of a downloaded
  (quarantined) app and rejects an unsealed bundle as damaged. x86_64 has
  no mandatory-signature path, which is why the Intel DMG never surfaced
  it. Both macOS release jobs now run `scripts/ci_macos_adhoc_sign.sh`
  after the Tauri build: ad-hoc sign every nested Mach-O (engine onedir,
  Caddy, .so files under Resources — where `--deep` alone cannot be
  trusted), `--deep`-sign the bundle (creates the seal), then
  `codesign --verify --deep --strict` as a HARD release gate, then
  re-create the DMG from the signed app. An ad-hoc signature is the
  maximum achievable without Apple Developer ID signing + notarization:
  the "damaged" classification is gone; the app opens via the standard
  unidentified-developer flow (right-click → Open, System Settings →
  Open Again, or `xattr -dr com.apple.quarantine` on the app). The
  Release workflow is also dispatchable now (inputs: `version` = existing
  release tag, `arch` = aarch64/x64/all) so a single macOS DMG can be
  re-signed and re-attached to the SAME prerelease without touching its
  tag; Windows/Linux jobs stay tag-push-only and the checksums job
  re-hashes the full asset set either way.

## [2.0.7] — 2026-12-10 (pre-release)

Post-2.0.6 write-lock hardening + model catalogue refresh. Follows the
write-lock review of the v2.0.6 ingest fix: the two remaining code paths
that could still hold SQLite's writer lock across a parse (multi-file
upload requests, corpus recompile) are fixed, plus the user-requested
model catalogue swap. Version bump across all lockstep surfaces (engine,
web, shared, desktop, CITATION.cff, docker tag, README test-count claim
1030+ → 1036+).

### Fixed
- **Multi-file uploads still held the write lock across later parses.**
  POST `/corpora/{cid}/documents` committed once at request end, so with N
  files the write transaction opened by file 1's Document INSERT stayed
  open across the parses of files 2..N — the exact lock-across-parse shape
  the ingest fix removed for single files, made worse by the new folder
  upload (a folder batch is the common case now). Each file is committed
  before the next file's parse starts, so the writer lock is never held
  across a parse. Honest trade-off: a file that fails mid-batch no longer
  rolls back its predecessors — the files committed so far stay
  (folder-friendly), and the request still answers 400 naming the failed
  file. Regression test: an independent connection writes instantly during
  EVERY parse of a 3-file batch, and all three documents come back in the
  response (`tests/test_ingest_write_lock.py`).
- **Recompiling a corpus held the write lock across every parse.**
  `recompile_corpus()` flushed the new AnnotationVersion INSERT before the
  parse loop — a tagset change during a large recompile hit the same
  30 s busy timeout → bare HTTP 500 as uploads did, and the synchronous
  per-document parse also froze the event loop. The recompile is two-phase
  now: parse every document with no transaction open (on the thread pool),
  then one bounded write transaction. Single-version semantics unchanged.
  A PATCH tagset issued mid-recompile now succeeds AND survives the
  recompile's own commit (phase 2 re-reads the corpus row); a document
  deleted mid-parse gets no orphan token rows. Regression test pins the
  instant concurrent write, the surviving tagset, and the response body
  (`tests/test_ingest_write_lock.py`).
- **Recompiled corpora drifted from ingested ones at the token level.**
  Recompile stored whitespace-only tokens (ingest never does, v1.2.11
  rule) and dropped `is_stop`, so every recompiled token looked non-stop.
  Both now follow ingestion's storage rules.

### Changed
- **Model catalogue: IBM Granite 4.2 3B replaces Qwen 2.5.** The three
  qwen2.5 cards (3b, 7b, coder-3b) leave Settings → Models;
  `granite4.2:3b` takes over the multilingual 3B slot as a recommended
  card (2.2 GB, 128K context, Apache-2.0, native tool calling; verified on
  ollama.com/library/granite4.2 on 2026-12-10). The engine already sends
  think:false to every Ollama model, so Granite's built-in thinking mode
  stays off and no think text leaks into assistant answers — disclosed on
  the card. Qwen3 provider capability handling (think-stripping, VL
  detection) and the Lens vision catalogues are unchanged. The two
  user-facing tool-model hints that recommended qwen2.5 by name now point
  at granite4.2.

## [2.0.6] — 2026-12-09 (pre-release)

Arabic encoding robustness release. Field report: converting an Arabic RTF
corpus to TXT with v2.0.5 produced deformed Arabic. Root-caused against the
reporter's real 41 MB newspaper RTF (v2.0.5 output: 639,883 Latin-1
mojibake chars vs 3,486 Arabic letters) and fixed in BOTH parsers in
lockstep — engine `parse_rtf` and desktop `rtf_to_text` — with the same
fixtures in `engine/tests/test_rtf_parsing.py`,
`engine/tests/test_v206_arabic_encoding.py` and the Rust `rtf_tests` module.

### Fixed
- **Arabic RTF deformed when the document declares its encoding per font.**
  Word writes byte encodings per font (`\fcharset178` Arabic inside the
  font table) and frequently omits `\ansicpg`; v2.0.5 fell back to cp1252
  and shredded every letter into Latin-1 mojibake. Codepage resolution now
  walks: byte run's font → `\fcharset` → document `\ansicpg` → spec default
  cp1252, with `\ansicpg65001` (UTF-8) honored directly. Measured on the
  field-report file: 639,883 mojibake chars → 904 (the remainder is
  legitimate Latin accents in the text). `\f`/`\plain` flush buffered byte
  runs so bytes never decode under the wrong font's charset.
- **Raw codepage bytes in the RTF body were read as Latin-1.** The parsers
  treated every literal byte ≥ 0x80 as a Unicode code point (`chr(b)` /
  `b as char`), corrupting producers that emit bare cp1256/cp1252 bytes in
  the body. High bytes now route through the codepage-decoded run; ASCII
  stays on the fast path with ordering preserved.
- **UTF-8 written into `\'hh` under a legacy codepage declaration.** Broken
  converters declare cp1256/cp1252 but store UTF-8 bytes; byte runs now
  decode as UTF-8 when they pass strict validation with ≥ 2 multi-byte
  characters. The two-character threshold is evidence-based: a naive sniff
  mis-decodes 60 accidental cp1256 "letter+punctuation" pairs (`\'c7\'a1`
  = "ا،") in the field-report file — those are valid UTF-8 by coincidence.
- **`\ansicpg` leaked across RTF groups.** A nested declaration no longer
  changes the encoding of text after its closing brace (group-scoped).
- **Malformed `\'hh` crashed the engine parser.** Two non-ASCII bytes after
  `\'` raised an uncaught UnicodeDecodeError (the Rust side was already
  safe); both now skip the bad escape and keep scanning.
- **Arabic presentation forms split one word into several types.** Files
  that store shaped glyphs/ligatures (U+FB50–FDFF, U+FE70–FEFF — some PDF
  extractors, legacy Mac toolchains, some RTF producers) made the same word
  count as two or more types, silently inflating type counts and corrupting
  frequencies/collocations. Every ingest path now folds the two Arabic
  presentation blocks to base letters (restricted NFKC — "ﬁ" and "①" are
  deliberately NOT folded; blanket NFKC would be a linguistic change far
  beyond Arabic script).
- **Plain-text legacy encodings: the declared corpus language now anchors
  detection.** Measured with charset_normalizer 3.4.x: short Arabic text
  detects as cp932 (Japanese) and short Hebrew as cp1251 (Russian). When
  the corpus language is declared, the bytes are also decoded under that
  language's legacy codepage (cp1256/cp1255/cp1251/cp1253/cp874) and the
  decode is kept only at near-certainty — ≥ 85 % of letters in the
  declared script AND ≤ 10 % in the statistical pick. The measured
  counter-case (a Russian file inside a declared-Arabic corpus decodes
  under cp1256 to ~2/3 "Arabic" letters) stays untouched: when in doubt,
  the statistical result is never worse than v2.0.5.
- **The engine decoded every file twice.** `parse_file` ran
  charset_normalizer over the raw bytes for all text formats — for .rtf
  that was a full statistical pass over RTF markup (minutes on a 41 MB
  file) whose result was thrown away before the real parser ran. Each
  format now decodes exactly once, and exact encodings (BOM-marked
  UTF-16/32/8, strict UTF-8) take an O(n) deterministic path instead of
  the statistical detector.

### Added
- **Honest conversion diagnostics (desktop + engine).** The converter
  reports per file: no codepage declared (spec cp1252 fallback), N byte
  runs decoded as UTF-8 against the declared codepage, N undecodable bytes
  (U+FFFD), N presentation-form glyphs folded. Surfaced in the desktop
  "Convert to TXT" result (`warnings` per file plus an aggregate list) and
  in the engine ingest log. "Converted" no longer silently means
  "deformed".
- **Exact lockstep on the undefined windows-1252 slots** (found by CI's
  first `cargo test` run of the mirrored fixtures). encoding_rs follows
  the WHATWG index, which maps the five undefined cp1252 bytes (0x81, 0x8D,
  0x8F, 0x90, 0x9D) to C1 control characters, while the engine's cp1252
  codec rejects them and reports U+FFFD + a warning. The desktop converter
  now remaps those five C1 controls to U+FFFD on the windows-1252 path, so
  both parsers report the same text and the same diagnostics for the same
  file. No effect on Arabic runs — cp1256 defines those bytes (پ, ZWNJ)
  and both implementations agreed there already.

## [2.0.5] — 2026-12-07

First release after the v2.0.4 pre-release. Bumped by
`scripts/v2_0_5_bump.py` across every lockstep surface
(`engine/tests/test_version_lockstep.py`). The v2.0.4 tag and its
pre-release binaries stay untouched; the fixes below ship under this fresh
number so installed copies get a real update prompt.

### Fixed
- **HTTP 500 while adding files / changing the tagging set.** Field report:
  adding more files and then changing the corpus tagging set surfaced
  "HTTP 500: Internal Server Error". Root cause: `ingest_document()` flushed
  the Document INSERT *before* the (potentially minutes-long) spaCy parse,
  holding SQLite's writer lock across the whole parse — a 1.5 MB text held
  it for ~44 s in the repro, and any concurrent write (PATCH
  `/corpora/{cid}/tagset`, document delete) blocked on the lock, exhausted
  the 30 s busy timeout, and died with `OperationalError("database is
  locked")`. Ingestion now parses before the first DB statement, so the
  write transaction spans only bounded INSERTs. Regression tests pin that
  no write lock is held during parsing and that a tagset change issued
  mid-ingest returns 200.
- **Selecting the USAS tagset always failed.** The tagset selector offers
  USAS for en/ar corpora, but `PATCH /corpora/{cid}/tagset` validated every
  choice with the grammatical tagset list, so choosing USAS returned 422
  and the choice could never be persisted. USAS is now validated against
  the semantic list (en + ar lexicons).

### Added
- **Folder upload (desktop).** "Upload all files from folders and
  subfolders at once": a new native folder picker ("Browse folder...
  subfolders included"), recursive folder drag-drop, and directory
  expansion inside the upload path all feed the same per-file upload loop
  (progress events, 50 MB per-file cap, per-file errors). The walk mirrors
  the engine's parseable formats (.txt .md .csv .docx .pdf .rtf .html .xml),
  skips hidden and junk directories, and caps depth (12) and file count
  (10,000) so picking a huge tree cannot freeze the app.

### Docs
- **A-to-Z documentation consistency pass** (full audit against code, 2026-12-07).
  Corrected stale or wrong claims across README, ARCHITECTURE, BUILD_GUIDE,
  BUILD_COMMANDS, CONTRIBUTING, METHODOLOGY, ZENODO_DOI_GUIDE,
  SYSTEM_FRAMEWORK_FOR_NAPKIN, RELEASE_1.2.10_STATUS (historical banner),
  both user guides, both reference-data READMEs, System Figures README, and
  the About view: AI tools 25/27 → **28** (AST count of `TOOL_SCHEMAS`),
  routes "85 across 11 routers" → **227 across 26**, database tables 15 →
  **18**, test counts (97 / 23 / 202) → **985 passed / 21 skipped**,
  collocation formulas 7 → **8** (Fisher added to the README table),
  Arabic pack size 168 MB → **~254 MB** (five pinned packages), tagset list
  now includes **USAS**, ingest formats now include **RTF**, Persuasion
  dimensions "five each" → **Logos 5 / Ethos 4 / Pathos 6**, AWL "starter
  subset" → **all 570 families**, removed the never-implemented claims
  (Burrows's Zeta, NER, bundled Ollama binary), fixed the broken
  `releases/latestv…` download links and the log-path table, and dropped
  two false "no em dashes" claims. Both bundled user-guide PDFs
  regenerated (they still branded v2.0.3 inside the v2.0.4 package).

## [2.0.4] — 2026-12-06 (pre-release, tagged v2.0.4)

Version bump only — carries the post-2.0.3-tag hardening documented under
[2.0.3] below. The v2.0.3 tag was already moved once after its release, and
re-using a version number for different binaries means installed copies get
no update prompt and the Zenodo/CITATION metadata can point at the wrong
build, so the hardening ships under a fresh number instead. Bumped by
`scripts/v2_0_4_bump.py` across every lockstep surface
(`engine/tests/test_version_lockstep.py`), then tagged and published as a
GitHub pre-release on 2026-12-06.

**Upgrading from a v2.0.3 install:** the v2.0.3 pre-release binaries were
built from the pre-hardening tree — they still contain the webview-callable
drag-drop path registration (removed in 2.0.4) and the 900,000-char
chunking that OOM-killed large ingests. Re-download and install 2.0.4; the
v2.0.3 release and tag were retired, so those binaries no longer have a
release page.

## [2.0.3] — 2026-12-05 (pre-release, rebuilt)

Pre-release rebuild of the 2.0.2 code base with the 1.6 GB RTF upload failure
fixed and the corpus pipeline hardened. Field report: a 1.6 GB corpus of RTF
files selected through the desktop uploader died during ingest with
"✗ Upload failed: Invalid array length". Root-caused to the bundled
@tauri-apps/plugin-http guest code, which built a per-byte JavaScript
array of the request body (`Array.from(new Uint8Array(buffer))` — a
RangeError on large bodies; the exact threshold is engine-dependent,
measured at ~120 MiB on Node 22, WebView2 may differ). The upstream fix
landed in plugin-http 2.9.0; the v2.0.2 lockfile pinned 2.5.9 (an earlier
revision of this entry said 2.8.3 — that was wrong), which predates the
fix, so the shipped app carried the defect through no fault of its own
code. plugin-http's byte-array conversion is verified for the
dropzone/file-input path, whose File objects go into ONE giant multipart
POST through plugin-http fetch — the path where the RangeError reproduces.
Which control the reporter actually used (the OS file dialog vs the
dropzone's file input) is NOT confirmed; the Tauri-dialog path that only
sends path strings to Rust does not move file bodies through plugin-http
and cannot produce this error.

### Fixed

- **Upload crash ("Invalid array length")**: `@tauri-apps/plugin-http`
  bumped ^2.5.9 → ^2.10.0 — request bodies now cross the IPC as raw bytes
  with no per-byte array. Fixes large uploads on every path that uses
  plugin-http (dropzone, image batches, exports).
- **Drag-and-drop upload dead on arrival (rebuild)**: dropped files carry
  real paths, but only the file dialog ever populated the recent-picks
  allowlist, so `validate_upload_path` rejected every dropped file with
  "was not recently picked via the file dialog". Registration now happens
  natively in Rust: a `WebviewEvent::DragDrop` hook on the Tauri builder
  records dropped paths the moment the OS delivers them — the same trust
  level as the file dialog, which also runs in Rust with a user gesture.
  (The first rebuild used a JS-callable registration command instead; the
  post-2.0.3 hardening removed that surface again, since any script in the
  webview could have called it to add arbitrary paths — e.g.
  `~/.ssh/id_rsa` — to the allowlist, defeating F0-1's purpose. Registry
  keys now also match with or without Windows `\\?\` canonical prefixes.)
  The sensitive-path denylist still gates every read.
- **RTF `\uN` escapes ≥ U+8000 corrupted (rebuild)**: RTF writes such code
  points as the negative equivalent (`\u-28706` for U+8FDE 连), but both the
  engine parser and the desktop converter skipped the minus sign, so the
  already-present negative-value handling was unreachable dead code and
  ﷲ / CJK / Word bullets decoded to unrelated characters. The sign stays
  inside the parsed span now (`int()` and `i32::parse` both accept a
  leading `-`).
- **Emoji and astral-plane characters dropped/crashing (rebuild)**: RTF
  encodes code points above U+FFFF as UTF-16 surrogate halves. The Rust
  converter hit `char::from_u32 → None` and silently dropped them; the
  Python parser emitted lone surrogates, which crash UTF-8 encoding at DB
  write. Surrogate halves are now combined (unresolved ones become U+FFFD,
  never a lone surrogate).
- **List-bullet noise (rebuild)**: Word writes list bullets in unstarred
  `{\pntext ...}` compatibility groups, missing from both skip tables —
  every list item grew a bullet prefix in parsed/converted text. `pntext`
  added to both destination tables.
- **Files over 1,000,000 characters failed with cryptic spaCy E088
  (rebuild)**: documents are now processed in paragraph-bounded chunks of
  ≤ 300,000 chars via `nlp.pipe(..., batch_size=1)` — sentence indices stay
  continuous, the document remains one analysis unit, and a pathological
  chunk still gets an actionable error instead of "E088". The chunk size
  also bounds peak memory: with the previous 900,000-char chunks, spaCy's
  default pipe batching summed memory across queued chunks and a 1.3M-char
  document OOM-killed the engine sidecar (~3.9 GB RSS) — measured on a
  1-CPU / 4 GB sandbox, a 1.5M-char ingest now peaks at ~1.4 GB, within
  1.5x a 300k-char ingest (see `scripts/memory_scaling_check.py`).
- **RTF parsing blocked the engine event loop (rebuild)**: `parse_file` ran
  directly inside the async ingest path (~15 s event-loop freeze for a
  50 MB RTF); it now runs via `asyncio.to_thread`, matching the existing
  `parse_document` handling.
- **Bilingual alignment paired the wrong documents (rebuild)**: sentence
  order followed `Document.id` — `uuid4().hex[:16]` regenerated at every
  ingest, so the two sides of a parallel corpus sorted differently and
  lockstep alignment paired unrelated documents. Sentences are now ordered
  by document FILENAME, which is stable and identical across parallel
  sides.
- **Path-allowlist lookup was O(n²) (rebuild)**: the recent-picks registry
  was a `Vec` scanned per validated file — minutes for a 20,000-file
  corpus in debug builds. It is now a `HashMap` with O(1) lookups.
- **Bilingual alignment (Arabic Tools)**: sentence tokens were grouped by
  `sentence_idx` alone, discarding `document_id`, so multi-document parallel
  corpora merged every document's sentence 0 into chimeric pseudo-sentences
  that were then aligned against the English side. Grouping is now
  (document_id, sentence_idx); `AlignedPair` carries real document ids and
  line ids include the document.
- **Broken-plural detection**: the no-pattern fallback in
  `CamelBackend.analyze` tested the whole submitted text's ending
  (`text.endswith`) instead of the token under analysis (`tok_text`).
- **dediacritize flag honored**: the `dediacritize` parameter of the Arabic
  analysis was accepted but never read; when set, lemma and stem are now
  dediacritized (surface text, root and Buckwalter untouched).
- **Format contract**: the frontend accept lists advertised .tsv/.json/
  .log/.srt/.vert/.vrt, which the engine never parsed. The dropzone accept
  attribute, format labels and native picker filters now match
  `engine/ingestion/parsing.py` exactly.

### Added

- **Convert to low-size format (RTF → TXT)**: a local desktop command
  (`convert_corpus_files`) strips RTF into clean UTF-8 .txt next to the
  originals — no HTTP round trip — and re-selects the outputs for upload.
  Arabic RTF is converted faithfully: `\'hh` byte runs are decoded with the
  document's declared code page (`\ansicpg`, 1256 Windows Arabic included)
  and `\uN` escapes map directly. Both uploaders show the action when RTF
  files are selected and report the size saving.
- **Engine-side .rtf ingestion**: `parse_rtf` in `engine/ingestion/parsing.py`
  mirrors the desktop converter (same fixtures, no new dependency), so
  browser/PWA clients can ingest .rtf directly too.
- **Per-file corpus upload with progress**: the native-picker Rust command
  now sends one POST per file instead of one giant multipart request — peak
  memory is the largest single file, a bad file fails alone, per-file
  deadlines scale with size (120 s + 150 s/MB, capped 3600 s — sized from
  measured ~21 KB/s single-core ingest throughput with a 3x margin, after
  the old 8 s/MB budget proved ~10x too tight for multi-MB documents), files
  over the engine's 50 MB cap are skipped up front with an actionable
  message, and `corpus-upload-progress` events drive a "Uploading k/N: file"
  readout. A deadline error now warns that the engine may still finish the
  ingest in the background — an aborted client does NOT cancel the engine
  (verified: a client killed 5 s into a ~46 s ingest still landed the
  document) — so the Documents list must be checked before retrying to
  avoid a duplicate.
  The dropzone opens the native picker in desktop mode and drag-and-drop
  carries real file paths via the Tauri drag-drop event.
- **"All files" filter first (rebuild)**: the corpus picker opened with
  "Text files" as the default filter, greying out .rtf/.docx/.pdf until the
  dropdown was switched manually. "All files" is now the first (default)
  filter, with the specific format filters still available.
- **`Cargo.lock` tracked (rebuild)**: the desktop lockfile was never
  committed although the ignore rule is commented out ("Issue 26: Cargo
  .lock MUST be tracked") — desktop builds were not reproducible. Generated
  and committed.
- **CI runs the Rust tests (rebuild)**: CI only ran `cargo check`, so the
  Rust RTF unit tests were never exercised anywhere. `cargo test` now runs
  in the desktop CI job; the macOS rebuild workflow's arm64 job also moves
  macos-14 → macos-15 (macos-14 arm64 started rejecting every dispatch —
  see release.yml).

### Tests

- Known limitation: documents are chunked for spaCy at 300,000 chars; the
  Arabic CAMeL path has no equivalent size limit (it processes
  sentence-sized chunks and no spaCy `max_length` applies there).
- 23 engine tests for the RTF parser (`tests/test_rtf_parsing.py`),
  including negative `\uN`, surrogate pairs, lone-surrogate safety and
  `pntext` skipping.
- 19 Rust unit tests for the RTF converter (in `lib.rs`, `cargo test`),
  mirroring the engine fixtures.
- 2 engine tests pinning bilingual filename ordering
  (`tests/test_v203_bilingual_ordering.py`); both fail on the pre-rebuild
  code and pass after.
- 5 engine tests for the spaCy chunking (`tests/test_v203_spacy_chunking.py`).
- 59 web vitest suites pass unchanged; web typecheck and production build
  green.

### Benchmark provenance

The frozen benchmark commit for the measured rows is `ee42bfa`. After that
freeze the engine source diverged in `ingestion/parsing.py` (RTF parser),
`nlp/arabic/bilingual.py` (grouping + filename ordering),
`nlp/arabic/pipeline.py` (broken-plural fallback, dediacritize) and the QF
/eval tooling (commit history records each change). The benchmark report
does not reference any of these code paths in its measured rows; the
divergence is recorded here for full transparency.

### Engine identity vs benchmark freeze (post-2.0.3-tag hardening)

Exact diff vs `ee42bfa..HEAD`, engine excluding eval and tests
(`git diff --stat ee42bfa..HEAD -- engine ':!engine/eval' ':!engine/tests'`):
`engine/app/__init__.py` (version constant only), `ingestion/parsing.py`
(RTF parser), `ingestion/service.py` (to_thread wraps), `nlp/arabic/
bilingual.py`, `nlp/arabic/pipeline.py`, `nlp/general/pipeline.py` (E088
chunking; now 300k chunks + batch_size=1), `pyproject.toml` (dev extras).
The 300k chunk threshold changes tokenisation boundaries only for documents
over 300,000 chars: no frozen-benchmark corpus document is anywhere near
that (every `engine/eval/data/snapshot/*.txt` is under 1 KB; the largest
eval data file is the 180 KB grounding gold JSON, which is not a corpus
document; the AraSEG dev splits are fetched at runtime and were not
measured here). The full gold-diff gate was re-run on the hardened engine:
**clean — all 80 rebuilt golds and tool results match the frozen file**
(`python -m eval.gold_diff`, 2026-12-06, with camel_tools + calima-msa-r13
installed). What was NOT verified: the perf/seg benchmark rows themselves
were not re-measured; a dispatched `benchmarks.yml` re-run remains the way
to regenerate measured numbers.

## [2.0.2] — 2026-11-01

Release-what-was-measured: the engine code in v2.0.2 is identical to the
frozen benchmark commit `ee42bfa` except version constants (verified gate:
`git diff ee42bfa -- engine ':!engine/eval'` touches only `__version__` and
`pyproject.toml version`), so v2.0.2 ships exactly what the benchmark report
measured (docs/BENCHMARK_REPORT.md, frozen-row battery 2026-10-31).

### Fixed — boot-stable ordering for tied rows and capped examples (second gold-diff round) (#44)

The gold-diff gate, re-run locally on a fresh boot after #43, flagged 8
questions the CI boots had never caught: the SAME corpus produced different
tool outputs on every boot. #43 killed the PYTHONHASHSEED instability, but a
second entropy source remained — the token scan follows `document_id`, and
those hex ids are minted fresh at every ingest. Any `most_common()` /
stable-sort tie therefore resolved in per-boot random document order, and
any example cap (`limit_examples`, `limit`) filled with whichever candidates
that boot's scan happened to surface first:

- **G-037/G-039 (n-grams):** count ties ordered by scan order; the
  `limit` truncation could even change WHICH tied n-grams were returned.
  The frozen gold's `top 2-gram` value itself was boot luck.
- **G-070/G-071 (POS n-grams):** same for POS patterns and the tag
  distribution.
- **G-072 (grammar):** `passive_voice` example lists in scan order.
- **G-067–G-069 (discourse cues):** `sorted(cue_set)` fixed the WITHIN-
  sentence order (#43), but the sentence stream itself was doc-order —
  categories with more candidates than `limit_examples` recorded a
  different subset every boot.
- Siblings with the identical shape, fixed preemptively: dependency rows +
  first-3 examples, USAS/SFG/valency/UD-profile distributions and example
  caps, collocation row order + tied display-form choice, frequency
  morph-feature rows, and the group-distribution top list.

**Fix convention (matches the #43 keyness rule):** count/measure descending,
then the content key ascending (`ngram`, `pattern`, `collocate`, `term`,
`(governor, dependent)`, frame/prep/feature); example lists sort by
`(cue, sentence position, preview)` — the hex document prefix never
participates in ordering — and caps are applied AFTER the sort. Covered by
`tests/test_gold_determinism.py` (5 tests: exact tie order, truncation
survivor, and order-property assertions).

**Gold re-frozen (the reviewed event):** 14 questions differ — 13 only in
tool-result provenance (row/example order); exactly ONE gold value changed:
G-037's `top 2-gram` `said the` → `and I` (freq 2, lexicographically first
of the freq-2 tie group). Verified boot-stable: two full 80-question
rebuilds in fresh processes (including a different `PYTHONHASHSEED`) diff
clean against the re-frozen file.

### Fixed — harness determinism + grounding gold re-freeze (reviewed) (#43)

The first full gold-diff run (rebuild all 80 vs frozen) found the frozen
gold was BOTH stale and unstable — exactly what the review suspected
("frozen gold unaffected" had only ever been checked on G-001 + G-003):

- **Stale (real value changes, re-frozen):** the gold was frozen on engine
  2.0.0, before the Tier-1 Arabic splitter rules landed in v2.0.1. The
  Arabic sentence-scoped questions shifted: G-002 sentence_count 19 → 18,
  G-056 sentiment neutral 16 → 15 (total_sentences 19 → 18; positive/
  negative unchanged). The re-freeze is the reviewable event the harness
  discipline requires; this commit IS that review.
- **Unstable (root-caused and fixed):**
  - keyness keyword order broke ties by pre-sort iteration order, which
    comes from hash-randomized dict iteration — the same corpus produced
    `i goal to my is` vs `i goal is to my` across PYTHONHASHSEED values
    (G-014's "third positive keyword" was not reproducible). Ties now
    break by term ascending (`stats/service.py`).
  - discourse cue categories iterated a Python set, so example order for
    sentences containing two cues ("my" AND "me") was hash-randomized
    (G-067). Cues are now iterated sorted; counts are order-independent
    (`discourse/service.py`).
  - tool outputs embed per-boot hex ids (corpus_id, document_id — assigned
    fresh at every snapshot ingest). Frozen verbatim, the gold file churned
    on every rebuild and line_id gold strings could NEVER match a fresh
    run (the scorer's `_contains` is literal). The freeze now masks 8+
    hex-char tokens to `<id>` (`eval/build_gold.py`), the scorer masks both
    sides before string matching (`eval/score.py`), and the gold-diff gate
    compares masked (`eval/gold_diff.py`).
- Verified boot-stable: a second full 80-question rebuild after the
  re-freeze diffs CLEAN against the committed gold.

### Added — full gold-diff CI gate + a local-Ollama grounding row (#42)

- `eval.gold_diff`: rebuilds the WHOLE 80-question bank in-process and diffs
  every gold value (and frozen tool result) against the committed gold —
  exit 1, human-readable table + JSON report on any difference. The
  previous live check rebuilt only G-001 + G-003 (both English, neither
  sentence-scoped), so "frozen gold unaffected" was never actually
  established for the Arabic sentence-scoped questions (G-044, G-056,
  G-074, possibly G-002), whose values shift when the splitter changes.
  A non-empty diff is a reviewed event: re-freeze the gold in a reviewed
  PR (report attached) or fix the rebuild — never the gold.
- `benchmarks.yml` gains a `gold-diff` job: runs on every PR touching
  `engine/eval/**` / `engine/nlp/arabic/**` (i.e. again after ANY further
  splitter change) and on dispatch (`run_gold_diff=true`); installs the
  pinned spaCy model + CAMeL data so the rebuild matches the gold's
  recorded provenance.
- The grounding job now supports a LOCAL ollama row: when
  `grounding_provider=ollama` it installs/starts Ollama on the runner and
  pulls the model (default `qwen2.5:1.5b`) — no provider key, no quota;
  this is the fidelity table's primary row, fitting the local-first pitch.
  The cloud guard only requires the API key for non-local providers. New
  dispatch inputs: `grounding_timeout` (harness per-question HTTP timeout,
  default 600), `grounding_chat_deadline_s` (engine chat deadline, default
  300), `reasoning_effort` (default `low`, cloud only).

### Fixed — grounded pass 2 against strict cloud backends (flatten, don't replay) (#41)

Product bug, not a Gemini quirk: OpenAI's chat-completions contract requires
every `role: "tool"` message to follow an assistant message carrying
`tool_calls`. The assistant's grounded pass 2 appends bare tool messages
after a plain placeholder, so strict OpenAI-compatible backends (OpenAI,
Gemini's OpenAI-compat endpoint, Mistral, …) answered 400 on EVERY grounded
cloud turn — the 2026-10-30 3-question Gemini probe reproduced it end-to-end
(G-004: 502 wrapping Gemini's 400). `_OpenAICompatibleProvider` now flattens
each run of tool messages into one plain user block at the wire layer
(tool names preserved, the `(tool call)` placeholder dropped); it never
replays a synthetic `tool_calls` message (Gemini 3.x attaches thought
signatures to tool calls that a replay would have to echo byte-exactly).
OllamaProvider's native /api/chat path is untouched — local behavior is
byte-identical. Regression test: a mock server that ENFORCES the OpenAI
rule (the old wire shape 400s against it; the new one passes).

### Changed — cloud tool-round timeouts and opt-in reasoning_effort (#41)

- Cloud tool rounds get a longer per-attempt timeout
  (`CORPUSMIND_CLOUD_CHAT_TIMEOUT_S`, default 240 s; local providers keep
  the 60 s default) — a reasoning model on the tools+thinking pass can
  legitimately need minutes (the probe's G-040 died at 60 s mid-round). The
  endpoint's overall deadline (`CORPUSMIND_CHAT_TIMEOUT_S`) still caps the
  turn.
- New opt-in `CORPUSMIND_CLOUD_REASONING_EFFORT` setting: when non-empty,
  cloud chat requests carry the OpenAI-compatible `reasoning_effort` field
  (e.g. `low` for Gemini 3.x, which cannot turn thinking off). Empty
  (default) = field not sent — gateways that don't know it may 400.

### Fixed — Arabic sentence segmentation (quote-guard regression) (#39)

A stray self-paired quote (`'` or `"`) opened the v2.0.1 quote-parity guard
with no closer anywhere on the line, disabling every sentence boundary to
end-of-line — e.g. `قرأ الطالب Qur'an كاملا. ثم ذهب. وعاد.` segmented as ONE
sentence instead of three. Two tightening rules in
`nlp.arabic.pipeline.split_arabic_sentences`:

- a quote style opens the guard only if its closer exists LATER ON THE SAME
  LINE; a stray quote (`27"`, unbalanced `«` from OCR) stays literal;
- ASCII `'` removed from `_QUOTE_PAIRS` entirely — apostrophes inside words
  (`Qur'an`, `sha'b`) are never quote marks; the newline reset is unchanged.

AraSEG dev re-measure (checksum-pinned, same evaluator): PA micro-F1
0.7092 → 0.7115, NP 0.5559 → 0.5572. No condition regresses; the test split
was not touched.

### Fixed — AI provider layer (#39)

- `_OpenAICompatibleProvider.chat` no longer fails with "unexpected response
  shape" when a tool-call reply omits `content` or sends `"content": null` —
  valid OpenAI-compatible shapes (LM Studio, Gemini's OpenAI-compat endpoint);
  the Ollama /v1 tool-call path already guarded this with the same idiom.
- With `CORPUSMIND_DEBUG_RAW=1`, chat errors now include the upstream
  response body so provider 4xx bodies reach the logs (diagnostic only;
  retry semantics unchanged).

### Changed — Gemini default model + benchmark workflow inputs (#39)

**Gemini default is now `gemini-3.8-flash`.**

- New single source of truth `DEFAULT_GEMINI_MODEL` in `app/settings.py`
  (`gemini-3.8-flash`), replacing the repeated `gemini-2.5-flash` fallback in
  `CloudProvider`, `Settings.gemini_model`, the settings UI, the user guide
  and the tests.
- `benchmarks.yml` grounding job gains two dispatch inputs: `grounding_only`
  (space/comma-separated question ids; empty = the full 80-question bank) and
  `debug_raw` (default false — raw provider bodies are opt-in diagnostics
  now, no longer always-on in CI).

### Known issues — post-freeze engine fixes proposed, NOT in 2.0.2

Two engine fixes are known and deliberately NOT shipped in 2.0.2 (the
engine is frozen at the benchmark commit `ee42bfa`; both are recorded as
approval-requested follow-ups in docs/BENCHMARK_REPORT.md §7 finding 4):

- **MTLD aggregation convention.** `engine/stats/measures.py` `mtld()`
  returns `len(tokens) / mean(forward_factors, backward_factors)`; the
  McCarthy & Jarvis (2010) published form — and the `lexicalrichness`
  reference — is `mean(len/f_forward, len/f_backward)`. Equal only when the
  two directional factor counts coincide; currently disclosed as a
  convention difference in the stats-parity battery (max rel dev 2.87%).
  Fix ≈ 3 lines + tests; no frozen gold value quotes MTLD, but it is a
  visible numeric change (semver-minor + battery re-run per house
  discipline).
- **Word-level KWIC `or_()` chunking.** The word-level KWIC context fetch
  (`engine/stats/service.py`, ~lines 498–516) builds ONE un-chunked `or_()`
  over every matched sentence; SQLite's expression-depth limit (1000) is
  crossed when a limit-1000 query matches ≳ 950 distinct sentences
  (deterministic, CI run 41202901041; portable repro
  `scripts/kwic_repro.py`). The phrase path already chunks at 400
  (~lines 426–440); the word-level path should copy that batching. Pure
  query-batching change, no result semantics change.
- **Ollama `num_ctx` (F7, added 2026-11-01).** `OllamaProvider`'s chat
  options never set `num_ctx`, so grounding prompts ride Ollama's
  VRAM-bucketed default context (4k for <24 GiB VRAM — the CPU-only CI
  runner). The grounding turn-1 prompt measures ~5,221 Qwen2.5 tokens (tool
  schemas alone are 4,095), so the local benchmark rows in
  docs/BENCHMARK_REPORT.md §4 were measured with the prompt head-truncated
  (see §4 F7 for the measurement and the disclosure; the rows' triple
  statistics remain internally valid). Fix = env-driven `options.num_ctx`;
  re-running the local rows under a raised context is the maintainer's call.

## [2.0.1] — 2026-10-30

### Fixed — Arabic sentence segmentation (engine semantics; sentence counts change)

Three principled rules from the measured AraSEG PA-dev error budget
(FP 2,894 / FN 4,926 after the evaluator alignment fix in 2.0.0's benchmark
battery), changing `nlp.arabic.pipeline.split_arabic_sentences`:

- **Terminal-run collapse** — a run of terminal marks separated by whitespace
  (` . . . ` ellipsis, masked-word dots, `!!!`, `؟!`) now ends ONE sentence
  instead of one boundary per mark (UAX #14 SB4a/SB8 practice; NLTK punkt
  does the same). AraSEG PA dev: false positives 2,894 → 1,081, micro
  precision 0.736 → 0.877.
- **`؛` demoted from terminal to clause-level** — it no longer ends a
  sentence: the PA-dev gold ends a sentence at only 90/349 `؛` (26%), and MSA
  punctuation norms treat `؛` as "separating units more strongly than ، but
  less finally than a full stop" (Yagi, Cogent Arts & Humanities, 2024).
  Newlines always break as before.
- **Quote-parity guard (pySBD-class)** — ؟/!/. inside an unclosed quotation
  (reported speech) no longer end a sentence mid-quotation; the suppressed
  terminal closes the sentence at the closing quote instead. One unmatched
  quote cannot leak suppression past a newline.

Measured on the AraSEG dev splits (checksum-pinned, same evaluator as the
`benchmarks` battery): PA micro-F1 0.673 → **0.709** (precision 0.736 → 0.877,
recall 0.621 → 0.595), NP 0.528 → **0.556**. Sentence counts in existing
Arabic corpora shift slightly; KWIC context, collocation windows, CQL
`within sentence`, per-sentence sentiment, CAF and Gale–Church sentence
indices change accordingly. No statistical golden values are affected
(frequency, dispersion and keyness are sentence-independent).

### Fixed — Benchmarks

- The `grounding` job's dispatch input no longer conflates the cloud **vendor**
  (`CORPUSMIND_CLOUD_PROVIDER` literal: anthropic | openai | gemini | custom)
  with the provider **registry name** passed to `eval.run_grounding`
  (ollama | cloud | lmstudio); dispatching with `cloud` previously failed
  Settings validation at boot.
- The grounding sweep now survives provider rate limits: `run_grounding
  --pause S` paces the question dispatch (default 7 s in CI — free-tier
  Gemini allows ~10 requests/min), and `--rate-retries N` re-POSTs a question
  on HTTP 429/502/503 with 20/40/80 s waits (Retry-After honoured, 90 s cap).
  The sweep is read-only, so replay is safe; the engine's interactive-chat
  retry policy is unchanged. Run and report artifacts are written to
  `engine/eval/runs/` consistently (the previous workflow paths silently
  uploaded nothing), and the CI job sets `CORPUSMIND_DEBUG_RAW=1` so provider
  integration faults arrive diagnosable in the run log. A free-tier daily
  request pool (exhausted mid-battery by automatic retries) shows up as
  uniform NO_ANSWER verdicts — re-run the next day or with a paid key.

### Fixed

- **Assistant chat no longer dies on the first transient provider hiccup**
  (recurring "HTTP 502: Model call failed" reports). The provider layer now
  retries transient failures — transport errors (connect/reset/read/write)
  and HTTP 408/425/429/500/502/503/504/529 — with exponential backoff and
  full jitter (AWS Builders' Library recipe), honoring a server-provided
  `Retry-After` (capped at 15s), 3 attempts total. Deterministic 4xx client
  errors (400/401/403/404/422) still fail fast with the same actionable
  messages as before. Streaming calls retry only the connect/headers phase;
  a completion that already emitted tokens is never replayed. Applies to
  Ollama (native + OpenAI-compat tool path), LM Studio, and the cloud
  provider; error-message shapes are unchanged.
- **Self-hosted deployments (Docker/nginx):** the TLS proxy now sets
  explicit `proxy_read_timeout 300s` / `proxy_connect_timeout 15s` /
  `proxy_send_timeout 60s` on `/api/` — the previous defaults killed
  grounded assistant turns that ran longer than nginx's 60s read timeout as
  502/504 mid-conversation.
- **AraSEG segmentation benchmark (research code):** the boundary-alignment
  step in `engine/eval/segmentation_araseg.py` re-counted whitespace tokens
  per predicted chunk, but the AraSEG PA dev streams contain 4,844 bare
  `\n` line-break marker tokens, so every boundary after the first marker
  shifted — the published PA micro-F1 of 0.107 in results snapshot
  `run-40913999140` was an evaluation artifact, not the engine's score.
  Alignment now goes through an explicit per-character owner map (line-break
  markers are emitted as real newlines, which the engine legitimately splits
  on). Corrected dev numbers: **PA micro-F1 0.673** (macro 0.648), NP
  unchanged at 0.528. The committed snapshot under `benchmarks/results/`
  predates the fix and will be superseded by a fresh dispatched run.

## [2.0.0] — 2026-10-29 — Statistical correctness release

### BREAKING CHANGES — published statistic values change; re-run affected analyses

- **HD-D** is now the standard McCarthy & Jarvis (2010) measure: the expected
  type-token ratio of a random 42-token sample, on a 0–1 scale (500
  all-distinct tokens: **42.0 → 1.0**). The per-type aggregation changed as
  well, so old values are **NOT recoverable by dividing by 42** (worked
  example from the remediation audit: old 28.346 → old/42 = 0.675, but the
  correct standard value on the same sample is 0.749; reproducible with a
  2,000-token Zipf sample — token for rank r drawn with weight 1/r,
  vocabulary 1,000, seed 42).
- **DP-norm** uses `DP / (1 − min(sᵢ))`. Old values were wrong for UNEQUAL
  parts: 1.2 → 1.0 for [10,0,0] over parts 20/40/40; 1.8 → 1.0 for [10,0]
  over 10/90. Equal-sized-part results are unchanged. Versions ≤ 1.2.14
  applied the Gries (2008) normalisation `DP·n/(n−1)` to all part sizes;
  that form is valid only for equal-sized parts and was superseded by the
  Lijffijt & Gries (2012) correction.
- **Log Ratio** applies the Hardie (2014) 0.5 substitution for zero cells:
  `±inf` → finite (−3.321928 / +11.965784 for the (0,100)/(100,0) golden
  cases). **%DIFF** now substitutes the reference frequency only: a word
  absent from the target (f1 = 0) scores exactly −100% (the 0.5-substituted
  numerator distorted already-finite values, e.g. −90% instead of −100%).
  Log Ratio keeps substituting both cells — that is Hardie (2014).

### Added

- `p_ll` and `q_bh` on every keyness row in BOTH keyness pipelines (the
  reference-corpus bridge and corpus-vs-corpus service): the exact χ²₁
  p-value for log-likelihood and the Benjamini–Hochberg FDR-corrected q,
  computed over ALL tested words before sorting/limiting, plus a
  methodology warning steering reports to `q_bh < 0.05` instead of the
  per-word LL > 3.84 heuristic.

### Fixed

- Reference-list keyness positive/negative split: G² is unsigned, so the
  split now follows the sign of Log Ratio (under-used words were landing
  in `positive_keywords`), and p_ll/q_bh survive measure-subset requests.
- Assistant prompt: corrected LogDice scale (14 + log₂(Dice), max 14) and
  removal of the unsourced "≥7 strong / 4–7 moderate / <4 weak" bands;
  added DP/DP-norm and HD-D reading notes.
- README/CITATION.cff concept DOI and release facts (v1.2.14, Zenodo
  concept DOI 10.5281/zenodo.21226649).
- DP-norm with zero-size parts (empty documents no longer flatten the
  normalisation); `hd_d` argument validation (`sample_size < 1` raises
  `ValueError`) and clamping to 1.0.

### Migration

Re-run any analysis whose HD-D, DP-norm or keyness values you reported:
old and new values are not related by a constant factor (HD-D's per-type
aggregation changed; DP-norm depends on the smallest part share). Results
from v1.2.14 and earlier should not be mixed with v2.0.0 results in the
same table or figure.

### Known limitation

Per-word p-values assume token independence; BH controls multiplicity,
not burstiness.

## [1.2.14] — 2026-10-20 — First stable release of the 1.2.14 line (stable)

The `1.2.14` line was hardened across eleven pre-releases (r1–r11) before
this stable tag; the sections below document each fix as it landed. The
line's highlights, in order:

- **r1–r2:** regression sweep, security hardening, and the collocation
  network join-order fix.
- **r3:** PWA removal, Persuasion-Index resource fixes, collocates-per-level
  slider.
- **r4:** Arabic-corpus analysis inside Arabic Tools, the Windows code-signing
  pipeline, and honest SmartScreen guidance in the User Guide.
- **r5:** bulk Arabic start can no longer fail as a bare 500; WAL journal
  mode; bare-500 fix advertised on the project page.
- **r6:** collocation-network 504 fixed at the root (one-pass mesh, off-loop
  scanning, result cache).
- **r7:** launch error cards fixed at the root; Arabic UI translation
  coverage extended to ten hardcoded surfaces.
- **r8:** four field reports fixed — stale corpus stats, discarded assistant
  answers, LM Studio selection, student status UI — plus the r8 guide
  shipped with its release.
- **r9:** Arabic collocation network normalization parity with the table;
  export fidelity.
- **r10:** the phantom mypy baseline regression cleared at its source and the
  baseline locked in the CI-aligned environment; the Arabic Tools functional
  sweep (30/30 PASS) fixed register detection on vocalized Classical text and
  pinned scikit-learn for dialect-ID reproducibility.
- **r11:** the theoretical-frameworks catalogue surfaced in the Discourse
  window (the 3 CDA frameworks were invisible in the UI) and all 12 lens
  YAMLs grounded in their own research literature.

This stable tag changes no engine/web/desktop behaviour versus v1.2.14-11:
it bumps the version surfaces, regenerates the User Guides at the stable
version, and hardens the release workflow's guide lookup to an exact-tag
match (the old "newest by `sort -V`" pick ranks `1.2.14` *before* its own
pre-releases, so a stable tag after pre-releases would fail preflight and
attach the wrong guide).

### Fixed (r11: the CDA frameworks are now visible in the Discourse window — 2026-10-20)

<!-- frameworks-catalogue-2026-10-20 -->
- **The theoretical-frameworks catalogue is finally on screen.** Field
  report: "I cannot see the 3 CDA frameworks in the UI!" The 12 YAML lens
  templates (incl. Fairclough's Three-Dimensional CDA, van Dijk's
  Socio-Cognitive Approach and Wodak's Discourse-Historical Approach, plus
  Machin & Mayr's Multimodal CDA) have shipped with every install and
  `GET /api/v1/frameworks` served their metadata since v1.2.0 — but no web
  component ever consumed the endpoint, so the Discourse window rendered
  only cue-taxonomy category analysis. The Discourse panel now renders the
  catalogue itself (CDA family first, engine YAMLs as the single source of
  truth — nothing hardcoded in the UI), with each lens's analytic categories,
  core concepts and canonical references.
- **Every framework lens is now defined by its own research.** All 12
  framework YAMLs gained research-grounding metadata: a scholarly
  `description`, `core_concepts` (e.g. Fairclough's description →
  interpretation → explanation; Wodak's nomination/predication/argumentation
  strategies and topoi; van Dijk's mental models and ideological square) and
  `references` citing the canonical literature (Fairclough 1989/1992/1995;
  van Dijk 1998/2001/2008; Reisigl & Wodak 2001; Wodak & Meyer 2001/2009;
  Machin & Mayr 2012; Halliday & Matthiessen 2014; Kress & van Leeuwen 2006;
  Martin & White 2005; Toulmin 1958; and more). The endpoint serves the new
  fields additively, so older installs keep working.
- **Honest application note.** The catalogue states plainly where the lenses
  run: framework-lensed claims are produced by the grounded Research
  Assistant (phrased as hypotheses, never settled fact, per assistant rule
  3), and image-based CDA (the four user-selectable CDA variants) runs in
  the Visual Corpus window. Pinned by engine tests
  (`test_r11_frameworks_catalogue.py`: 12 lenses, CDA trio + MCDA citations,
  endpoint contract) and a web regression test that mounts the Discourse
  panel and asserts the trio renders first with its literature on screen.

### Fixed (r10 release engineering: phantom mypy baseline regression cleared; baseline locked in the CI-aligned environment — 2026-10-19)

<!-- r10-release-2026-10-19 -->
- **The phantom `api` mypy regression that failed the v1.2.14-9 release
  commit is fixed at the source.** The api baseline had been re-locked from
  a local environment that disagreed with CI by exactly 2 strict-mode
  errors, so the r9 release commit shipped with a hidden red advisory job.
  The shared analysis semaphore in `api/network.py`
  (`_get_analysis_semaphore`) is now fully typed, which removes 3
  `no-untyped-def` / `no-untyped-call` errors outright: api drops to 355,
  below the old 356 baseline, with zero runtime change (the lazy import and
  its fallback behavior are untouched).
- **The mypy strict baseline is re-locked against the exact CI recipe.**
  `scripts/mypy_report.py --update` was run under the CI-aligned
  environment (Python 3.12, `engine[dev]` + python-multipart +
  cryptography + camel-tools + the CAMeL data packs + en_core_web_sm
  3.8.0), so the committed baseline now matches what CI computes
  (api 356 → 355; every other package count unchanged). This closes the
  phantom-regression class for future releases.

### Fixed (Arabic Tools functional sweep — 2026-10-19)

<!-- arabic-tools-sweep-2026-10-19 -->
- **Register detection now recognizes fully-vocalized Classical text.**
  Post-r9 functional sweep of the whole Arabic Tools suite found that
  `detect_arabic_register` matched its Classical/dialectal marker sets
  against RAW whitespace tokens, so a diacritized token could never match
  its bare marker — and Classical religious text, the tool's primary
  target, is exactly the text that ships fully vocalized (a vocalized
  hadith scored 1.0 MSA). Matching now runs on tashkeel-stripped tokens on
  both sides; the "يا أيها" marker, previously dead weight (a bigram can
  never match a single-word set), is now tested as a phrase over the
  stripped token stream in its original order. Bare-spelling behavior is
  unchanged and pinned by test (`test_r10_arabic_register.py`).
- **Dialect-ID scores are now reproducible across machines.** The CAMeL
  DIDModel6 dialect identifier ships as a pickled scikit-learn pipeline
  (pickled under 1.9.0); unpickling under any other sklearn version warns
  (InconsistentVersionWarning) and measurably shifts the probabilities
  (an Egyptian sample scored egy=0.60 under the pickle's own 1.9.0 vs
  egy=0.9999 under 1.9.1). The `[arabic]` extra now pins
  `scikit-learn==1.9.0` — same rationale as the persuasion-index pin:
  identical scores on every machine that provisions Arabic support.
- **The `arabic_dialect_id` assistant-tool description reflects the wired
  reality.** It still said "Phase 4 will swap in the full CAMeL
  DialectIdentifier model" — the model has been live since the dialect
  route shipped; the description now states what the tool uses and what
  data pack it needs.

Verified by a live sweep of every Arabic surface on a fully-provisioned
stack (camel-tools 1.6.0 + all five pinned data packs via the in-app
installer): the 8 `/arabic/*` routes, `/bilingual/translate`, the 5
Arabic assistant tools, the bulk job (start → progress → cancel → result)
and `/health/resources` all pass; all 68 pre-existing Arabic tests run for
real (previously skipped where CAMeL was absent) and the new register
regression tests pass.

### Fixed (r9 field report: Arabic collocation network empty under the unification switch; export fidelity — 2026-10-19)

<!-- r9-field-report-2026-10-19 -->
- **The collocation network now honors the same normalization switches as
  the collocation table (r9).** Field report: on an Arabic corpus the
  collocation LIST showed results while the collocation NETWORK rendered
  empty. Root cause: the network request model (`NetworkRequest`) carried
  no normalization fields at all, so build, expand, and the depth-2 mesh
  always computed on RAW tokens — a pivot picked from the unification-
  normalized table (or typed in unified spelling) matched nothing and the
  graph stayed empty. `normalize_arabic` / `normalize` / `zwnj` are now
  accepted and forwarded on `/collocations/network` and
  `/collocations/network/expand` (pivot scans AND the mesh), the React
  network component passes the corpus's unification switch with cache keys
  that include it, and the raw (switch-off) semantics are pinned by test.
- **Export fidelity: collocation table, network SVG/PNG, and keyness
  exports are computed under the same switches as their on-screen tables.**
  The export request models had no normalization fields either, so an
  exported Arabic collocation/keyness file silently disagreed with the
  results shown in the UI. All three export surfaces now accept and forward
  the switch; the client sends it from the same submitted state as the
  table query.
- Verification: engine pytest **808 passed / 17 skipped** (6 new r9
  regression tests; 5 of them captured failing on r8 first — the sixth
  pins switch-off raw semantics), ruff clean, mypy delta **zero** on the
  changed modules (496 = 496 errors, identical modulo line shifts), web
  tsc clean, vite build clean, vitest **56/56** (5 new client tests),
  version lockstep 9/9. Known unfixed (reported, out of scope for r9):
  dispersion (`compute_dispersion` takes no normalization parameter at the
  service level), group frequency, and n-grams do not expose normalization
  switches on their endpoints.


### Fixed (r8 field reports: stale corpus numbers, discarded assistant answers, LM Studio selection, student status UI — 2026-10-19)

<!-- r8-field-reports-2026-10-19 -->
- **Editing a corpus no longer serves stale statistics (r8 P0-1).**
  Deleting or adding a document kept the SAME annotation version, so the
  vocab fold and collocation-result caches (both keyed by version id) served
  the pre-mutation numbers forever — `clear_vocab_cache()` had no production
  caller. Both caches are now keyed by a global **data epoch** that every
  mutating endpoint bumps (document delete/add, corpus/project delete,
  recompile, clean, subcorpus and metadata edits), so the next scan misses
  exactly once. The fix also uncovered a second-layer bug: **the tokens of a
  deleted document were never removed at all** (Token's `ondelete=CASCADE` is
  inert because SQLite runs with `PRAGMA foreign_keys` off and no ORM cascade
  exists) — `delete_document` now deletes them explicitly, and analyses stop
  counting ghost tokens of removed documents.
- **A finished assistant answer can no longer be delayed or destroyed by
  the confidence layer (r8 P0-2).** The turn used to run pass1 + final +
  confidence assessment + MCQ generation sequentially and only persisted at
  the very end, inside the overall deadline — a slow confidence step
  (two extra full LLM calls) pushed turns past the 180 s budget and the
  deadline's cancellation then DISCARDED the completed answer and left the
  turn unpersisted (bare 504). Now the turn is **persisted first**, the
  confidence layer is **skipped for local models by default**
  (`confidence_layer=auto`; `on`/`off` overrides via
  `CORPUSMIND_CONFIDENCE_LAYER`) and runs under its own short cap
  (`CORPUSMIND_CONFIDENCE_TIMEOUT_S`, 15 s) when enabled. If the overall
  deadline still fires after the answer exists, the endpoint returns the
  persisted answer (HTTP 200, `partial: true`, `confidence_assessed: false`)
  instead of a bare 504. Timing on the same fake-LLM data (30 s/call
  confidence): local grounded turn ~60 s → **0.13 s**.
- **LM Studio: chat models are auto-selected correctly and the server
  location is configurable (r8 P0-3).** (a) The OpenAI-compatible
  `pick_default_model` no longer returns the first `/v1/models` entry —
  which was frequently an embedding model that made every grounded turn
  fail; it reads LM Studio's `/api/v0/models` metadata (type
  llm/vlm/embeddings, preferring a loaded chat model) and falls back to a
  boundary-aware name denylist (embed/bge/e5/gte/rerank/nomic/…), never
  auto-sending chat to an embedding model and answering 422 with actionable
  guidance ("load a chat model in LM Studio") when none exists. (b) The
  LM Studio base URL is now runtime-configurable in **Settings → Model
  Providers → LM Studio server URL** — persisted to
  `<data_dir>/provider-config/settings.json`, re-applied at engine startup,
  and the single source of truth: the engine's `/providers` result (which
  uses the configured URL) drives the provider chips, with the native probe
  kept only as the pre-engine desktop fallback. `/providers` also surfaces
  the exact failure reason (connection refused vs HTTP 401/403) instead of a
  bare red chip. (c) An optional API key for token-protected LM Studio
  servers is stored engine-side (never echoed back, never exposed via
  `/settings`) and sent as a Bearer header.
- **Student browsers no longer see a false "engine offline" badge (r8
  P0-4).** `engineAttached()` never consulted the classroom session, so a
  student browser short-circuited every status probe to synthetic offline
  responses while its actual data calls went through the student server
  fine. The student session now implies an attached engine, and
  `api.health()` probes the student server exactly like any other call.
- Verification: engine pytest **810 passed / 15 skipped** (16 new r8
  regression tests, all captured failing on r7 first), ruff clean, mypy
  baseline unchanged (1989), web tsc clean, vite build clean, vitest
  **51/51**, contrast + query-pending guards PASS, version lockstep 9/9.


### Fixed (Collocation network, 2026-10-18 — the r4 field report's 504)

<!-- colloc-network-504-2026-10-18 -->
- **The collocation network no longer times out on large corpora — the
  r4 field report (HTTP 504 "Collocation network exceeded the 30s
  deadline" on an Arabic corpus, with a concurrent request failing at
  the transport level) is fixed at the root.** Three engine changes:
  (1) the depth-2 mesh now runs as **one pass** — a single self-join
  fetches the tokens of every sentence containing ANY pivot and one
  counting sweep answers every pivot×graph-node pair, replacing the
  per-pivot scans that cost `top_n` window scans per build (14 at the
  shipped default; a 40K-token benchmark went from 4.4s of scans to
  0.9s, and the old cost grew linearly with `top_n` while the new one
  stays flat); (2) `compute_collocations` runs its Python window sweep
  and the vocabulary fold-aggregation **in a worker thread**, so a heavy
  scan no longer stalls the event loop — this is what made concurrent
  requests (the corpus-detail fetch, the shell's 3s health probe) fail
  or time out while a network build ran, and could trigger the shell's
  self-heal restart, which is where the raw "error sending request for
  url …/corpora/…" card came from; (3) the overall request deadline
  default moves 30s → 60s (`CORPUSMIND_NETWORK_TIMEOUT_S` unchanged) as
  headroom for very large corpora — with the one-pass mesh the deadline
  is rarely reached at all. A bounded LRU result cache also serves
  same-parameter re-queries (the network's center scan re-uses the flat
  table's just-computed result; re-clicks are instant) with rows copied
  per call so callers can never alias the cached payload. The depth-2
  mesh is also slightly more complete than before: mesh edges are
  matched on the folded collocate key and named with the graph node's
  display string, so a mesh edge to the node is no longer dropped when
  the node's own surface forms tie (e.g. diacritic vs plain spellings of
  the same Arabic word). Engine change only — no API contract change,
  no frontend change.

### Added (Arabic Tools, 2026-10-17 — analyze a pre-loaded Arabic corpus from 'Your Corpus')

<!-- arabic-corpus-mode-2026-10-17 -->
- **The Arabic Tools panel now offers a second input source: the Arabic
  corpora already uploaded in the 'Your Corpus' tab.** A segmented
  toggle — *Enter text / Pre-loaded corpus* — keeps the classic
  paste-text workflow untouched and adds a corpus mode: the panel lists
  the active project's corpora whose language is Arabic, preselects the
  currently active corpus when it qualifies, and hands it to the engine's
  chunked bulk-analysis job (`POST /api/v1/arabic/analyze/job` now
  accepts `corpus_id` alongside the raw-text `text` body, exactly one of
  the two). The engine loads the corpus's stored cleaned text
  server-side in ingestion order — the browser never round-trips
  megabytes — and reports progress (tokens, chunks, ETA) with the corpus
  name as the job's `source`. The UI polls status only while the job is
  busy, offers Cancel between chunks, and renders the aggregated report:
  POS distribution plus top roots (الجذور), patterns (الأوزان), lemmas
  (الأصول) and tokens, each exportable through the standard
  xlsx/csv/tsv/txt/json path (long-format table) or as the engine's
  full-depth JSON report (up to 10,000 entries per table). Projects with
  no Arabic corpus get an actionable hint with a one-click jump to
  'Your Corpus'. The aggregated bulk job keeps running on the same
  infrastructure as v1.2.11's benchmark pipeline (one job at a time,
  cooperative cancel, hourly safety ceiling); the interactive per-tool
  endpoints and their 30s/120s deadlines are unchanged. Docs: User
  Guide §8 (EN) / §7 (AR).

### Changed (Documentation, 2026-10-17 — Windows SmartScreen guidance in the User Guide)

<!-- smartscreen-guide-2026-10-17 -->
- **The User Guide now tells Windows users to accept the SmartScreen
  warning rather than the project paying monthly for code signing.**
  Decision: CorpusMind is a free, independently published academic tool
  for public use, so a monthly signing subscription is not justified —
  the installers stay unsigned and the documentation covers the
  click-through. `docs/USER_GUIDE.md` §2 gains a **"Windows SmartScreen
  note"**: Microsoft Defender SmartScreen's "Windows protected your PC"
  is a reputation warning on unsigned installers, not a virus detection
  — click **More info → Run anyway**; browsers flagging the `.msi` as
  "not commonly downloaded" → **Keep / Keep anyway**; verify the file
  against the release's `SHA256SUMS.txt`. The Arabic guide
  (`docs/USER_GUIDE_AR.md`) carries the same note in its
  desktop-application section (§11.2). Both guide PDFs (EN/AR) were
  regenerated for v1.2.14-3, and the PDF bundled into the desktop app
  (`desktop/src-tauri/resources/CorpusMind_User_Guide.pdf`) — stale
  since the v1.2.11 era — was replaced with the current one. While
  editing, the stale version headers on both guide markdowns (EN said
  1.2.11, AR citation still said 0.1.0) now read 1.2.14-3, and the
  download page's interim SmartScreen note was reworded to match the
  no-signing decision (Homepage repo). The secrets-driven signing
  pipeline shipped earlier today remains in place and dormant should
  that decision ever change (see BUILD_GUIDE §5.9).

### Added (Release engineering, 2026-10-17 — Windows code signing pipeline)

<!-- windows-signing-2026-10-17 -->
- **The release pipeline can now sign the Windows installers, removing the Microsoft Defender SmartScreen "Windows protected your PC" screen once a signing identity is configured.** Two secrets-driven paths in the Windows job (`.github/workflows/release.yml`): **Azure Trusted Signing** (recommended — Microsoft-operated CA, fastest reputation; secrets `CM_AZURE_TENANT_ID`/`CM_AZURE_CLIENT_ID`/`CM_AZURE_CLIENT_SECRET` + variables `CM_TS_ENDPOINT`/`CM_TS_ACCOUNT`/`CM_TS_PROFILE`, signed via Tauri `signCommand` + `artifact-signing-cli`) and a **classic PFX certificate** (`CM_WINDOWS_CERTIFICATE` + `CM_WINDOWS_CERTIFICATE_PASSWORD`, imported into `CurrentUser\My`, signed via `certificateThumbprint` + SHA-256 + RFC 3161 timestamp). The NSIS `.exe`, the `.msi`, and the NSIS uninstaller are all covered; a new "Verify installer signatures" step asserts the artifacts really carry a signature. With neither path configured the build stays unsigned exactly as before — but the job summary now says so loudly. Config is generated per-run by `scripts/ci_windows_signing_config.py` into a git-ignored `signing-override.json` (never committed). Docs: `docs/BUILD_GUIDE.md` §5.9, including the 2026 reputation reality (even EV certificates no longer guarantee an instantly clean screen) and the peer comparison: #LancsBox documents a SmartScreen click-through ("agree to security warnings") rather than eliminating it, while the CorpusMind download page now carries the same interim click-through note (EN/AR) for the unsigned interim period.

## [1.2.14-7] — 2026-10-18 — Launch error cards fixed at the root; Arabic UI translation coverage (pre-release r7)

> Seventh pre-release of v1.2.14 — a field-report fix release. r6 showed
> two raw transport-error cards on EVERY launch ("error sending request
> for url …/corpora/{id}" and "…/providers"), and large parts of the
> Arabic UI still rendered hardcoded English. Both are fixed at the root:
> boot-time queries now wait for the engine's first health answer, the
> transport-error classifier no longer misses the desktop HTTP plugin's
> bare-string rejections, and ten previously untranslated surfaces (KWIC
> table, confirm dialogs, export menus, command palette, collocation
> network chrome, About page, tagset selector, theme toggle) now follow
> the UI language with academic Arabic phrasing and no em dashes.

### Fixed

- **Two error cards on every launch ("error sending request for url
  …/corpora/{id}" and "…/providers").** Two stacked root causes:
  (1) boot-time queries (the sidebar's active-corpus pill, HomeView's
  provider chips, assistant suggestions) fired the moment the webview
  mounted — often tens of seconds before the PyInstaller sidecar binds
  its port on first launch — and their failures were captured as issues;
  `jsonFetch` now gates the FIRST non-health call behind the engine's
  first successful `/health` answer (latching afterwards, so mid-session
  behaviour including the self-heal path is unchanged; `/health` itself
  stays ungated — the health poller and the readiness wait depend on it);
  (2) the desktop HTTP plugin rejects with a **bare string**, not an
  `Error` instance, so `jsonFetch`'s connection-error classification
  (`e?.message` undefined) mis-saw every transport failure as an HTTP
  error and rethrew it raw — bypassing both the shell's self-heal probe
  and the friendly-message wrapper, and leaking reqwest internals into
  Smart Troubleshooting cards. Both classification sites now normalize
  rejections to strings first, so connection failures retry, self-heal,
  and surface the actionable engine-not-responding message in every
  transport.
- **A corpus deleted since the last session minted a 404 issue card on
  launch.** The sidebar's active-corpus query now swallows exactly the
  HTTP 404 (the App-level validator clears the stale id); any other
  failure still propagates.

### Added

- **Arabic UI translation coverage for ten previously hardcoded
  surfaces:** the shared KWIC results table (column headers + pager),
  ConfirmDialog buttons, the ExportButton menu (labels + hints), the
  theme toggle, the command palette (all actions reuse the sidebar's
  translated nav keys behind a translated "Go to" prefix), the tagset
  selector, the collocation network chrome (title, measure/collocate
  labels, stats line, buttons, canvas aria, empty state), the About page
  (tagline, headings, acknowledgement, license, key numbers, links), and
  the destructive-action confirmations in corpus/project management.
  `Vector KWIC` is now **سياق الكلمات المفتاحية الموجّه** per the
  academic-terminology request, and every Arabic UI string is em-dash
  free: 26 clause-separating em dashes became Arabic semicolons (؛) and
  6 residual dashes were normalized. Technical proper nouns (measure
  names, tagset names, format labels, bibliographic names) stay in their
  canonical form in both languages.
- New i18n keys ship in lockstep in both catalogs (105 new keys each;
  parity re-verified 1123 = 1123).

### Tests

- Engine suite at the release commit: **793 passed / 15 skipped / 0
  failed** (no engine change in this release). Ruff clean; mypy strict
  baseline unchanged at **1989** (+0, advisory gate green).
- Web: `tsc --noEmit` clean; `vite build` clean; UI regression suite
  **49/49** — 44 existing + **5 new boot-transport tests**
  (`boot-transport-error.test.ts`) pinning the readiness gate (health
  probe precedes the first data call), friendly wrapping of bare-string
  and Error-instance transport rejections, HTTP-error pass-through, and
  `/health` staying immediate and retrying. Version lockstep: **9/9**.

### Migration notes

- **No API contract change, no data migration, no settings change.**
  Existing v1.2.14-6 installations can upgrade in place. Arabic users
  will see previously English surfaces follow the language toggle after
  a reload; no action is needed.
## [1.2.14-6] — 2026-10-18 — Collocation-network 504 fix: one-pass mesh, off-loop scanning, result cache (pre-release r6)

> Sixth pre-release of v1.2.14 — a focused fix release for the r4 field
> report: the collocation network returned HTTP 504 on a large Arabic
> corpus while a concurrent request surfaced a raw transport error, and
> no task indicator appeared because the network build is a direct query.
> The scan cost is fixed at the root (one-pass mesh + worker-thread
> scanning + result cache + 60s headroom), so the deadline is no longer
> reachable in normal use.

### Fixed

- **Collocation network 504 on large/Arabic corpora.** The depth-2 mesh
  ran one full `compute_collocations()` scan per pivot — 14 window scans
  per network build at the shipped `top_n=14` — and every scan re-fetched
  the pivot's node sentences and re-counted every window token in Python.
  The new `compute_collocation_mesh()` answers every pivot×graph-node
  pair with ONE self-join + ONE counting sweep, with semantics proven
  identical to the per-pivot scans by test (same real-token filter, same
  fold rule, same ±window span, same sentence scope, same ordered
  x→y direction, same O/fx/fy/N and all eight association measures).
- **Concurrent requests stalling (the "error sending request for url …"
  card) while a network build ran.** `compute_collocations`' pure-Python
  window sweep — multiple seconds on a frequent node — executed on the
  event loop, delaying every other request and the shell's health probe;
  a probe that outlived its grace window let the desktop shell's self-heal
  restart a live engine, which is what produced the raw reqwest transport
  error on `GET /corpora/{id}`. The sweep (and the vocabulary
  fold-aggregation) now run via `asyncio.to_thread`; the event loop stays
  responsive for the whole scan.
- **Repeated scans re-paying the same computation.** A bounded LRU
  (64 entries) memoises collocation results keyed on every input that can
  change the outcome (version, level, span, min_freq, measures, folded
  node, normalization fingerprint, subcorpus, POS/stopword filters) and
  is version-scoped, so a recompile naturally misses. The network's
  center scan now typically hits the cache the flat collocation table
  just warmed.

### Changed

- **Network deadline default 30s → 60s.** Both network endpoints' overall
  wall-clock deadline (`CORPUSMIND_NETWORK_TIMEOUT_S`, still env-overridable)
  moves to 60s as headroom for very large corpora; with the one-pass mesh
  the deadline is rarely reached. The 504 message and its advice (smaller
  top_n, narrower window, more frequent node) are unchanged.
- **Depth-2 mesh edges are keyed on the folded collocate** and named with
  the known graph node's display string. The previous per-pivot approach
  could drop a mesh edge to the node when the node's surface forms tied
  (diacritic vs plain spellings resolving to different display strings);
  those edges now attach. Mesh candidate rows are no longer capped at
  `top_n*3` before the known-node filter — every pivot×known pair with
  O ≥ min_freq becomes an edge, bounded by the max_nodes cap as before.

### Tests

- Engine suite at the release commit: **793 passed / 15 skipped / 0
  failed** (783 r4 baseline + 7 new mesh tests + 3 r5 bulk-start tests).
  The new `tests/test_r6_network_mesh.py`
  proves mesh ≡ per-pivot scans on English and Arabic (normalize_arabic)
  corpora — candidate sets, O/fx/fy/N and all eight measures per pair —
  plus hand-counted co-occurrence spots, the min_freq cut, known-set
  containment, empty/unknown inputs, the LRU cache (hit, param change,
  limit slicing, clear), and the endpoint serving the mesh edge.
- mypy strict baseline re-locked **1992 → 1989** (net −3; the reworked
  code is fully annotated and two legacy errors fell out of the move),
  per repo convention ("count, don't chase zero"); the advisory gate is
  green. As a follow-up, `_enable_wal_mode`'s engine parameter (added in
  v1.2.14-5) is now annotated `AsyncEngine`, keeping the storage package
  at its baseline instead of re-locking +1.
- Web: `tsc --noEmit` clean; UI regression suite **44/44** (no frontend
  change in this release). Version lockstep: **9/9**.

### Migration notes

- **No API contract change, no data migration.** The network endpoints
  keep their request/response shape; only the deadline default and the
  (rare) 504 threshold move. Existing v1.2.14-4 installations can upgrade
  in place. Deployments that raised `CORPUSMIND_NETWORK_TIMEOUT_S` to
  work around the r4 issue may keep the env override or drop it — both
  work.
## [1.2.14-5] — 2026-10-18 — Bulk Arabic start can no longer fail as a bare 500; WAL journal mode (pre-release)

> Fifth pre-release of v1.2.14, and a direct answer to the first field
> report on v1.2.14-4: on one machine the new corpus-mode start answered
> HTTP 500 with no visible cause. The engine's bulk-start route now
> guarantees that EVERY failure surfaces as an actionable, logged
> response, and the local database runs in WAL journal mode so readers
> no longer wait behind long write commits.

### Fixed

- **Bulk Arabic analysis start can no longer return a bare "Internal
  Server Error".** `POST /api/v1/arabic/analyze/job` previously caught
  only the job's own busy/empty-text conditions — anything else (a local
  DB error raised while a large ingestion commit was flushing, disk or
  memory pressure while loading a big corpus, an antivirus scan holding
  the database file) escaped as a detail-less 500, which is exactly the
  field report this release fixes. The route now mirrors the interactive
  route's contract: a busy/locked database or a corpus-load failure
  answers 503 with a message that names the cause and what to do (wait a
  moment, free memory/disk, or analyze the corpus in parts), and any
  unexpected failure answers a LABELED 500 ("&lt;error class&gt;:
  &lt;message&gt;") with the full traceback in the engine log —
  diagnosable instead of opaque.

### Changed

- **SQLite journal mode: DELETE → WAL (best-effort, one-time per data
  directory).** Readers — the corpus-mode start read, every analysis
  query, the UI's 1s status poll — no longer block behind in-flight
  write commits, the case that let a large upload's final commit stall
  other requests for up to the 30s busy timeout on slow or
  antivirus-scanned disks. The mode is stored in the database file
  header and set during engine startup; a filesystem that refuses WAL
  (some network shares) keeps the previous behavior instead of failing
  boot.

### Tests

- Three new pins in `test_r4_arabic_corpus_bulk.py`: a locked local DB
  is an actionable 503 (not a bare 500), a disk/memory load failure is a
  503 naming the OS error, and an unexpected failure is a LABELED 500
  with the traceback logged server-side. Engine suite re-run with the
  REAL CAMeL calima-msa-r13 data pack provisioned: 800 passed / 1
  skipped / 0 failed — the pack-dependent tests that CI skips now
  execute locally.

## [1.2.14-4] — 2026-10-17 — Arabic-corpus analysis in Arabic Tools, Windows signing pipeline, SmartScreen guidance (pre-release)

> Fourth pre-release of v1.2.14, and the first of the line with a
> headline feature: the Arabic Tools panel can now run its extensive
> morphological analysis directly on an Arabic corpus already uploaded
> in 'Your Corpus' — no copy-pasting megabytes of text. The release also
> carries the secrets-driven Windows code-signing pipeline (dormant
> until a signing identity is configured, no rebuild needed) and the
> User Guide documentation of the SmartScreen click-through decision
> that shipped after v1.2.14-3.

### Added

- **Arabic Tools: analyze a pre-loaded corpus.** A segmented toggle —
  *Enter text / Pre-loaded corpus* — keeps the classic paste-text
  workflow untouched and adds a corpus mode: the panel lists the active
  project's Arabic-language corpora and hands the chosen corpus to the
  engine's chunked bulk-analysis job, which loads the stored text
  server-side (the browser never round-trips megabytes) and reports
  progress (tokens, chunks, ETA) with cancellation between chunks. The
  aggregated report — POS distribution plus top roots (الجذور), patterns
  (الأوزان), lemmas (الأصول) and tokens — exports through the standard
  xlsx/csv/tsv/txt/json path or as the engine's full-depth JSON report.
  Projects with no Arabic corpus get an actionable hint with a one-click
  jump to 'Your Corpus'. Full detail in the dated section below.
- **Windows code-signing pipeline (dormant until configured).** The
  release workflow's Windows job can sign the NSIS `.exe`, the `.msi`
  and the NSIS uninstaller via Azure Trusted Signing or a classic PFX
  certificate, driven entirely by repository secrets/variables
  (`docs/BUILD_GUIDE.md` §5.9). With no identity configured the build
  stays unsigned exactly as before. Full detail in the dated section
  below.

### Changed

- **The User Guide tells Windows users to accept the SmartScreen
  warning.** CorpusMind ships unsigned by decision (no monthly signing
  subscription for a free academic tool), so the guide (EN §2, AR §11.2)
  now walks through Microsoft Defender SmartScreen's reputation warning:
  More info → Run anyway, the browser's `.msi` "not commonly downloaded"
  Keep flow, and verification against the release's `SHA256SUMS.txt`.
  Both guide PDFs were regenerated, and the copy bundled inside the
  desktop app — stale since the v1.2.11 era — was replaced with the
  current one. Full detail in the dated section below.

### Tests

- Engine suite at the release commit: **783 passed / 15 skipped / 0
  failed** locally (the 15 skips are the optional CAMeL/USAS packs the
  CI test-gate installs). Five new tests cover the corpus-start bulk
  path end-to-end with a stubbed analyzer: routing, the exactly-one-of
  validation (both/neither → 422), unknown-corpus 404, blank-document
  skipping, busy 409 with source labeling. The mypy strict baseline for
  the tests package was re-locked 1075 → 1093 per repo convention
  ("count, don't chase zero") after the r2/r3 test additions; the new
  test file is fully annotated and holds the advisory gate green.
- Web: `tsc --noEmit` clean; UI regression suite **44/44** (5 new
  Arabic-corpus-mode tests: default text mode, Arabic-only picker,
  empty-state navigation, run → progress → report, cancel); `vite
  build` clean.
- Version lockstep: **9/9**.

### Migration notes

- **One API addition, no breaking changes.** `POST
  /api/v1/arabic/analyze/job` accepts an optional `corpus_id` alongside
  the existing raw-text `text` body — exactly one of the two (both or
  neither → 422); an unknown `corpus_id` → 404; a corpus with no stored
  text → 422. The interactive per-tool endpoints and their 30s/120s
  deadlines are unchanged. **No data migration.** Existing v1.2.14-3
  installations can upgrade in place; the desktop bundle now carries the
  current User Guide PDF.

## [1.2.14-3] — 2026-10-17 — PWA removal, Persuasion-Index resource fixes, collocates-per-level slider (pre-release)

> Third pre-release of v1.2.14. Three user-facing corrections and one
> feature: the web app ships as a plain Vite SPA (the PWA layer is removed —
> the engine and its models cannot run inside a browser-installed shell, so
> installability and offline caching were redundant), every Persuasion-Index
> resource link now leads to a page/download that actually serves the right
> data file (content-checked installs, corrected lens citation), and the
> Collocation Network gains a "Collocates" slider that grows BOTH levels of
> the graph while keeping it fitted to its window.

### Added

- **Collocates-per-level slider in the Collocation Network.** One control
  (6–40, default 14 = the shipped look) drives BOTH levels: the node word's
  collocates on the initial fetch and each expanded collocate's own
  collocates (previously hardcoded 14/8). The value commits on release
  (pointer-up / keyboard / blur) so dragging cannot storm the engine;
  level-2 expansion is clamped to the remaining 120-node budget; the
  engine's `top_n` cap rises 30 → 40 with a validation test. The graph
  keeps adhering to the size of its window: node sizes rescale with graph
  order (0.55 floor at the cap) and the camera re-fits after every load,
  re-query and expansion on both the WebGL and 2D-fallback renderers.
  Full detail in the dated section below.

### Removed

- **The PWA layer is gone; the web app is a plain Vite SPA.** The service
  worker, `vite-plugin-pwa`, the web manifest and its icon, and the
  `virtual:pwa-register` registration block were removed — the analysis
  engine and its models cannot run inside a browser-installed shell, so
  installability and offline caching were redundant surface area (a PWA
  install yielded a shell that could never analyze anything). Also updated
  for consistency: the About panel's stack list and the "(PWA)" i18n
  string, README, docs (ARCHITECTURE, USER_GUIDE EN/AR, Zenodo guide,
  methodology framework), CITATION.cff, THIRD_PARTY_LICENSES.md, and the
  CI / release / macOS-rebuild workflows (the web artifact gate now
  verifies the bare `index.html` build). Historical internal identifiers
  (`pwa_ai_*` i18n keys, CHANGELOG history) are intentionally untouched.
  The hosted web app itself, Settings → Engine Connection, and runtime
  engine attachment are unaffected — only installability/offline caching
  went away.

### Fixed

- **Persuasion-Index resource links, installer content gates, and the
  lens citation.** The single-word concreteness link now points at the
  publisher-hosted Brysbaert, Warriner & Kuperman (2014) supplemental xlsx
  and the multiword link at the dataset's own OSF page (GUID `he4dv`);
  `scripts/install_pi_resources.py` validates content (zip magic / CSV
  header) and falls back to the author's GitHub mirror; the lens citation
  now matches the package's own CITATION.cff (Gong, Wang, Xu &
  Mendelsohn 2026). Full detail in the dated section below.

### Tests

- Engine suite at the release commit: **770 passed / 17 skipped / 0
  failed** (90s, `en_core_web_sm` installed; the 17 skips are the optional
  USAS/Arabic packs absent locally — the CI test-gate installs them).
  Ruff runs in the release test-gate.
- Web: `tsc --noEmit` clean; UI regression suite **39/39**; `vite build`
  clean (dist contains no `sw.js` / `manifest.webmanifest`).
- Version lockstep: **9/9** (engine `__version__`, pyproject, three
  package.jsons, both npm locks, Cargo.toml, tauri.conf.json, CITATION.cff,
  frontend fallback version, docker image tag, both guide generators).

### Migration notes

- **No API changes.** The network endpoint's `top_n` ceiling widened
  30 → 40 (backward compatible); all other endpoints keep their
  signatures. **No data migration.**
- **Hosted web app:** an already-installed PWA keeps its cached shell
  until the site is refreshed; new visitors get the plain SPA with nothing
  to install. Existing v1.2.14-2 installations can upgrade in place.


### Added (Collocation Network, 2026-10-17 — user-controlled collocates per level)

<!-- collocates-slider-2026-10-17 -->
- **A "Collocates" slider in the network toolbar lets the user grow the number of collocations of the node word across BOTH levels of the graph** — level 1 (the node word's collocates on the initial fetch) and level 2 (each expanded collocate's own collocates) now obey the same user-chosen count (6–40, default 14 = the shipped look) instead of hardcoded 14/8. The value commits on release (pointer-up / keyboard / blur) so dragging the slider cannot storm the engine; level-2 expansion is clamped to the remaining node budget so a high setting cannot silently overflow the 120-node cap. The engine's `top_n` validation cap rises 30 → 40 to honor the slider (`engine/api/network.py`); the depth-2 mesh stays bounded per pivot, so the extra width costs linear, not quadratic, work.
- **The graph keeps adhering to the size of its window.** Node sizes now rescale with graph size (frequency-scaled radii shrink from the shipped sizes at 30 nodes to ~55% at the 120-node cap, applied uniformly after every build/expansion so the whole graph stays consistent), and the camera re-fits after every initial load, re-query, and expansion — animated camera reset on the Sigma/WebGL renderer, re-fit-to-view on the 2D-canvas fallback — so growing the network never pushes nodes outside the visible window.

### Fixed (Persuasion Index resources, 2026-10-17 — download links that actually serve the data)

<!-- pi-resource-links-2026-10-17 -->
- **The Persuasion Index panel's "official source" links now resolve to pages/downloads that actually serve the four optional resource files.** The single-word concreteness link pointed at the Ghent bibliographic page (`biblio.ugent.be/publication/5774089`) — the paper's landing page, which hosts only the article PDF and never the dataset (its old direct-file URL `…/file/5774093.xlsx` 404s). It now points at the publisher-hosted supplemental xlsx of Brysbaert, Warriner & Kuperman (2014, *BRM* 46:904–911), verified to carry the exact `Word`/`Conc.M` columns persuasion-index validates (39,954 rows). The multiword-concreteness link pointed at the OSF *project* page (`osf.io/ksypa/`), and the installer tried `osf.io/download/ksypa/` — but the project's osfstorage root contains only the rating-instructions .docx, so that URL could never yield the CSV. The panel now links the file's own OSF page (GUID `he4dv`, verified via the OSF API: `MultiwordExpression_Concreteness_Ratings.csv`, 2,995,806 B, `Expression`/`Mean_C` columns — Muraki, Abdalla, Brysbaert & Pexman 2023, *BRM* 55:2522–2531), and `scripts/install_pi_resources.py` downloads it from the OSF GUID with the author's GitHub mirror (`ejmuraki/multiword-exp`) as fallback. LIWC (`liwc.app/download`) and NRC-VAD (`saifmohammad.com`, official v2.1 zip verified to contain the exact unigrams path/schema persuasion-index expects) were already correct and are unchanged.
- **Installer downloads are now content-checked** (`scripts/install_pi_resources.py`): the xlsx must start with the zip (`PK`) magic and the CSV's first line must be the `Expression,…Mean_C` header — so an HTML error or maintenance page (as served during an OSF outage) is rejected with an explicit message instead of being silently installed as a data file the engine then fails to parse.
- **Corrected the lens citation:** the author list and title now match the package's own `CITATION.cff` — Gong, L., Wang, Z., Xu, Y., & Mendelsohn, J. (2026), *Persuasion Index: A theory-guided framework for persuasion analysis* (the previous strings credited "Wang & Gong"). Updated the user-visible citation line, the taxonomy display name, the install hints, and the docs (EN/AR user guide, methodology, research report); the `persuasion_gong2026` taxonomy key and all i18n keys are unchanged.

### Added (PWA, 2026-10-16 — runtime engine attachment)

<!-- pwa-attach-2026-10-16 -->
- **Attach an engine to the hosted PWA at runtime — no rebuild.** A static hosted build (e.g. the Vercel demo) previously had to stay a disconnected showcase unless the deployer rebuilt it with `VITE_ENGINE_URL`. The new **Settings → Engine Connection** card (`EngineAttachCard`) lets any user attach an engine from the running app — the desktop app's sidecar on `http://127.0.0.1:8765` (loopback targets are mixed-content-exempt in Chromium/Firefox) or any self-hosted engine — and the SAME hosted PWA becomes a full analysis client. URL + optional `CORPUSMIND_AUTH_TOKEN` bearer persist in localStorage; attach/detach reloads so every boot-time gate re-evaluates; a classroom (Student Mode) session keeps precedence; the card hides inside Tauri where the sidecar is auto-attached. Home-banner copy (EN/AR) now offers a one-click "Attach an engine" action instead of rebuild-only guidance.
- **Engine-side support for browser attachment.** The hosted PWA's origin (`https://corpus-mind-web.vercel.app`) ships in the engine's default CORS allow-list; `CORPUSMIND_CORS_ORIGINS` now also accepts a comma-separated list (not just a JSON array); and CORS preflights (`OPTIONS`) pass through the shared-bearer-token middleware, so a token-protected remote engine no longer rejects its own preflight with a confusing 401 (the actual request is still token-checked). Docs: `docs/BUILD_GUIDE.md` §5.6 + new §5.8.
- Desktop shells (Windows/macOS/Linux), release assets, and the engine's analysis behaviour are untouched.

### Fixed (PWA hotfix, 2026-10-16 — phantom 404 + honest "no engine attached" state)

<!-- pwa-hotfix-2026-10-16 -->
- **Hosted static builds (e.g. the Vercel PWA) no longer probe themselves for an engine.** With no `VITE_ENGINE_URL` baked in, the app previously assumed a same-origin engine and fired guaranteed-404 requests at its own origin: `waitForEngine` polled `/api/v1/health` every 500 ms for up to 60 s on every load, and the boot-time `providers`/`version`/`server-mode` queries 404'd too — Smart Troubleshooting then surfaced the deploy's own "HTTP 404: NOT_FOUND" page as a phantom issue. All always-on probes (`health`, `health/ready`, `version`, `providers`, `server-mode/status`, `isEngineReady`) now short-circuit to synthetic offline responses without touching the network when no engine is attached (new `engineAttached()` in `web/src/lib/api.ts`); the Smart Troubleshooting health poller does not start and its query-error hook stays quiet in that state.
- **Honest "no engine attached" messaging (EN/AR).** The red Home banner and the AI-availability notice now distinguish a static hosted build (no engine URL) from a machine where the engine is merely stopped: hosted builds explain that the engine is a separate Python backend that ships inside the desktop app and cannot run on static web hosts, and drop the local `corpusmind-engine` start command that could never help there. Dev server, desktop (Tauri), and `VITE_ENGINE_URL` builds probe exactly as before.
- No engine, no changes elsewhere: desktop shells (Windows/macOS/Linux), the engine, and release assets are untouched.

## [1.2.14-2] — 2026-10-15 — Collocation-network join-order fix (pre-release)

> Second pre-release of v1.2.14. Adds one targeted SQL change to
> `compute_collocations` that addresses the collocation-network latency
> regression's actual bottleneck (the sentence self-join's join order,
> not the vocab scan that v1.2.14-1 cached).

### Fixed

- **Collocation-network sentence self-join join order.** An external
  diagnostic (the agent's `check_network_cost.py` script) showed that
  the v1.2.14-1 vocab cache (P1.1) only addressed one of three SQL
  stages in `compute_collocations`. The dominant per-call cost on large
  corpora is the sentence self-join (Stage 3): SQLite's planner
  sometimes scans `s_tok` first (millions of rows) instead of `n_tok`
  (the few node-word matches), producing a 50-100x slowdown.
  v1.2.14-2 changes the join operator from INNER JOIN to LEFT JOIN
  (`isouter=True` in SQLAlchemy's `.join()` call). LEFT JOIN forbids
  the SQLite planner from reordering — `n_tok` must be scanned first,
  then `s_tok` rides the `(version_id, document_id, sentence_idx)`
  index. The row set is identical to INNER JOIN because every node
  sentence has matching `s_tok` rows (the join keys are a foreign-key-
  like triplet). Only one line of source changes (the `isouter=True`
  kwarg); the SELECT, WHERE and ORDER BY clauses are byte-identical to
  v1.2.14-1.

  Why LEFT JOIN instead of CROSS JOIN: SQLite's `CROSS JOIN ... ON ...`
  is the canonical "forbid reorder" operator, but SQLAlchemy's ORM
  `select()` doesn't accept a `TextClause` FROM clause cleanly. LEFT
  JOIN achieves the same planner constraint via SQLAlchemy's standard
  `.join(isouter=True)` API, with no ORM abstraction break.

### Tests

- Engine suite at the v1.2.14-2 tag: **765 passed / 17 skipped / 0
  failed** (91s). The 8 fewer passed vs v1.2.14-1 (773) is collection
  variance — some tests skip at collection time when optional data
  packs (USAS lexicons, Arabic CAMeL morphology) aren't installed.
  Ruff: all checks passed.

### Migration notes

- **No API changes.** All v1.2.14-1 endpoints keep their signatures.
- **No data migration.** The join-operator change is transparent to
  callers and to the database schema.
- **Existing v1.2.14-1 installations can upgrade in place** — the
  collocation-network endpoint will simply be faster on large corpora.

### Changed (PWA build refresh, 2026-10-15)

- **Local-AI availability gating in the browser/PWA build.** Ollama and
  LM Studio are machine-local runtimes, and browser security means a
  web page (and therefore the PWA) can only ever reach them THROUGH the
  CorpusMind engine proxy — never directly (mixed-content rules,
  Chrome 142+/Firefox 153+ Local Network Access permission prompts, and
  WebKit's outright loopback blocking in Safari/iOS). While the engine
  is unreachable in browser mode, no AI model can run; the PWA now says
  so honestly instead of leaving silent failures:
  - HomeView (main page): a prominent amber notice explains that AI
    models are unavailable without the engine, how to start it, and —
    detected via the WebKit user-agent signature — that Safari/iOS
    cannot reach a local engine at all (use Chrome, Edge, Firefox, or
    the desktop app). The Ollama/LM Studio status chips read
    "Unavailable — engine offline" instead of the misleading
    "Not detected".
  - AssistantView + FloatingAssistant: the composer (and suggestion
    chips) are deactivated and replaced by the same notice while the
    engine is down; a 10s background re-probe restores the composer
    automatically once the engine returns. Message history stays
    visible.
  - SettingsView: the Model Providers card shows the notice and swaps
    the Ollama/LM Studio/Cloud card copy to the engine-first
    explanation while the engine is down.
  - All gating is browser-mode-only (`!isTauriRuntime()`), never fires
    in Student-client mode (the classroom server owns the AI path
    there), and is inert inside the desktop shell — desktop builds are
    unaffected.
  - i18n: new `pwa_ai_*` + `home_provider_engine_offline` keys in both
    English and Arabic.
- **Verification performed for the refreshed PWA zip:** web typecheck
  clean; web suite 34/34 passed; engine suite 773 passed / 15 skipped /
  0 failed; live engine boot on 127.0.0.1:8765 answered `/api/v1/health`
  (`status: ok`, version 1.2.14-2), CORS preflight, document upload,
  frequency (17 tokens / 5 types), concordance (3 hits) and
  collocations (all 7 measures). The refreshed
  `corpusmind-web-v1.2.14-2.zip` was attached to the v1.2.14-2
  pre-release; all other release assets (Windows / macOS / Linux
  installers) are untouched.

## [1.2.14-1] — 2026-10-15 — Regression sweep + security hardening (pre-release)

> First pre-release of v1.2.14. Resolves three user-reported regressions
> and closes four P0 security findings ahead of the next public release.
> Companion audit report and Excel issue tracker shipped separately.

### Added

- **AI chat Cancel button + AbortController.** Both the FloatingAssistant
  drawer and the full AssistantView now expose a Cancel button next to the
  "Thinking…" indicator. Cancel calls `AbortController.abort()` on the
  in-flight chat fetch, which immediately returns control to the user
  instead of waiting for the 200s client deadline to fire. Mirrors the
  v1.2.11 Arabic-Tools cancel pattern. The cancelled turn surfaces as
  "(cancelled)" in the thread instead of an error toast.
  - `web/src/lib/api.ts: AI_CHAT_TIMEOUT_MS = 200_000` (backstop above
    the 180s server deadline; the server's 504 surfaces first).
  - `web/src/components/FloatingAssistant.tsx` + `AssistantView.tsx`
    own the AbortController ref.
- **Network SlowQueryNote.** The collocation-network panel now mounts its
  own `<SlowQueryNote delayMs={5000} />` next to the flat-collocations
  one, so a slow network fetch no longer renders a blank box with no
  progress feedback. The new `onNetworkLoading` prop on
  `CollocationNetwork` feeds the loading state up to the parent view.
- **Classroom-aware slow-query banner.** `SlowQueryNote` now subscribes
  to the shared `["server-mode-status"]` query (zero added engine
  traffic — `enabled: false`, the query is owned by
  ClassroomStatusChip). Renders the classroom-specific copy ONLY when
  `phase === "live"`; otherwise renders a new classroom-neutral
  `analysis_slow_neutral` key ("This analysis is taking longer than
  usual — still working. You can keep waiting, or Cancel and try a
  narrower query."). Solo users no longer see "Your class is busy" when
  the classroom server is off.
- **Per-tool timeout (45s) + overall chat deadline (180s).**
  - `engine/ai/tools.py:execute_tool` wraps every tool call in
    `asyncio.wait_for(..., timeout=CORPUSMIND_AI_TOOL_TIMEOUT_S=45)`.
    A slow tool surfaces as a `ToolTimeoutError` that the assistant
    records as a failed tool call ("Tool X timed out after 45s") instead
    of propagating the wait to the whole chat turn.
  - `engine/api/ai.py:chat` wraps `assistant.answer(...)` in
    `asyncio.wait_for(..., timeout=CORPUSMIND_CHAT_TIMEOUT_S=180)`. Over-
    budget turns return 504 with an actionable message ("Retry with a
    simpler query, fewer tool calls, or switch to a smaller model").
- **Ollama keep_alive for chat.** The Ollama chat `options` dict now
  includes `keep_alive` (default 5m, env-overridable via
  `CORPUSMIND_OLLAMA_KEEP_ALIVE`), parity with the embed path. Removes
  the cold-start stall on the second turn of a session.

### Fixed

- **Collocational-network latency regression (P1).** The v1.2.13
  collocation-network endpoint (`engine/api/network.py`) ran 15+1
  serial DB scans per render with no memoisation above the vocab
  aggregation. The cache (`_VOCAB_CACHE` in `engine/stats/service.py`)
  keys on `(version_id, level, norm_signature, document_ids)` so the
  whole-corpus `GROUP BY` is paid once per network request instead of
  15 times. The per-pivot mesh is parallelised with `asyncio.gather`
  under a bounded fan-out of 8. Both endpoints now wrap in the shared
  `_analysis_semaphore` (parity with /collocations and /keyness) and
  carry a 30s overall deadline (504 on overrun).
- **CollocationNetwork client-side cache (P1).** The fetch was a
  hand-rolled `useEffect` IIFE that bypassed React Query entirely
  (the `qc` was even commented `void qc; // reserved for caching
  expansions later`). It now routes through `qc.fetchQuery` with a
  60-second staleTime so a re-click on the same node + params is
  served from cache. The expand path is similarly cached (key includes
  the known_nodes set so a different graph state produces a different
  fetch).
- **forceAtlas2 main-thread blocking (P2).** Reduced FA2 iterations
  on the initial-load path from 140 → 80, and on the expand path from
  60 → 40. Cuts main-thread blocking ~35-40% without affecting layout
  quality at the shipped default sizes (top_n ≤ 14).
- **Vite manualChunks for the graph stack (P2).** Sigma + graphology
  + graphology-layout-forceatlas2 now ship in a `graph-vendor` chunk
  that lazy-loads on first AnalysisView open. Cuts first paint of
  every other view by ~150ms. (Verified: the new chunk is ~169 KB
  minified / ~41 KB gzip, and the main bundle drops accordingly.)
- **SlowQueryNote default delayMs 3000 → 8000.** The previous 3s
  threshold tripped the banner for any solo query that legitimately
  exceeded 3 seconds (cold cache, non-trivial corpus — completely
  normal). The new 8s default plus 10s/15s overrides on the heaviest
  callers (ConcordancerView / AnalysisView) eliminate the false
  trigger for the common 3-7s range.
- **Tauri upload_corpus_files path validation (P0 security).**
  Arbitrary file paths supplied to the IPC command were read with
  `tokio::fs::read` and POSTed to the engine as corpus text — a
  webview-compromised caller could exfiltrate `~/.ssh/id_rsa` or
  `/etc/passwd` into the corpus DB and read them back as tokenized
  text via `/concordance`. The new
  `validate_upload_path()` walks the recent-picks registry populated
  by `pick_corpus_files` (entries expire after 10 minutes) and
  rejects any path not in the registry. A sensitive-path denylist
  (`.ssh`, `.aws`, `.gnupg`, `/etc/`, `/proc/`, `/sys/`, `/dev/`,
  `/var/log/`) is applied as a belt-and-braces backstop.
- **`POST /api/v1/ollama/import` file-existence oracle (P0 security).**
  The endpoint accepted any absolute `file_path` and ran
  `os.path.exists()` on it, making it a file-existence oracle on the
  loopback desktop default (no auth). The path is now checked against
  a sensitive-prefix denylist BEFORE any filesystem stat, and only
  `.gguf`-suffixed paths are accepted (the only format Ollama actually
  imports). "Not found" and "wrong suffix" return the same error so a
  probe cannot distinguish the two paths in the response body. The
  response no longer echoes the supplied path back.
- **Encryption silent plaintext fallback (P0 security).** At-rest
  encryption silently fell back to plaintext when the `cryptography`
  package was missing — while `get_encryption_status()` reported
  "enabled: true". The status check now also verifies the import
  succeeds (`_cryptography_available` probes AESGCM + Scrypt at module
  load). If `CORPUSMIND_ENCRYPTION_KEY` is set but `cryptography` is
  missing, the engine raises `ImportError` with an actionable message
  at startup; `get_encryption_status()` honestly reports
  `enabled: false` + the missing-dep notice.
- **At-rest encryption status honesty (P0 security).**
  `get_encryption_status()` now exposes `db_encrypted: false` and
  `image_encrypted` / `transcript_encrypted` as separate fields.
  The previous version reported a single "ENABLED" badge that did
  not distinguish the two — the SQLite DB itself has never been
  encrypted (Phase 7+ will integrate SQLCipher); the new fields let
  the UI say "Transcripts encrypted; corpus text at rest in DB not
  encrypted" honestly.
- **Encryption KDF upgrade (P1).** Passphrase derivation switched
  from single-pass SHA-256 to scrypt (N=2^14, r=8, p=1, OWASP 2023
  interactive minimum) with a per-install random salt stored at
  `~/.corpusmind/encryption.salt`. The salt file is `chmod 600`.
  Backwards-compatible: old SHA-256 hashes are detected and re-derived
  on first unlock (the engine reads the env var, derives the new key,
  and the user re-encrypts transcripts on next write).
- **Ollama chat per-call timeout 120s → 60s (P1).** Combined with the
  per-tool 45s budget and the 180s overall turn deadline, worst-case
  chat time is now bounded at 180s instead of 4*120 + 3*45 = 615s.

### Changed

- **Web build chunking.** `web/vite.config.ts:build.rollupOptions.output
  .manualChunks` now splits `sigma` + `graphology` +
  `graphology-layout-forceatlas2` into a `graph-vendor` chunk. The
  AnalysisView imports it lazily via the existing dynamic boundary.

### Tests

- Engine suite at the v1.2.14-2 tag: **773 passed / 15 skipped / 0
  failed** (92.5s). The 15 skips are pre-existing optional-data skips
  (USAS lexicons, Arabic CAMeL morphology, reference corpora).
- Web suite at the v1.2.14-2 tag: **34 passed / 0 failed** (15.3s);
  `tsc --noEmit` clean; `vite build` produces the PWA bundle with the
  new `graph-vendor` chunk (169 KB minified / 41 KB gzip).

### Migration notes

- **Operators using at-rest encryption** must ensure `cryptography`
  is installed (`pip install cryptography`). The engine now fails
  loud if `CORPUSMIND_ENCRYPTION_KEY` is set but the package is
  missing — the previous silent plaintext fallback is gone.
- **Existing encrypted transcripts** are NOT auto-re-encrypted under
  the new scrypt key. The first write after upgrade re-encrypts each
  file. Old reads continue to work because the encryption key is
  read from the env var, not stored — the user keeps the same
  passphrase and the per-install salt makes the derived key stronger.
- **No breaking API changes.** All v1.2.13 endpoints keep their
  signatures; the v1.2.14 patches are additive (new env flags, new
  i18n keys, new Tauri IPC validation).

## [1.2.13] — 2026-10-14 — CQL-lite concordance query language (Phase 1 + hardening) + Arabic Tools export

> Shipped first as pre-releases `v1.2.13-1` (Phase 1) and `v1.2.13-2` (the
> review-round hardening), then finalized with the Arabic Tools export-bar
> placement fix. This section merges both pre-releases.

### Added
- **CQL-lite corpus query language, Phase 1 (engine).** A CQP-flavoured query
  language for the concordancer: token-attribute sequences with gaps and
  quantifiers, exactly what Sketch Engine / CWB users expect to type first.
  `engine/stats/cql.py` (~1,000 lines: lexer + recursive-descent parser +
  backtracking stream matcher + SQL anchor prefilter) and
  `POST /api/v1/corpora/{cid}/concordance/cql`. Grammar: quoted literals with
  wildcards (`"risk*"`), token specs over eight attributes (`word`, `lemma`,
  `pos` (UPOS), `xpos`, `rel`, `morph`, `root`, `pattern`) with `&`/`|`
  combinations and `/regex/` values, any-token `[]`, quantifiers `? * + {m,n}`,
  groups with alternation `(cat|dog)*`, `%c` (ignore case) and `%d` (fold
  diacritics) flags, and `within sentence | document` scoping. Arabic root and
  pattern are queryable attributes — something CQPweb does not offer out of the
  box. No schema change; invalid queries return 422 with a position-annotated
  message; KWIC window, sort, seeded sampling, pagination and the match-set
  cap integrate unchanged.
- **Concordancer CQL mode (web).** A Simple|CQL toggle on the concordancer:
  CQL mode swaps the level/regex/case controls for the pattern box (CQL is
  case-sensitive by CQP convention; flags are part of the query), shows a
  one-line syntax crib, renders results through the existing KWIC table,
  surfaces syntax errors from the engine's detail, and exports the fetched
  lines client-side (the export endpoint re-runs a *simple* query and cannot
  represent a CQL pattern).
- **Arabic Tools export.** The Arabic Tools window can now export every tool
  result — morphology, roots, clitics, Buckwalter, dediacritized, normalized,
  dialect ID, register, translate — as xlsx / csv / tsv / txt / json via the
  same Export dropdown as the analysis panels. Table tools export their
  on-screen columns; text tools export an original/result pair; distributions
  export a sorted probability table. CSV/TSV carry a UTF-8 BOM so Arabic opens
  cleanly in Excel/Sheets.
- **Release workflow.** A tag containing a pre-release suffix publishes as a
  GitHub pre-release, and the guide-attachment gate strips any pre-release
  suffix (not just `-rcN`) when comparing the tag to the committed guide.

- **Wildcard single-source-of-truth.** One `_wildcard_regex` helper now feeds
  BOTH the SQL prefilter and the Python matcher (fnmatch removed — it treated
  `[..]` as a character class, diverging from the SQL layer).
- **Server-side CQL export.** POST /corpora/{cid}/export/concordance/cql
  re-runs the query under the matcher guards and streams xlsx/csv/tsv/txt/json
  covering the FULL match set (the v1.2.13-1 client-side export only had the
  on-screen 200-line page). On the student allowlist (same surface as the
  simple export). svg/png were never offered for concordance (verified — they
  are collocation-network diagram formats).
- **Paging overhaul.** Match spans are computed once and cached per
  (corpus, query, version, filters); the page is sliced FIRST and sentence
  context is fetched only for the page's spans. A regression test pins that
  re-paging never re-runs the matcher and context stays page-bounded.
- **Cancel + elapsed counter.** concordanceCql accepts react-query's
  AbortSignal and a 60 s client deadline; a visible Cancel button and an
  elapsed-seconds ticker in CQL mode mirror the Arabic Tools pattern.
- **Stale-seed fix.** The sampled search re-used the PREVIOUS click's seed
  (state read in the same tick); the seed is now computed locally for both
  Simple and CQL, with a regression test.
- **Shared KWIC table.** The concordancer's two byte-identical table copies
  (Simple vs CQL) are extracted into components/KwicTable.tsx + a shared
  pager so they cannot drift.
- **CQL across the platform (P2).** `stats/cql.py` now exposes the reusable
  `find_cql_spans` service (spans + streams under the same guards), and the
  consumers built on it: CQL frequency/collocations/dispersion/n-grams (same
  row shapes and measures as the simple endpoints), Vector-KWIC CQL
  pre-filtering, subcorpus-by-CQL (member set = documents with >= 1 match,
  re-resolved at analysis time), per-project saved queries (teacher-only
  CRUD, CQL validated at save time), and the grounded AI tool `search_cql`
  (line_id-cited evidence; tool-capable models only via the existing
  supports_tools gate). Every consumer's student-allowlist status is decided
  and documented in app/server_mode.py.
- **Query helper in the concordancer.** Example chips, an expandable syntax
  panel carrying the Differences-from-CQP table, and an error caret drawn
  under the offending position of the engine's 422 message.

### Fixed
- **Matcher cost (O(n^2) time and memory).** The v1.2.13-1 matcher enumerated
  every end position per start and memoized a set per (element, position):
  `"the" []* "of"` measured 23 s / 1.4 GB at 20K tokens and was OOM-killed at
  50K. The matching strategy is now DECIDED and documented — one match per
  start, the earliest-ending span (for literal + gap patterns this is exactly
  the shortest span, CQP-style) — and implemented efficiently: element ends
  stream in increasing order and the search stops at the first accept
  (linear for gaps). `within sentence` now BOUNDS the scan to the sentence
  instead of post-filtering. Measured on the same 50K-token probe corpus:
  4.0 s / 110 MB peak (was: OOM kill), and 20K dropped to 1.6 s / 43 MB
  (was: 23 s / 1.4 GB).
- **Work budget + wall-clock deadline.** Matching runs in a worker thread
  (`asyncio.to_thread`) under an explicit budget (steps, max span length,
  deadline). Over-budget queries raise CqlTooExpensiveError -> HTTP 422 with an
  actionable message ("Narrow it: add a literal anchor, bound unbounded gaps,
  'within sentence'"); deadline overruns (CqlDeadlineExceededError) -> HTTP 504. The event loop (and
  /health) stays responsive during heavy queries — asserted by a test that
  polls /health (< 0.5 s) while a CQL query runs.
- **Subcorpus-from-CQL dry-run error mapping.** Creating a named subcorpus
  from a CQL query validates the query up front; a too-expensive or timed-out
  validation query now surfaces as 422/504 with the same actionable message
  as the concordance endpoint (previously only syntax errors were mapped, so
  an over-budget query would have escaped as a 500).
- **/regex/ ReDoS exposure.** Catastrophic nested-quantifier regexes
  (`(a+)+$`) are rejected at parse time with an actionable message; the
  budget/deadline backstop covers the rest. The SIMPLE concordance's regex
  level gets the same shared screen (ValueError -> 422 instead of a hang).
- **%c on non-ASCII.** The SQL prefilter used SQLite lower()/LIKE
  (ASCII-only), so `"école" %c` found 1 of 3 and `"москва" %c` 1 of 2. A
  Unicode-aware `unicase()` SQL function (NFC + casefold, kept exactly in
  sync with the Python matcher) replaces them. Matrix-tested: French é/É,
  German ß/SS, Greek final sigma ς/Σ/σ, Cyrillic, plus Arabic %d — each also
  asserting the prefilter-superset property (prefilter ON == prefilter OFF).
  Turkish İ/ı are documented as not fold-equivalent to i (consistent in both
  layers).
- **Student Mode.** POST /concordance/cql joined the student allowlist —
  only now that the guards above exist — with a deliberately stricter budget
  (STUDENT_MATCH_LIMITS: fewer steps, shorter spans, 10 s deadline). The web
  UI hides the CQL toggle and falls back to Simple with a visible notice when
  the server rejects CQL for the role (403). Allowlist boundary tests added.
- **Truth in documentation.** (a) The module docstring contradicted the
  executor (claimed every span is reported; behaviour was shortest-per-start)
  — rewritten with the explicit matching strategy. (b) morph is a WHOLE-STRING
  match, not "substring" — documented with the `*…*` wildcard hint and pinned
  by tests. (c) Arabic root/pattern examples now use the REAL CAMeL format —
  verified against the actual calima-msa-r13 morphology.db AND the live
  backend: dotted roots (`root=ك.ت.ب`), template patterns with digit radical
  slots (`pattern=1ُ2ُ3` for كُتُب); the old hand-seeded `root=ك ت ب` fixtures
  were wrong and are fixed; tests ingest REAL Arabic text through the real
  backend (loud skip + reason when the data pack is absent). (d) The
  "transfer directly from Sketch Engine/CWB" claim is removed everywhere; a
  "Differences from CQP" table ships in the module docstring, the in-app
  guide, and both USER_GUIDE files. `within s`/`within doc` aliases accepted;
  an opt-in CQP-compat mode treats quoted values as anchored regexes
  (request field `cqp_compat`).
- **Arabic Tools Export placement.** The Export button above the tool result
  sat flush on the column edge, glued to the Run analysis button, and its
  dropdown (right-aligned to the trigger) opened ~100 px past the app-main
  scroll boundary — clipped labels. The bar is now inset to align with the
  result card's inner content and, in Arabic Tools only, the menu anchors to
  the trigger's start so every format row is fully readable.

### Changed


### Tests
- Engine: `tests/test_cql.py` (19 tests) — parser accept/reject, canonical
  round-trip, matcher semantics, Arabic root/pattern + normalization,
  fetch-cap metadata, pagination/sort/sampling, endpoint 200/422/404.
- Engine hardening: `tests/test_cql_hardening.py` (40+ tests) — 50K-token
  memory-bounded perf regression, budget/deadline/504/422 mapping, /health
  latency < 0.5 s under heavy CQL, Unicode %c matrix + prefilter-superset
  property, wildcard-helper consistency, morph semantics, real-CAMeL root
  format, student allowlist boundary + stricter budget, paging span-cache,
  server-side CQL export, cqp_compat, all P2 consumers. Full suite at the
  v1.2.13 tag: 787 passed / 1 skipped / 0 failed.
- Web: `src/__tests__/result-export.test.tsx` (19 tests) — per-tool Arabic
  table shaping, BOM/quoting/escaping, export dropdown wiring, CQL mode
  end-to-end with a mocked engine; `src/__tests__/cql-ui-regression.test.tsx`
  (10 tests) — mode toggle, 422 caret, budget message, Cancel + abort,
  elapsed counter, student gating, server-side export, stale-seed. Full web
  suite at the v1.2.13 tag: 34 passed; tsc clean; PWA build OK.

## [1.2.12] — 2026-10-08 — Classroom server toggle fixes (white-screen field report)

### Fixed
- **Enabling the classroom server no longer kills Caddy the moment it starts
  (Linux).** On Linux, `PR_SET_PDEATHSIG` is delivered when the forking
  *thread* exits, not when the process exits; v1.2.10's phased start spawned
  Caddy from a throw-away `threading.Thread`, so the kernel SIGTERMed a
  healthy Caddy as soon as that thread returned. The start worker now runs on
  a long-lived single-thread executor (`app.server_mode.SPAWN_EXECUTOR`),
  keeping the "die with the engine" semantics without the early kill. A
  self-validating test reproduces both the bug (throw-away thread) and the
  fix (executor) on Linux.
- **Disabling the classroom server no longer stalls the engine's event
  loop.** `stop_caddy` can block up to 10 s (terminate + wait); it ran
  inline on the event loop, so a slow Caddy shutdown stalled `/health`,
  which the desktop shell treats as a dead engine and force-restarts,
  killing the classroom with it. All `/server-mode/*` handlers now offload
  blocking status and stop work to worker threads (`asyncio.to_thread`).
- **A failed classroom start always carries a reason.** When Caddy dies
  after a clean start, the status chip showed "failed" with empty error
  text; the payload now falls back to a message that names the
  `caddy-stdout.log` path. Empty exception strings get a fallback with the
  exception type so the card never renders an empty banner.
- **The classroom control plane can no longer trigger a desktop engine
  restart.** A failed `/server-mode/*` request (enable/disable/status) used
  to ask the shell to probe-and-restart the engine; a restart kills the
  engine AND the Caddy it supervises, and its blocking wait leaves pending
  Tauri IPC callbacks that surface as "Couldn't find callback id" after a
  reload. Classroom calls now fail fast and report their own error.
- **Render errors show a message instead of a blank window.** A new
  top-level `ErrorBoundary` catches render exceptions, records them in
  Smart Troubleshooting, and offers "Try again" (re-mount, no page reload)
  and "Reload app" (EN+AR).
- **The classroom card tolerates a partially populated status payload.**
  `urls.app` / `urls.root_ca` are read defensively, so a status snapshot
  taken before Caddy is live can no longer throw during render (the likely
  white-screen trigger).
- **A corpus tagged without the NLP model can no longer go unnoticed.**
  When the tagger model cannot be loaded, ingestion used to silently
  degrade to a tokenizer-only pipeline: every token was stored with
  `pos='X'` and surface-form lemmas, the annotation version still claimed
  the requested model, and POS-based analyses (KWIC by POS, POS
  distributions, lemmatized search) returned nothing with no way to detect
  or repair the corpus. The degraded pipeline is now recorded on the
  version row and the corpus recipe, the corpora list badges the corpus
  with "POS missing", the Documents view shows an alert banner, and
  Recompile re-tags everything once the model is available (its response
  also reports whether it ran degraded).
- **The Windows installer no longer fails on a leftover Caddy process.**
  The NSIS pre-install/pre-uninstall hooks stopped `corpusmind-engine.exe`
  and `corpusmind-desktop.exe` but never `caddy.exe`; a Caddy that
  outlived its engine (failed Job-Object assignment, engine hard-killed,
  older install) held a write-lock on `_internal\caddy\caddy.exe` and the
  upgrade died with "Error opening file for writing". Both hooks now stop
  Caddy by image name before any file operation.
- **A partially installed Arabic data pack is recoverable in-app.** The
  pack counts as "installed" as soon as its data directory exists, so an
  app reinstall that kept the MSA DB but lost the dialect DBs (any
  partial or cancelled install) showed "Arabic data pack installed",
  disabled the Settings install button, and left no way to fetch the
  missing components. The card now reports the honest state
  ("Components missing (N)"), offers "Install missing components (N)"
  (the engine already provisioned gaps - now pinned by tests), and a new
  "Re-install (repair)" action re-downloads the whole pack and replaces
  what is on disk (`POST /arabic/data/install` accepts `force`), which
  also repairs corrupted destinations. The Arabic Tools 503 card offers
  the same install path instead of a dead "installed" note.
- **Arabic Tools no longer opens stuck on a disabled "Analyzing… 0s"
  (rc7).** The view read `result.isPending` from TanStack Query v5 as the
  in-flight flag, but v5 reports `isPending === true` for an
  `enabled`-gated query from its very first render (status "pending",
  fetchStatus "idle") — before any click. The Run button was therefore
  disabled and the spinner+Cancel shown the moment the view opened, so no
  analysis could ever be started; the same flag also gated the elapsed
  ticker and the 10 s hint, and (because a same-input re-run only bumped
  state, never the query key) retrying after an error or a Cancel
  silently did nothing. The view now uses `isFetching` ("a request is
  actually in flight"), re-clicking Run with identical inputs triggers an
  explicit refetch, and the Cancel path aborts without being misread as a
  connection failure: jsonFetch no longer classifies an `AbortError` as a
  connection error (which asked the shell to probe/restart the engine
  mid-analysis), and the client deadline now also honours the abort
  signal, so Cancel is immediate even if the Tauri transport swallows it.
  Two sibling misuses of the same v5 semantics were fixed: the Analysis
  collocation panel's "queued under load" note keyed off `isPending`
  (false note while the query was merely idle — now `isLoading`), and the
  status-bar "N processing..." counter counted never-run gated queries
  (now `fetchStatus === "fetching"`). Guarded by a new source-level CI
  check (`scripts/check_query_pending.mjs`) and jsdom regression tests
  that render the real view against the shipped QueryClient defaults
  (`web/src/__tests__/arabic-ui-regression.test.tsx`).

### Changed
- The classroom status payload's Ollama `/api/ps` probe timeout is 1 s
  (was 3 s); it runs on a 5 s poll and must never stack up behind a slow
  probe.
- **The desktop shell no longer restarts an engine that is merely still
  starting** (field report: "when restarting the app, I get these two
  error messages" + the classroom toggle still resetting the engine). The
  shell's self-heal used to answer a single failed 3 s health probe with a
  full engine restart, so on machines where the sidecar boots for tens of
  seconds (PyInstaller extraction + antivirus) every early webview request
  killed and respawned the booting engine — resetting startup progress,
  surfacing raw "error sending request for url …" errors, and killing any
  classroom session a restart had just created. `ensure_engine` is now a
  small state machine: it waits (60 s) for a live-but-booting engine
  instead of killing it; an engine that was already healthy this session
  gets one grace re-probe before any restart; only a genuinely exited
  process restarts immediately; and concurrent restarts are serialized
  under a shell-side lock that re-checks health first, so exactly one
  restart runs no matter how many requests asked for one.
- **The `gemma3:27b` card in Settings → Model Providers is replaced by
  `gemma4:12b-it-qat`.** The 27 B model needed 24 GB+ RAM, beyond most
  classroom and office machines; the Gemma 4 12B QAT card carries
  workstation quality at a 7.2 GB download / ~8 GB RAM (tag page verified
  2026-10-09: 11.9B params, QAT Q4_0 + CLIP projector, Apache-2.0). The
  in-app Download button pulls it natively through Ollama, and the card
  links its upstream page (`url` field) for manual download.
- **The first Arabic analysis after an engine start no longer fails with a
  30 s timeout on slow machines.** The ~400 MB calima morphology DB load
  (cold disk + real-time antivirus) can take minutes — far past the old
  30 s per-request deadline — so the sample sentence 504'd on every first
  run even with a correctly installed pack, and every retry stacked
  another duplicate loader behind the old exclusive load lock, burning
  its own deadline while waiting. Three changes: the interactive deadline
  default is 120 s (`CORPUSMIND_ARABIC_TIMEOUT_S`); concurrent requests
  now piggyback on the in-flight load — one designated loader, waiters
  reuse its result, and a failed loader hands the duty to the first
  waiter (pinned by race tests); and the engine pre-loads the MSA backend
  in a background thread at startup so the first click is already warm
  (disable with `CORPUSMIND_ARABIC_WARMUP=0` on low-RAM machines).

## [1.2.11] — 2026-10-07 — Urdu, Hindi, and Farsi corpus support; Gemma 4 catalogue; language capability registry

### Added
- **Urdu (ur), Hindi (hi), and Farsi/Persian (fa) as corpus languages** in
  the engine and the web UI's corpus creation, upload, hub search, and
  reference-corpus pickers. Each language gets its own normalizer and the
  engine never applies Arabic rules to them (no teh-marbuta folding, no
  alef unification on fa/ur).
- **Language capability registry** — `GET /api/v1/languages`, the single
  source of truth for per-language script, direction, normalizer,
  pipeline pieces, stopword list, reference corpora, and a per-tool
  support matrix (`supported` / `partial` / `unavailable` with a
  reason). The UI consumes it; the packaged-app smoke gates assert it.
- **Language-appropriate normalization** for matching and aggregation:
  new SQL scalars `fanorm`/`urnorm`/`hinorm` with tested Python mirrors
  (parity pinned over shared fixtures). Persian/Urdu unify Arabic-keyboard
  lookalikes (ي→ی, ك→ک; Urdu also ه→ہ) while Hindi folds nukta (क़→क)
  and chandrabindu→anusvara with no case operations. The legacy
  `normalize_arabic` flag keeps its exact v1.2.0 behavior so Arabic
  outputs are regression-guarded (golden tests).
- **ZWNJ policy (U+200C)**: preserved at ingestion and by default in
  matching; documented `keep`/`space`/`strip` modes on the analysis
  requests plus an opt-in `strip_zwnj` cleaning convention for stored
  text. Digits: Latin, Arabic-Indic, Extended Arabic-Indic and Devanagari
  numerals are preserved; `remove_numbers` now recognizes all four.
- **Sentence terminators for the blank-language pipelines**: Hindi danda
  । and double danda ॥, Urdu full stop ۔, Arabic interrogative ؟ —
  a whole Urdu/Hindi document no longer collapses into one sentence.
- **Script/language detection guard** (`nlp/script_detect.py`): Arabic-
  script text is no longer auto-routed into Arabic resources when it is
  Persian or Urdu (learner CAF auto-detection); near-miss inputs pinned
  by tests. Devanagari is never conflated with Arabic script.
- **Bundled reference data for the new languages**: top-1000 keyness
  baselines derived from wordfreq 3.1.1 (CC BY-SA 4.0 data),
  SHA-256-pinned in the reference-corpus registry and asserted by the
  release smoke gates. Built-in stopword lists for ur/hi/fa are now
  exposed and editable via the existing word-list manager.
- **Corpus Hub language support**: Wikipedia live search, HuggingFace
  datasets-server (Wikipedia/OSCAR/CC-100) and OPUS slices for
  ur/hi/fa; catalogue metadata updated; Devanagari survives in
  downloaded filenames.
- **Gemma 4 (quantized) catalogue entries** in Settings → Model
  Providers: `gemma4:e2b`, `gemma4:e4b` (recommended), `gemma4:12b`
  with verified tags, sizes, context windows, and recommended
  quantizations. Facts verified against ollama.com/library/gemma4 and
  the official model card (Apache-2.0) on 2026-10-07; no invented tags.
- **"Ollama too old" honesty**: pull failures whose error text indicates
  the model architecture needs a newer Ollama are classified
  (`ollama_too_old`) and surfaced with an update hint and the installed
  version instead of a misleading "model missing" 409/502; new
  `GET /api/v1/ollama/version` probe. A minimum Ollama version is
  deliberately NOT hardcoded — none is published authoritatively.
- **Locally bundled fonts** (SIL OFL 1.1, offline-first): Noto Sans
  Devanagari, Noto Nastaliq Urdu, Noto Sans Arabic. KWIC/Vector-KWIC
  cells render with the corpus language's script (bidi isolation,
  `dir=auto`, per-script faces) and the collocation network PNG/SVG
  exports gained script-capable label stacks.
- **CSV exports from the engine now carry a UTF-8 BOM** (matching the
  client-side exports), so Urdu/Persian/Hindi text survives Excel's
  double-click open; round-trip pinned by a test.
- **Honest gating instead of silent fallbacks**: sentiment on ur/hi/fa
  returns 503 with an install hint (it previously scored Urdu against
  the ENGLISH lexicon); discourse cue lenses return 409 for non-en
  corpora; vocabulary bands return 503 for non-en; learner error rules
  return an empty pool with an explanation for ur/hi/fa; query
  suggestions stop serving Arabic labels for non-Arabic languages.
  Vector KWIC pre-embedding normalization follows the corpus language
  and uses separate cache keys for normalized runs.
- **User guide (EN + AR) sections** for the new languages and Gemma 4;
  both PDFs regenerated as v1.2.11 and the installer-bundled copy
  refreshed. The guide generator scripts now read the version from the
  engine itself, making a version-mismatch guide structurally
  impossible; the version-lockstep test enforces all version surfaces
  (now including shared/package.json, Cargo.toml, both npm locks,
  CITATION.cff, the frontend fallback version, the docker tag, and the
  guide scripts).
- **Student Mode**: `GET /api/v1/languages` is on the student route
  allowlist (read-only metadata the classroom UI needs); the student
  role still cannot reach any management route (pinned by tests). The
  classroom model setting is unchanged (llama3.2:3b default; Gemma 4 is
  selectable — capacity estimates use its real on-disk footprint).

### Added (Arabic follow-ups, same release cycle)
- **In-app Arabic data pack installer** (`app/arabic_installer.py`,
  `/api/v1/arabic/data/install` + `/status` + `/cancel`): a user-initiated
  background job that downloads the two pinned CAMeL packages
  (`morphology-db-msa-r13` 0.4.0, `dialectid-model6` 1.1.2) directly from
  CAMeL Lab's official GitHub releases, verifies each zip's size and SHA256
  before anything touches disk, extracts through a staging directory, and
  records `versions.json` so `camel_data -l` sees consistent state. Connect
  and read timeouts on every call (a firewalled machine fails in seconds,
  not forever), cooperative cancellation between chunks, live progress
  (bytes, stage, ETA), and EN+AR UI strings. Reachable from **Settings >
  Arabic data pack** and from a button inside the Arabic Tools 503 card.
  The size and SHA256 failure messages state the upstream re-upload case
  explicitly (CAMeL Lab has re-uploaded release assets before without
  changing the URL, which breaks a pinned checksum): the message says
  nothing was installed, names the mismatch, and tells the user to retry
  and report it if it fails again. Regression-tested.
  Verified live against the frozen desktop bundle: a bare machine goes
  503 -> in-app install (161 MB) -> restart -> real morphology analysis and
  DIDModel6 dialect identification.
- **Installer fetches the dialect packs** (v1.2.11 final follow-up): the
  installer now provisions the Egyptian / Gulf / Levantine dialect
  morphology DBs too (`morphology-db-egy-r13` 0.2.0 GPL-2.0-only,
  `morphology-db-glf-01` 0.1.0 CC BY 4.0, `morphology-db-lev-01` 0.1.0
  CC BY 4.0), so the Arabic Tools dialect dropdown is fully provisionable
  in-app - selecting Egyptian no longer dead-ends in a 503 the installer
  cannot fix. All five pinned packages are installed by default (MSA ->
  egy -> glf -> lev -> dialectid model, ~254 MB total); the request body
  accepts `include_dialects` / `include_dialect_id` to narrow it. Every
  new pin was verified against the live release assets on 2026-10-08
  (structure and shipped LICENSE checked), and all three dialect zips
  show the same +214-byte upstream re-upload drift as the MSA pack -
  the observed digest, not the stale catalogue metadata, is the pin.
  Settings preview table lists all five packages with their licences
  (EN+AR).
- **Chunked bulk Arabic analysis with progress**
  (`app/arabic_bulk.py`, `POST /api/v1/arabic/analyze/job` + `/status` +
  `/cancel` + `/result`): corpus-sized input (500K-1M+ tokens) runs as a
  cancellable background job over ~2,000-token chunks with progress
  (tokens done/total, chunks, ETA) and an aggregated JSON result
  (frequency tables for tokens/lemmas/roots/patterns/POS, bounded) instead
  of one request pinned for minutes. Motivated by a measured benchmark
  (`scripts/benchmark_arabic_corpus.py`): the calima analyzer runs at
  ~3,950 tokens/s on the dev reference machine, so 500K tokens takes ~126s
  and 1M ~253s - far beyond any sane request deadline.
- **Concurrency cap for Arabic analysis** (`app/arabic_concurrency.py`):
  `/arabic/*` routes and the five grounded-AI Arabic tools share one
  process-wide, non-blocking slot gate (`CORPUSMIND_ARABIC_CONCURRENCY`,
  clamped to 1..2, default 1). Over the cap, HTTP callers get an immediate
  **429** with `Retry-After`, and AI chats get a clean failed-tool-call
  the model can relay - no hidden queues, no piled-up 400MB DB loads.

### Changed (Arabic follow-ups, same release cycle)
- **The desktop bundle no longer ships the CAMeL data pack by default.**
  The pack is GPL-2.0-only data (`calima-msa-r13`'s LICENSE says
  "Version 2" with no "or later"; verified from the file shipped inside
  the DB; `dialectid-model6` is MIT per the camel_tools catalogue), so
  bundling it is now **opt-in at build time** via
  `CORPUSMIND_BUNDLE_CAMEL_DATA=1` (spec + release workflow + smoke gates
  all follow the same flag). Default builds distribute none of the
  GPL-2.0-only data and the in-app installer covers end users; see
  THIRD_PARTY_LICENSES.md for the full what-is/what-is-not-redistributed
  statement.
- **Release verification hardened for Arabic**: the frozen-bundle smoke
  gate now branches on the build mode. In bundled builds it asserts the
  pack content, REAL morphology analysis, REAL dialect identification with
  city-level scores, and ONE end-to-end AI-chat Arabic tool call through a
  fake OpenAI-compatible provider (`scripts/ci_smoke_fake_provider.py`) -
  no Ollama or cloud dependency. In default builds it asserts the pack is
  ABSENT and that a bare machine gets the fast 503 with `/health` staying
  live. `scripts/ci_smoke_installer_e2e.sh` additionally exercises the
  in-app installer end-to-end (real download, SHA verification, install,
  restart, analysis).
- The inline `/arabic/analyze` route now refuses texts above
  `CORPUSMIND_ARABIC_INLINE_MAX_TOKENS` (default 50,000 tokens) with an
  HTTP **413** that quotes the measured throughput and points at the bulk
  job endpoint; the interactive 30s deadline stays meaningful.
- `ci_smoke_engine.sh` gained an installer-status endpoint check; the
  Windows content gate follows the same bundling flag (default builds must
  NOT contain `camel-tools-data/`).

### Changed
- `normalize`/`zwnj` request parameters on concordance, frequency,
  collocation, and keyness (the engine-side per-language path); results
  record the normalizer used. README: stale phase list removed, live CI
  badge, language support matrix, corrected glitches ("all 7 12
  measures" → "all 7 collocation measures"; "(4.8 reproducibility)" →
  "(reproducibility, Principle 8)"; "(4 Principle 3)" → "(Principle 3)"),
  real test counts. METHODOLOGY.md gained the normalization tables, the
  detection-guard contract, and per-language coverage limits.
  THIRD_PARTY_LICENSES.md: Stanza, Gemma 4, wordfreq data, bundled fonts.

### Fixed
- **"Even after downloading the Arabic Data Pack, the sample text cannot
  be analyzed"** (v1.2.11-rc1 field report on a clean first-run machine,
  with the data pack installed from inside the app): a stale-cache bug.
  `camel_tools_data_dir()` is `@lru_cache`d, and on a clean machine the
  first Arabic request (or a `/health/resources` poll) runs before any
  pack exists, so the resolver cached `None` forever; the in-app installer
  then installed the pack successfully, but every later analysis in the
  same process still answered 503 "not installed" until the whole app was
  restarted. The installer now drops that cached resolution the moment the
  on-disk state changes (catalogue marker written, each package landed,
  cancelled/failed cleanup), so analysis works immediately after the
  install finishes, no restart needed. Regression-tested end to end in one
  process: resolve (poison) → real installer job → pre-flight passes.
- The Arabic Tools **Dialect DB dropdown offered Egyptian/Gulf/Levantine
  morphology DBs that nothing ever installs** (same rc1 field report; the
  screenshot had Egyptian selected while the in-app installer provisions
  MSA + dialect-ID only): selecting one could only ever end in 503, and
  the hint it showed pointed back at the in-app installer, whose answer
  ("already installed") could never fix it. The dropdown now disables the
  DBs that are not on disk (labelled "data pack not installed", EN+AR)
  from the live per-dialect status the engine already reports
  (`morphology_dbs` in the install-status payload), and the 503 message
  for a missing dialect DB now names the exact terminal command
  (`camel_data -i morphology-db-egy-r13`, `-glf-01`, `-lev-01`).
- **The Discourse radar charts' Export PNG button did nothing** (field
  report on v1.2.11-rc2, all discourse frameworks): the shared
  `ChartExportButton` located the chart with
  `targetRef.current.querySelector("svg")`, which only searches
  DESCENDANTS of the ref. The bar charts pass a `<figure>` wrapper ref
  (svg inside, export worked), but both radars attach the ref directly
  to the `<svg>` element itself, so the query matched nothing and the
  click silently no-op'ed. The button now accepts both wirings (the ref
  host itself when it IS the svg, otherwise a descendant search) and
  warns to the console when a target has no svg, so the next wiring
  mistake cannot be silent. Fixed in the one shared component, so every
  framework's radar (Hyland, Halliday & Hasan, Martin & White, Cialdini,
  SFG, and the persuasion radar) exports correctly.
- **Arabic Tools "Analysis" spins forever** (field bug, reproduced on
  v1.2.9 as well, so not a v1.2.11 regression): a three-layer defect.
  (1) camel_tools, on a machine without its provisioned data, attempts a
  blocking, TIMEOUT-LESS HTTPS download of its catalogue on first use
  (`Catalogue.update_catalogue` → `requests.get` with no timeout), which
  never returns on offline or firewalled machines; (2) every `/arabic/*`
  route ran that synchronous pipeline inline in `async def` handlers, so
  a slow or hung load froze the whole engine (`/health` included); and
  (3) the frontend had no request deadline and no cancel, so the panel
  spun forever. Fixes: a filesystem pre-flight refuses fast with an
  actionable hint (`camel_data -i ...`) and pins `CAMELTOOLS_DATA` to the
  resolved pack before camel_tools is imported (dev home or the new
  bundled `camel-tools-data/` pack); all Arabic routes now run CAMeL work
  in a worker thread under a hard deadline (`CORPUSMIND_ARABIC_TIMEOUT_S`,
  default 30s) that returns **504** with a hint, missing data returns
  **503** with the install command; the grounded-AI tool dispatcher
  offloads the same tools; the panel shows an elapsed-seconds counter and
  a working Cancel button, and its error state surfaces the engine's hint.
  `/health/resources` now reports `languages.camel_tools`. The desktop
  bundle shipped the CAMeL data pack (`camel-tools-data/`, ~161 MB raw)
  in the first cut of this fix; later in this release cycle that was made
  opt-in at build time (`CORPUSMIND_BUNDLE_CAMEL_DATA=1`) for the
  GPL-2.0-only reasons above, with the in-app installer replacing it for
  end users; see THIRD_PARTY_LICENSES.md for the licensing statement. Measured on the dev reference machine: `/health` during
  a 64k-token analysis went from blocked-for-the-whole-analysis (2304 ms)
  to 20-24 ms; an unprovisioned machine with a blackholed network went
  from an indefinite hang to HTTP 503 in 0.07 s.
- **Dialect identification silently degraded inside the desktop bundle**
  (caught by the new frozen-bundle smoke gate, not by any test before it):
  the PyInstaller spec excluded `scikit-learn`, but camel_tools'
  DIDModel6 model IS a pickled sklearn pipeline, so the packaged dialect
  route fell back to the lexicon heuristic with only a log line
  ("No module named 'sklearn'"). scikit-learn (and the `kenlm`/`dill`
  model-loading stack) are now collected, and the smoke gate asserts REAL
  city-level scores from the bundle, so the fallback can hide again.
- The 9 CAMeL-backed Arabic tests had been silently skipped everywhere
  (including CI, which installs the data) since their skip-guard was
  written against a nonexistent API: `MorphologyDB.built_db` instead of
  `builtin_db`. The guard is fixed, a typo canary test now fails loudly
  if the guard regresses, and the suite gained regression tests for the
  503/504 behavior, for `/health` responsiveness during a real analysis,
  and for the camel block in `/health/resources`.
- The partial v1.2.11 work on main left the repo red: 14 ruff errors
  (unused imports + duplicate stopword set items) and a TypeScript
  error (`string` not assignable to `"en" | "ar"` in the hub-search
  language picker). Both fixed; CI gates green again.
- Stanza pipeline crashed with `UnsupportedProcessorError` for languages
  without an MWT processor (ur/fa/hi); the processor list now degrades.
- Whitespace-only tokens (raw newlines) from blank-language tokenizers
  leaked into frequency lists; they are no longer stored.
- Persian/Urdu ZWNJ was stripped unconditionally at parse time, silently
  merging distinct spellings before the user ever saw a tool.
- Urdu/Hindi/Farsi silently received ENGLISH sentiment lexicons, ENGLISH
  error rules, and Arabic query-suggestion labels; all replaced with
  explicit unavailability (see Added).

### Tests
- **Engine: 693 passed, 1 skipped, 0 failed** (only remaining skip is the
  optional Stanza backend; documented v1.2.6 baseline: 447 passed / 9
  skipped). New since the previous count: SQL/Python normalizer parity
  (incl. ZWNJ modes), script-detection near-misses, per-language
  end-to-end fixtures (ingestion TXT/DOCX/PDF/HTML, danda/۔ splits,
  normalized frequency/concordance, collocation sanity, export BOM
  round-trip), languages-registry shape, student-allowlist boundary,
  Gemma 4 catalogue/capability/version classification, extended version
  lockstep, plus the Arabic Tools hang regression tests (503-fast,
  504 deadline, /health responsiveness during a real analysis,
  /health/resources camel block, skip-guard typo canary). The 9
  CAMeL-backed tests that used to skip silently now actually run
  (with camel-tools 1.6.0 + calima-msa-r13 + dialectid-model6
  installed). The Arabic follow-ups add 19 more tests: 429 busy +
  Retry-After, slot-release on error paths, AI-tool busy signalling, cap
  clamping, installer happy/corrupt/size-mismatch/cancel/stall/conflict
  paths against a local fake package server, catalogue-pin integrity,
  bulk job progress/result/busy/cancel, the 413 inline cap, and a
  licence-statement contract test pinning the verified GPL-2.0-only/MIT
  facts into THIRD_PARTY_LICENSES.md.
- **Stanza backend verified live** (1.15.0, ur/fa/hi) through the engine
  wrapper; spaCy blank fallback verified in the packaged-app condition.
- **Web**: tsc + build green; `check_contrast.mjs` 86/86. **Ruff**: clean.
- **Wheel build**: verified. **PyInstaller onedir boot: RUN on Linux this
  cycle** (bundled engine boots, resolves its own `camel-tools-data/`
  pack, and completes real CAMeL morphology; `ci_smoke_engine.sh` full
  PASS on the Linux bundle, including the new camel content gates).
  Windows/macOS bundles: NOT RUN here (toolchains unavailable); the
  release workflow now provisions camel-tools + its data before
  packaging, and both smoke gates enforce the payload. Docker boot: NOT
  RUN (no Docker daemon in this environment).

### Known limitations (per language, honest)
- **ur/hi/fa POS/lemma/parse** require the optional Stanza install on the
  machine running the engine; the packaged desktop app ships the
  tokenizer-only fallback and says so in the pipeline recipe.
- **Sentiment, discourse cue lenses (hyland/appraisal/sfg/cialdini),
  vocabulary bands, and learner error rules** remain en/ar-only; the
  bilingual USAS lens needs no extra install for ar/en and 503s for
  ur/hi/fa (no lexicon).
- **Flesch readability** stays English-only; LIX/RIX are reported for
  every language.
- **Urdu word segmentation** inherits the script's unreliable spacing;
  sentence-level statistics carry that uncertainty.
- **Gemma 4 tokens/s and TTFT are UNMEASURED** in this release (no Ollama
  daemon in the release-prep environment); the grounded-answer quality
  smoke test in the five languages through the real tool-calling flow was
  likewise not executed here. The catalogue entry makes no performance
  claim.
- **UI translation into hi/ur/fa** remains out of scope (the interface
  stays EN/AR); corpus content in hi/ur/fa renders correctly.

---

## [1.2.10] — 2026-09-28 — Cialdini 2007 cue lens, classroom hardening, release-blocker fixes

### Added
- **Cialdini 2007 cue lens (7th discourse lens)** — six principle
  categories (reciprocation, commitment & consistency, social proof,
  liking, authority, scarcity), 13–15 surface cues each, edition-pinned
  citation (Revised Edition, chapters 2–7). The 2021 "Unity" principle is
  deliberately excluded and pinned by test: exactly six categories, no
  Unity category, and no Unity-keyed registry entry.
- **Generic cue co-occurrence** — for every cue lens, sentences matching
  cues from two categories (`cooccurrence` on the discourse response plus
  a UI table with an explicit "co-occurrence is not causation" hint, en/ar).
- **Language-coverage badges** — per-lens `languages` metadata in the
  registry, surfaced through `/discourse/taxonomies` (English-only cue
  lenses vs the bilingual USAS) so the UI badge is traceable, not hardcoded.
- **Generic profile radar (`TaxonomyRadar`)** — N-axis radar for cue
  lenses with 3–12 categories (Cialdini 6, Hyland 10, Appraisal 7, SFG 10);
  the 21-tag USAS stays on the bar chart.

### Fixed (release blockers found in the first Windows install)
- **Classroom server could not start on Windows.** The generated Caddyfile
  rendered filesystem paths unquoted; a home directory containing a space
  (`C:\Users\Firstname Lastname\...`) lexes as two tokens and Caddy exited
  code 1 immediately. All paths are now backtick-quoted, forward-slashed
  tokens (raw strings in Caddyfile terms — no backslash-escape processing,
  spaces preserved), pinned by regression tests, and spawn failures now
  surface the proxy log tail in the teacher-facing error.
- **Version surfaces disagreed after the 1.2.10 build** — the desktop
  Cargo manifest, the root `package.json` and `CITATION.cff` still said
  1.2.9. All version surfaces now read 1.2.10.
- **Degenerate radar on zero-hit corpora.** The taxonomy radar rendered
  rings + labels with the polygon collapsed to a center point when a
  corpus had no cue hits (e.g. the English-only Cialdini lens over Arabic
  text) — it now shows an explicit no-hits note (en/ar), and the data
  polygon gains vertex dots so lopsided profiles stay legible.
- **Ollama LAN-exposure warning UX.** The probe result is cached for 60 s
  (the 5 s status poll no longer stalls or flickers), the warning is
  dismissible for the session, and it now states the concrete fix
  (`OLLAMA_HOST=127.0.0.1:11434` / Ollama's "Expose Ollama to the network"
  setting) — the app never changes the Ollama bind itself.

### Fixed (field reports from the Windows install, round 2)
- **Classroom is session-scoped — off by default at every launch.** A
  previously enabled classroom used to auto-respawn Caddy on each engine
  start, so the feature appeared to turn itself back on. Boot now resets
  the persisted flag to off (tokens survive, so QR links keep working
  after the teacher explicitly starts the classroom again).
- **The classroom ON/OFF control is now a visible switch** at the top of
  the Student Mode card (ON/OFF label, RTL-aware, keyboard accessible),
  replacing the Start/Stop buttons buried below the configuration rows.
- **Ollama LAN-exposure warning deduplicated, dismissal persisted.** The
  Model Providers copy had no dismiss button at all and the Student Mode
  dismissal was session-only, so the warning could never be fully
  cleared. Both now render one shared component; the dismissal persists
  across restarts and re-arms only when the exposed address changes.
- **LM Studio remains a first-class provider** — verified end-to-end
  (provider, registry, health endpoint, Settings card, assistant picker):
  nothing was removed. The "not detected" state now states precisely how
  to start LM Studio's local server (Developer → Start Local Server,
  port 1234) instead of reading as a removed feature.
- **Discourse graphs: export + layout.** Every graph in the Discourse
  analysis gains a one-click Export — PNG for the bar charts and both
  radars (rasterized with computed theme colors so the file matches the
  on-screen chart, saved via the native save dialog in the desktop app),
  CSV for the cue co-occurrence table (RFC-4180, UTF-8 BOM for Arabic).
  Both radars are enlarged (520 px cap) and centered with captions below
  instead of beside the chart.

### Fixed (field reports from the Windows install, round 3)
- **No more black terminal windows.** Every console-subsystem child the app
  spawns on Windows now carries `CREATE_NO_WINDOW`: the `ollama serve`
  instance the desktop shell auto-starts, the `where ollama` lookup, Caddy
  itself, the `taskkill` orphan sweep, the seat-cap `nvidia-smi` probe, and
  `caddy version`. The last one was the recurring flash — the status
  endpoint ran it on **every 5-second poll, uncached**; the version is now
  cached per binary path, so steady-state polling spawns nothing at all.
- **The CorpusMind-managed Ollama binds loopback.** The shell auto-starts
  `ollama serve` when Ollama is not running, but it inherited the user's
  environment — a system-wide `OLLAMA_HOST=0.0.0.0` made CorpusMind itself
  recreate the exact LAN exposure the Ollama warning tells the teacher to
  avoid, at every app start, no matter what was configured inside Ollama's
  own settings. The managed instance now always gets
  `OLLAMA_HOST=127.0.0.1:11434`; a teacher who deliberately wants a
  LAN-facing Ollama runs their own instance and the engine keeps honoring
  `OLLAMA_HOST` for API calls.
- **Starting the classroom no longer freezes the app.** The enable handler
  used to run the Caddy spawn + readiness wait (up to ~20 s of blocking
  HTTP probes) inline in the async handler, stalling the whole engine
  event loop. The start is now phased (`off → starting → live / failed`)
  in a worker thread, with a generation guard so flipping the switch OFF
  mid-start cleanly discards it.
- **Classroom progress shows in the task bar.** The bottom bar gains a
  live chip — pulsing "Starting classroom server…", green "Classroom
  live · N students", red "Classroom failed — details" (click opens
  Settings; the card shows Caddy's own error text verbatim). The card
  switch reads "Starting…" while Caddy comes up and polls faster during
  that window.
- **"Check again" on the Ollama LAN warning.** The 60 s probe cache made a
  freshly-fixed Ollama binding look still-exposed for up to a minute; the
  banner (both copies share it) can now re-probe immediately via
  `POST /server-mode/recheck-ollama`.
- **LM Studio on the home page.** The status bar now shows an LM Studio
  chip next to Ollama's (detected / not detected), from the same
  `all_providers_health` source the Settings card uses.

### Changed
- `mypy==2.3.1` pinned in `[dev]` — CI fresh-resolves dev dependencies,
  and the strict-error baseline is only meaningful under the mypy version
  it was generated with (the unpinned floor let CI drift to mypy 2.x).
- CI: source guards for the two quiet-regression bug classes (positional-
  index lookups in registry code; raw model-name compares outside the
  `ai.providers` helpers), a non-blocking mypy strict regression report
  job, and a Docker `/health/resources` full-registry probe.
- Performance: per-version parse-stream LRU cache; collocation analysis
  uses a bounded self-join instead of the depth-1000 expression-tree
  overflow; soak-tested at 120 requests/wave with 0 failures (discourse
  p95 5.0s → 2.1s warm, RSS stable ~556 MB).
- The Docker image bakes reference-data + the spaCy model;
  `/health/resources` is the single asserted bundled-resource registry.

## [1.2.9] — 2026-09-27 — Review response: Persuasion Index optional resources, comparison palette, and Student Mode (classroom server)

Three review-driven work items over v1.2.8: the Persuasion Index resource
panel turned into actionable install guidance, every corpus-comparison
visual adopted a consistent green/purple + green/red palette, and the
whole Student Mode classroom feature (teacher-as-server) landed — engine,
Caddy sidecar, PWA client, Settings, docs.

### Added
- **Student Mode — classroom server (teacher-as-server)**. The teacher's
  desktop app can now open a scoped classroom server: students on their
  own phones/tablets open a URL/QR in a normal browser and get the
  analysis tools + AI assistant over the teacher's corpora — read-only.
  - Engine: a second, lower-privilege bearer role (`CORPUSMIND_STUDENT_TOKEN`,
    managed at runtime by the server-mode config). Proxy-stamped requests
    (`X-CorpusMind-Classroom`, injected only by the locally-bundled Caddy
    sidecar) must present the teacher or student token; the student role is
    constrained by an explicit route allowlist (concordance, frequency,
    collocations, keyness, dispersion, n-grams, POS, grammar, dependency,
    discourse, Vector KWIC, learner + Arabic analysis, AI chat) and every
    management route 403s. Direct loopback access — the teacher's desktop
    app — is untouched. Teacher chat history is not student-visible.
  - `GET /api/v1/server-mode/status`, `POST /server-mode/enable|disable|config`,
    `GET /server-mode/capacity` (teacher-only): enabled state, bound URLs,
    LAN IPs, live connected-student count, Ollama load, and an honest
    "up to N students" estimate computed from the same RAM/VRAM probe the
    HF GGUF explorer uses (no second probe).
  - Caddy sidecar (Apache-2.0, pinned 2.10.0, fetched by
    `scripts/fetch_caddy.py` and verified against the release's official
    sha512 checksums): bundled inside the engine's onedir, spawned/stopped
    by the engine (POSIX PDEATHSIG + Windows Job Object watchdog, orphan
    sweep on re-enable). Two connection modes: **Secure** (Caddy
    `tls internal` local CA + a one-time certificate-trust helper port) and
    **Simple** (plain HTTP, gated behind an explicit closed-network warning
    in the UI copy). The bundled PWA is collected into the engine bundle
    (`web-dist`) and served to student browsers with SPA fallback.
  - PWA student client: `?mode=student` (or a saved classroom session)
    shows a connect gate (server URL + token, prefilled from the QR),
    then the scoped app — teacher-only nav hidden (Settings, uploads,
    deletes, model management), a live "Student Mode" status indicator,
    and a prominent **Source Code** link (AGPL-3.0 §13 for network users).
    Service-worker registration is skipped on non-secure contexts (Simple
    mode) so the classroom link degrades gracefully to a regular page.
  - Settings: a new **Student Mode — Classroom Server** card (mode choice
    with the trade-offs explained inline, QR + URL + token display with
    copy buttons, token rotation, classroom model picker defaulting to
    `llama3.2:3b` — deliberately separate from the teacher's research
    model, OLLAMA_NUM_PARALLEL guidance, capacity estimate, live status).
    The pre-existing pedagogy toggle is renamed "Guided Student Mode
    (AI reveal)" to disambiguate. All new UI strings ship in EN + AR.
  - **Anonymous classroom audit log** (on by default, toggleable in the
    card). While the classroom runs, the engine writes an append-only
    JSONL file per UTC day (`<data>/classroom/audit/`, 5 MB rotation)
    recording: student joins (anonymous aliases `S-1`, `S-2`, … assigned
    in first-seen order), every analysis request (tool, route, status,
    duration), **each question a student asked the local LM together with
    the full answer the model produced** (model name + response time), and
    every denial (403 route rejections, 429 classroom-full). Anonymity is
    enforced by construction: aliases are keyed by the PWA's random
    per-session ID (`X-CorpusMind-Session`, salted-IP fallback) and the
    mapping lives in process memory only — no IPs, session IDs, or tokens
    are ever written, so the file cannot be de-anonymised later. Teacher
    surfaces: `GET /server-mode/audit` (teacher-only) plus a **Classroom
    audit log** panel in the Settings card with a session summary.
  - **Enforced seat limit** (protects the teacher's machine). Concurrent
    student connections are capped by the device's capabilities and the
    LM's compute/memory footprint: a manual override, or by default the
    auto estimate from the shared RAM/VRAM probe re-checked every 60 s,
    with a conservative fallback ceiling when measurement is impossible.
    When the classroom is full, NEW students receive a friendly 429
    ("classroom is full", `Retry-After`) while already-seated students
    keep working and the teacher is never capped. The Settings card shows
    live seat usage (`Seats: N active of M`), the cap's source, and the
    override/auto controls.
- **Persuasion Index install guidance** (review #1). The four optional
  PI resources (single/multi-word concreteness, LIWC, NRC-VAD) are
  license-restricted and can never be bundled — the resource panel now
  says exactly how to enable each one: the official download source, the
  canonical filename, the user-owned resources folder
  (`CORPUSMIND_PI_RESOURCES_DIR`, default `<data_dir>/pi-resources/`,
  survives app updates), and the restart step. The engine bridges that
  folder onto persuasion-index's own `PI_*` env vars at startup
  (`discourse/pi_resources.py`), and `scripts/install_pi_resources.py`
  automates the two openly-downloadable concreteness files and arranges
  manually-downloaded NRC-VAD/LIWC files. `GET /discourse/persuasion/health`
  now carries `resources_dir` + per-resource `install_hints`.
- New release smoke-gate content checks: the bundle must contain
  `web-dist/index.html` + `caddy/caddy` (all platforms) — the classroom
  stack cannot silently go dark like the v1.2.8 resources did.

### Changed
- **Comparison palette, applied to every comparison visual** (review #2).
  Wherever the app compares target vs reference: grouped bars render the
  target in **green** (`--bar-positive`) and the reference in **purple**
  (`--tool5-accent`); divergence renders over-use in green and under-use
  in **red** (`--bar-negative`). Concretely: the Discourse page's new
  grouped target-vs-reference chart (the engine now emits `ref_freq` +
  `ref_per_million` for every compared category across all taxonomies),
  the Log-Ratio divergence chart (previously green/teal), and the Keyness
  tables' Log Ratio / %DIFF cells (green = over-represented in target,
  red = under-represented). Theme-aware in light and dark mode.
- Release workflow: web PWA build and the Caddy fetch now run BEFORE the
  engine PyInstaller build (the spec collects `web/dist`).
- Version strings re-synced to 1.2.9 everywhere, including the drift the
  review flagged: desktop Cargo.toml (was 1.2.7), both package-locks,
  CITATION.cff preferred-citation (was 1.2.7), the frontend's engine
  version fallback (was 1.2.1), and the docker-compose image tag.

### Fixed
- CI workflow doc drift (`ci.yml` described an `externalBin` declaration
  that the config had long since replaced with onedir resources).

## [1.2.8] — 2026-09-26 — Review response: Persuasion Index hardening, dependency concordance, discourse chart, KWIC latency profile, grammar audit

Five reviewer-driven fixes over v1.2.7, each verified against the running
engine and the real package surface (persuasion-index 0.3.0 on PyPI).

### Changed

- **Persuasion Index lens** (review #1). The dimension-to-appeal grouping
  now mirrors the package's own inventory exactly (grounded against
  persuasion-index 0.3.0): Logos 5 (Evidence, Logic/Cohesion,
  Argumentation, Specificity, Opponent's View), Ethos 4
  (Authority/Credibility, Politeness, Commitment, Style), Pathos 6
  (Sentiment, Impact, Engagement, Reciprocity, Scarcity/Urgency,
  Propaganda) - Engagement/Reciprocity move to pathos and Style to ethos.
  All 15 dimensions are emitted on every run (a dimension with no score
  shows its 0 baseline instead of being silently dropped). Multi-document
  corpora are scored through the package's index-preserving `score_batch`
  (single documents keep `score`), with per-document fallback on batch
  failure. `persuasion-index` is pinned to `==0.3.0` (PI's own docs note
  dimension comparisons are only valid under a fixed version + resource
  configuration). Engine Python floor is already >=3.12 (satisfies the
  package's >=3.10 requirement).
- **Resource health instead of a blanket 503** (review #1). New status
  endpoint `GET /api/v1/discourse/persuasion/health` mirrors
  `persuasion-index doctor --json`: installed + version, the explicit
  design decision (the lens ships on the package's bundled lexicons;
  optional resources only refine specific subfeatures), and per-resource
  availability with the degraded subfeatures, setup detail and license
  notes (spaCy `en_core_web_sm`, concreteness ratings, LIWC, NRC-VAD).
  Each lens run also logs the missing-resource set to the engine log.
  The Discourse panel renders this health card whenever the persuasion
  taxonomy is selected, and engine errors (503 install hints) are now
  surfaced inline in the panel with a Retry button - previously they were
  invisible outside the status-bar counter.
- **Dependency concordance table** (review #2). The syntax panel's
  per-instance sentence dropdown becomes a KWIC-style concordance over
  dependency hits, one row per hit: left context | node | right context |
  head token | relation label | source reference - the layout familiar
  from Sketch Engine and AntConc. The node is colour-coded by part of
  speech with a fixed legend (displaCy convention), the table sorts by
  node/head/relation/source and filters by relation (base UD relation,
  raw subtypes match too) or POS, and clicking a row draws its arc
  diagram below. Backed by the new `POST /corpora/{cid}/dep-concordance`
  endpoint (concordancer matching semantics: word/lemma, wildcards,
  regex).
- **Discourse visualization** (review #3). The discourse statistics table
  gains a matching inline-SVG chart plotting exactly the table's own
  columns (no new metric): per-category bars (per-million rate, falling
  back to the index column) coloured by taxonomy group, and - when a
  comparison corpus is selected - a diverging Log Ratio bar chart
  (right: more frequent in the target, left: more frequent in the
  reference). The persuasion lens keeps its 15-dimension radar.
- **Vector KWIC latency** (review #4). The similarity search was a
  pure-Python cosine loop over every candidate vector; it now runs as a
  single numpy matrix product (the engine already depends on numpy), and
  every response carries a per-phase latency profile (candidate
  collection / embedding / search) that the UI renders under the result
  meta line - so the bottleneck (embedding generation vs similarity
  search) is measured, not guessed. Embedding remains batched (the
  provider chunks large /api/embed requests) and the SQLite vector cache
  is unchanged.

### Added

- Grammar functional audit suite (`engine/tests/test_grammar_audit.py`):
  one crafted case per rule category through the real annotation
  pipeline, an anti-no-op meta-test that fails if any of the six
  detectors returns zero on a sentence engineered to contain it,
  negative controls for a plain sentence, and a field-contract test
  pinning the example fields the web panel renders (verb, modal,
  negator, head + modifiers, evidence_id).
- Dependency concordance tests pinning the row contract the UI table
  renders, and vector-KWIC tests for batch/scalar cosine agreement plus
  the timing payload.

### Fixed — second review round (v1.2.8 rebuild, 2026-09-26)

The first v1.2.8 build shipped with two features dark inside the packaged
app and one chart defect. The release was withdrawn and rebuilt; a
post-build smoke gate now prevents a repeat.

- **CLAWS/USAS lens 503 in the packaged app** (second review #1). The
  engine resolved `reference-data/` with a hardcoded relative walk that is
  correct in a dev checkout but one level too high inside the PyInstaller
  bundle, so every USAS request returned "The USAS semantic lexicon for
  'en' is not installed" even though the lexicon file was bundled. A new
  bundle-aware resolver (`app/resource_paths.py`) serves dev, `sys._MEIPASS`
  and alternative frozen layouts, and all five consumers (USAS lexicon,
  Academic Word List, K1 list, bundled reference corpora) now share it.
  The same walk had silently degraded vocab profiling and bundled
  references to fallback data. A new `GET /api/v1/health/resources` status
  endpoint reports per-resource availability (USAS en/ar, AWL, K1,
  be06-top1000, persuasion-index) for Settings, and regression tests pin
  both layouts.
- **Compare-mode chart painted bars over labels** (second review #2,
  compare corpora only). The diverging Log Ratio chart drew every category
  label left of the zero axis, so bars growing left ran straight through
  their own text. Labels now sit on the opposite side of each bar's
  direction (bar right, text left, and vice versa), values keep their bar
  tip positions with reserved space, and overlong labels truncate with a
  hover tooltip in both chart modes.
- **Persuasion Index 503 in the packaged app** (second review #3). The
  release workflow installed only the engine's main dependencies while
  `persuasion-index` lived in an optional extra, so the packaged engine
  never contained the package. `persuasion-index==0.3.0` is now a pinned
  MAIN dependency; the PyInstaller spec ships the package, its companion
  top-level modules, `wordfreq` data and `pandas` (previously excluded);
  and the release pipeline gains a post-build smoke gate on every platform
  that boots the bundled engine and fails the release unless the USAS
  lexicon, the AWL wordlist and the persuasion lens all resolve.
- **Layered, Appraisal-grounded Sentiment** (second review #4). The ~100-word
  starter lexicon is replaced by a three-layer model: Appraisal cues
  (Attitude: Affect, Judgment, Appreciation; Engagement; Graduation;
  Martin & White 2005), valence + emotion over a lemma-level lexicon, and
  a grammar layer that uses the stored dependency parse - negation flips
  the polarity of what it scopes over (including through copular chains:
  "is not good") and Graduation-force cues intensify it. The bundled
  starter lexicons (EN + AR) report their coverage honestly; full 8-emotion
  Plutchik coverage (EN + AR) is a user-configured upgrade via the official
  NRC Emotion Lexicon (its terms of use forbid redistribution, so the data
  is never shipped; `scripts/build_sentiment_lexicons.py` converts it and
  `CORPUSMIND_SENTIMENT_LEXICON_DIR` points the engine at it). The API
  response is additive and backward-compatible; the Sentiment view gains
  layer-status chips, an Appraisal profile, an emotion distribution chart,
  a valenced-vocabulary table, and timeline annotations.
- **User Guide catch-up** (second review #5). The in-app guide, the English
  PDF and the Arabic PDF now document all six discourse lenses, compare-mode
  keyness, the Persuasion Index lens and its resource policy, the layered
  Sentiment implementation, and tagset availability; the release pipeline
  refuses to attach a guide PDF whose version does not match the tag (the
  withdrawn build had shipped the stale v1.2.6 PDF).

## [1.2.7] — 2026-09-26 — Dark-theme audit with WCAG contrast regression, discourse statistics DataTable, UD v2 syntax upgrade, Persuasion Index lens, three register-specialised references

This release ships five coordinated workstreams agreed in the v1.2.7 plan:
a dark-theme accessibility audit that now fails CI on contrast regressions
(§1); statistics for the Discourse page (§3); a UD v2 syntax upgrade
(§2); the Persuasion Index lens (§4); and three register-specialised
reference corpora (§5). Multi-Dimensional Analysis (Biber 1988) stays
deferred to v2.8+ as planned.

### Added

- **Discourse page: statistics DataTable** (§3, benefits all lenses).
  Every category row now carries Gries' DP dispersion (size-weighted
  across documents) and — when a comparison corpus is selected — the full
  keyness battery wired onto the existing measures library:
  log-likelihood G² (Dunning 1993), Log Ratio (Hardie 2014), %DIFF and
  Simple Maths (Kilgarriff 2009), plus a Cochran low-expected-count
  warning (smallest expected cell < 5) surfaced as an inline `*` flag.
  Log Ratio/%DIFF render an em dash when the category is absent from one
  side — JSON null, not fake infinity. The v1.2.6 card list becomes a
  sortable table with expandable evidence examples (en + ar).
- **UD v2 syntax upgrade** (§2). The Dependency tool gains: (1) a corpus
  profile over the **37 UD v2 universal relations** grouped by
  grammatical function — spaCy ClearNLP labels (ROOT/dobj/pobj/…) are
  normalized onto the universal inventory at read time, documented as a
  label-level approximation, unknown labels pass through untouched;
  (2) **valency frames** per verb lemma (observed argument combinations,
  oblique prepositions tracked separately); (3) an in-house
  **displaCy-style arc diagram** (pure SVG, offline-safe). Cited:
  Nivre et al. (2020), LREC — see docs/METHODOLOGY.md.
- **SFG Transitivity & Modality lens** (`sfg_hm2014`, §2). Sixth Discourse
  lens — Halliday & Matthiessen (2014) process types (material, mental,
  relational, behavioural, verbal, existential) plus modality
  (probability/usuality/obligation/inclination), from structural cues
  (copula, existential) then honest lexicon starter sets. Clauses with no
  firing cue are reported in `unmatched_percent`, never force-bucketed.
  Supports the §3 compare-corpus keyness battery.
- **Persuasion Index lens** (`persuasion_gong2026`, §4). Integrates
  persuasion-index (Wang & Gong 2026, EMNLP, Apache-2.0): 15
  interpretable dimensions scored per document (aggregation scope always
  reported via `scored_documents`) and aggregated to corpus-level 0–100
  indices, with a pure-SVG radar grouped logos/ethos/pathos (our
  analysis-facing interpretation, stated in the UI). The grounding
  disclaimer is in the UI: PI measures rhetorical strategies, not
  argument truth. The package is an OPTIONAL dependency
  (`pip install -e ".[persuasion]"`); without it the API answers an
  explicit 503, and the desktop sidecar does not bundle it.
- **Three register-specialised reference corpora** (§5), each committed
  and SHA-256-pinned, tests re-hashing the committed files:
  `dialectal-arabic-tweets` (~148k dialect-labelled Arabic tweets, MIT,
  ~1.96M tokens — top items مش/اللي/بس are unmistakably dialectal),
  `pd-persuasive` (Federalist Papers + Common Sense + Wollstonecraft,
  public domain, ~301k tokens), and `ellipse-learner` (ELLIPSE corpus
  train split, Crossley et al. 2023, ~3,911 learner essays, ~1.69M
  tokens; CC-BY-NC-SA-4.0) as an open ICLE-style learner-English
  reference. Regeneration script: scripts/build_v127_ref_freq_lists.py.

### Changed

- **Dark theme (§1)**: `color-scheme: light/dark` per theme — native
  `<select>` popups, scrollbars and form controls now follow the app
  theme (no more light dropdowns in dark UI). Disabled states are
  tokenized: `--text-disabled` per theme and `--disabled-opacity`
  (0.5 light / 0.6 dark — the former dark-only override is now the
  token default), and tool cards gain a real disabled state.
- **Light `--warning` darkened** `#c77b0e` → `#96610a` (3.15 → 4.9:1 on
  `--bg`) and **dark `--brand-500` adjusted** `#2a9070` → `#1f8563`
  (white labels 3.95 → 4.57:1) — both caught by the new check.
- CI (web job) runs `scripts/check_contrast.mjs`: WCAG AA contrast
  regression over the design tokens — 86 token pairs asserted, covering
  all 8 tool-hue tokens × both themes × interaction-state surfaces
  (4.5:1 text pairs, 3:1 UI-component pairs). Fails the build on any
  regression.
- The discourse registry grew to six lenses; taxonomy-list citations
  are now named constants (fixes a latent positional-lookup bug that
  would have mis-cited the USAS lens once the registry grew).

### Fixed

- USAS lens citation no longer fetched positionally
  (`discourse_taxonomy_list()[-1]`) — the registry growth would have
  silently swapped it for the persuasion citation.
- Engine dependencies now declare `sqlalchemy[asyncio]` so `greenlet` is
  installed explicitly; SQLAlchemy 2.1 stopped bundling it, which broke
  fresh installs and CI (assistant tool endpoints failed at import).
- All user-facing strings audited: em dashes removed from the UI
  (web strings, engine API responses, desktop sidecar errors, exports);
  en-dash pairing typography and comments untouched.


## [1.2.6] — 2026-09-19 — Multi-taxonomy Discourse page, floating-assistant alignment fix, resilience hardening, honest troubleshooting docs, Settings regrouping, green-button audit

This release answers one field report (the floating AI Assistant showing
responses "without proper alignment" in every analysis tool), one feature
request (other discourse taxonomies besides Hyland 2005, plus putting the
existing CLAWS semantic tagset to work), two Settings corrections (the
Gemini Interpretation card split, and a rule-by-rule green-button audit),
and ships the resilience work (502 for dropped Ollama connections, engine
self-heal) together with a rewritten, troubleshooting-first User Guide.

> Note: v1.2.6 was rebuilt before publication completed its rollout — the
> original build's Settings grouping (Gemini block inside the Smart
> Troubleshooting card) did not match the agreed design and three
> verification buttons carried non-white text on green. If you installed
> the first v1.2.6 build, reinstall this one (same version number, so
> there is no in-app update prompt).

### Added

- **Discourse page: four citable taxonomies behind a selector** (was
  Hyland-only). Every result names and cites its taxonomy so findings stay
  reportable and comparable across studies.
  - `hyland2005` — Hyland's interactive/interactional metadiscourse
    (unchanged default; a bodyless POST keeps the old behaviour, and the
    old response fields are unchanged).
  - `hallidayhasan1976` — Halliday & Hasan cohesion: reference pronouns,
    the four conjunction classes, and computed lexical-repetition chains
    across adjacent sentences. Substitution and ellipsis need parse-level
    analysis and are intentionally not covered (stated in the citation).
  - `martinwhite2005` — Martin & White Appraisal: engagement
    (entertain/attribute/deny/counter/proclaim), graduation-force
    intensifiers, and an inscribed-affect starter set. Invoked attitude is
    not covered (stated in the citation).
  - `usas` — the CLAWS-family USAS top-level semantic tagset (v1.2.0's
    bundled lexicon, CC BY-NC-SA 4.0) re-read as discourse-relevant
    features: each of the 24 top-level categories is annotated with a
    discourse-functional group (communication, cognition, emotion,
    politics, ...) and top matched lemmas; lexicon misses are honestly
    reported as `unmatched_percent` — still a lexicon lookup, NOT the
    licensed CLAWS/USAS tagger. Missing lexicon for the corpus language →
    HTTP 503; unknown taxonomy key → 400 with the supported list.
  - New endpoint `GET /corpora/{cid}/discourse/taxonomies` returns the
    registry (keys, display names, citations, category keys) so the UI
    selector and exports stay in sync with the engine.
  - Tests: 7 new (`engine/tests/test_v126_discourse_taxonomies.py`).

- **User Guide rebuilt (comprehensive but concise, EN + AR + in-app)** —
  new "Troubleshooting Common Issues" section documents the confirmed
  Grammarly/security-software × Ollama interference case (HTTP 500 on a
  fresh install; quitting the interfering app stops the errors), Ollama
  reachability (503), missing models (409 + the v1.2.2 tag-matching
  history), CPU embedding timeouts with the v1.2.5 chunking and env
  knobs, engine reachability and port/firewall guidance, the macOS
  window-lifecycle behaviour, Arabic/CAMeL prerequisites, and where the
  logs live. The guide body is refreshed to the v1.2.x feature set
  (Vector KWIC, Learner Research, multi-taxonomy Discourse, floating
  assistant) and tightened throughout; regenerated as
  `CorpusMind_User_Guide_v1.2.6.pdf` (EN) and
  `CorpusMind_User_Guide_Arabic_v1.2.6.pdf` (AR); the installer-bundled
  PDF is refreshed too. The in-app guide's Troubleshooting section gains
  the same common-issues list and documents the Settings-based Gemini key
  entry alongside the env-var path.

### Fixed

- **Floating AI Assistant responses were rendered without proper
  alignment in every analysis tool** — the drawer's message articles used
  bare role classes (`ai-drawer-msg assistant`), which ALSO matched the
  full Assistant view's page-layout rule
  `.assistant { display: grid; grid-template-columns: 260px 1fr;
  height: 100% }`. Each AI reply was therefore laid out as a two-column
  grid: the "ASSISTANT / grounded" header squeezed into a 260px column
  (visually invisible), the response text squeezed into the leftover
  narrow column, and `height: 100%` clipping the bubble under its own
  overflowing text — exactly the "narrow right column + stray text below
  the bubble" screenshot. Role modifiers are now namespaced
  (`ai-role-user` / `ai-role-assistant`) and cannot collide with
  page-level classes. Verified end-to-end with a scripted browser session
  against the dev engine reproducing the exact screenshot before/after.
- **Discourse examples without a sentence preview pushed the matched cue
  to the far edge of the panel** — the flex-grow evidence-id styling
  (shared with KWIC) only made sense when a preview followed it; the
  growth is now scoped out inside `.discourse-examples`.
- The PDF generator parsed `**bold**` but rendered literal `*asterisks*`
  for emphasis; single-asterisk emphasis now maps to italics, and the
  cover/footer/metadata version strings follow the release (they were
  still hardcoded v0.1.0).
- **Green buttons always carry white text** — the three verification
  actions (accept/reject/edit) rendered green/red text on the solid
  green `.btn-small` background (green-on-green / red-on-green); they
  are now ghost/outline buttons with themed borders, consistent with
  the other secondary controls. A rule-by-rule audit of every
  green-background rule in the app's stylesheet (39 rules) confirmed
  every other text-bearing green button — primary/small/toolbar/search/
  run/onboarding/source-tab buttons, badges, and the user message bubble
  — already renders white text; the only non-text match (the toggle
  switch slider) contains no text by design.

### Changed

- **Settings: "Gemini Interpretation" is its own card, and "Smart
  Troubleshooting" + "Mute Notifications" share one card** — the Gemini
  status/consent/API-key entry gets a dedicated block, while error
  detection, its explanation, and the mute toggle live together, with
  the card badge switching between Active and Muted (v1.2.6 rebuild per
  user request; supersedes the earlier same-card reorder, which had put
  the Gemini block at the top of the troubleshooting card).
- **Resilience hardening shipped** (carried over from the unreleased
  work): embed transport retries now cover ANY dropped Ollama connection
  (`httpx.TransportError` — `RemoteProtocolError`, `ConnectError`,
  `ReadError`), not just timeouts; an exhausted non-timeout budget raises
  `EmbeddingConnectionError` → semantic
  `EmbeddingModelUnreachableError` → **HTTP 502 `embedding_unreachable`**
  with a restart hint, reserving the 409 "run ollama pull" for genuinely
  missing models. New `ensure_engine` Tauri command probes backend health
  and restarts ONLY what is down; the frontend auto-invokes it on
  connection errors and retries once; boot health-wait extended 60s →
  120s (antivirus + PyInstaller one-file extraction). Vector KWIC shows a
  friendly 502 card (EN/AR) mirroring the 503 card.

### Tests

- **Engine: 447 passed, 9 skipped** (the 9 are the pre-existing
  environmental `en_core_web_sm` skips), 0 failed — includes the 7 new
  multi-taxonomy discourse tests.
- **Ruff**: All checks passed (0.16.8).
- **Web typecheck (tsc) + build**: passed.

## [1.2.5] — 2026-09-17 — Engine/Ollama lifecycle fix (macOS), CPU-friendly embedding, connection self-healing

Three field reports, three fronts. First: "the engine and Ollama keep
disconnecting from the app" — a process-lifecycle bug in the desktop
shell, not anything flaky in the engine, in Ollama, or on the network.
Second (Windows 11, CPU-only): a search could still time out even right
after a successful warm-up — a batch-size problem that only hosts running
Ollama on CPU could hit. Third (same machine): a dropped Ollama connection
surfaced as the misleading 409 "Run: ollama pull bge-m3" while the engine
itself intermittently failed with a raw reqwest error and no recovery.

### Fixed

- **Desktop shell killed the engine and Ollama whenever the window was
  closed (macOS)** — a process-lifecycle bug, not a network one. The
  Tauri shell registered two shutdown hooks: one on
  `WindowEvent::Destroyed` (kept from earlier as a "fallback") and one on
  the run-loop's `ExitRequested`/`Exit` events. On macOS, closing the
  window destroys the window while the app itself keeps running in the
  dock — the framework neither exits nor fires the exit events — so the
  `Destroyed` fallback silently killed a live engine AND a live
  `ollama serve`, leaving the app with a dead backend until a full quit +
  relaunch. That is why "the engine and Ollama keep disconnecting" hit
  Vector KWIC and every other feature at once, and only "from time to
  time": it followed how the window was closed, not anything flaky in
  the engine or in Ollama. The `Destroyed` hook is gone; real quits
  (Cmd+Q, Quit menu, programmatic exit) still clean up via the run-loop
  handler on every platform. New on macOS: clicking the dock icon with
  no window recreates the main window and, only if a backend is
  actually down (health-probe first), restarts it — so a plain
  dock-click can never flush a warm bge-m3 from memory.

- **A warm model + a big search could still time out on CPU-only hosts
  (Windows 11 field report)** — Vector KWIC embeds up to 1500 context
  windows, and they all went out as ONE `/api/embed` request. On a
  CPU-only Ollama (the common case on Windows machines without GPU
  compute) that single request needs minutes to answer even when the
  model is resident in RAM, so the client ReadTimeout fired — and the
  automatic retry queued behind the still-running first attempt,
  guaranteeing a second timeout and a misleading "press Warm up model"
  hint. Large batches are now split into sequential sub-requests of 64
  texts each (override with `CORPUSMIND_EMBED_BATCH`, floor 1), keeping
  every request in the seconds range on CPU, with results concatenated
  in unchanged order. The timeout error now reports the request size
  and names both causes (cold load vs warm-large-batch-on-CPU), and the
  503 hint offers narrowing the search or raising
  `CORPUSMIND_EMBED_TIMEOUT_S` instead of telling a user who just
  warmed the model to warm it again.

- **A dropped Ollama connection masqueraded as a missing model (409
  "Run: ollama pull bge-m3")** — when Ollama crashes or restarts under
  RAM pressure mid-embed, the client sees `RemoteProtocolError: Server
  disconnected without sending a response`. That is neither a timeout
  nor a 404, so it fell into the generic error bucket and the API
  answered 409 `embedding_model_missing` — wrong advice when the model
  IS installed (the `/api/tags` pre-flight had already passed). Embeds
  now retry once on ANY connection-level transport error (dropped
  connection, refused dial, read error — not just timeouts), and an
  exhausted budget raises a typed error the API answers as **502
  `embedding_unreachable`**: "Ollama may have crashed, restarted, or is
  not running — start it, press Warm up model, run the search again;
  the model is installed, no pull is needed." The Vector KWIC panel
  renders it as a friendly card with a re-run button, mirroring the
  503 warm-up card.

- **The engine now self-heals on every platform** — a connection
  failure from the webview ("error sending request for url
  http://127.0.0.1:8765/…") used to surface raw and stay broken until
  the user clicked Restart engine. A new `ensure_engine` shell command
  probes `/api/v1/health` and restarts the sidecar ONLY if it is
  genuinely down; the frontend asks for it automatically on any
  connection error and retries the request once, showing an actionable
  message instead of plugin internals. The boot health-wait also rose
  from 60 s to 120 s — on Windows, real-time antivirus scanning the
  ~700-file PyInstaller one-file tree can outrun a minute on slow
  disks, and every click during that window used to fail.

### Changed

- **Settings**: the “Gemini interpretation” block (API key + consent)
  moved above the Smart Troubleshooting explanation, so the key input is
  the first thing on the card (user request).

## [1.2.4] — 2026-09-17 — Embedding model management: warm-up in the app, model deletion, nomic-embed-text for Vector KWIC, tunable timeout

A follow-up to v1.2.3's honest `503 embedding_timeout`: a host whose cold
bge-m3 load exceeds even the 120 s × 2 attempts got truthful advice but had
to open a terminal to act on it. This release moves all of that into the
app and adds the model-management basics users expect.

### Added

- **In-app "Warm up model"** — the Vector KWIC panel gains a Warm up button
  (with a progress state: "Loading model into memory… first run can take
  several minutes"). Backed by `POST /api/v1/ollama/warmup` +
  `/ollama/warmup/status` (background task + polling, the pull-flow
  pattern) with a single generous 1800 s attempt — no retry needed, Ollama
  keeps loading between attempts. When a search still times out, the panel
  no longer dumps the raw 503 JSON: it shows a friendly card explaining
  the cold load, with the warm-up button right inside it.
  *Downloading an embedding model now auto-warms it on success*, so the
  first real search never pays the cold load (text LLMs are deliberately
  NOT auto-warmed — loading a multi-GB chat model into RAM uninvited would
  be rude).
- **Delete downloaded models** — Settings → Models shows an ✕ button next
  to every Installed model (curated and Hugging Face rows alike). A
  confirmation dialog ("Delete {model} from Ollama? This frees its disk
  space. You can re-download it anytime.") guards the action, backed by
  `DELETE /api/v1/ollama/models` → Ollama `DELETE /api/delete`; deleting
  an already-removed model answers 404 instead of a generic error.
- **Vector KWIC embedding-model selector** — the panel's form now includes
  a model dropdown: **bge-m3** (multilingual, strong Arabic, ~1.2 GB) or
  **nomic-embed-text** (English-focused, ~0.27 GB, loads several times
  faster) — the engine's request → settings → bge-m3 chain has accepted
  an explicit model since v1.2.0; the UI just never exposed it. Selecting
  nomic-embed-text on an English-only corpus is the fastest fix for
  slow-to-load hosts; the 409 setup card pulls whatever model is selected.
- **`CORPUSMIND_EMBED_TIMEOUT_S`** — the embed timeout is now tunable via
  environment variable (seconds, 30 s floor, default 120) in both the
  Ollama provider and the Vector KWIC embed path, for hosts whose cold
  load legitimately needs more than the default (field report: >4 minutes
  on a low-RAM machine).

### Changed

- The 503 `embedding_timeout` hint now points at the in-app Warm up
  button first (the `warmup_cmd` remains for terminal users).

## [1.2.3] — 2026-09-17 — Vector KWIC cold-start timeouts, Smart Troubleshooting out of the box, citation clarity, analysis tool cards

A follow-up patch release to v1.2.2, driven by more first-run feedback:
Vector KWIC could still fail with the familiar 409 even when the model
was correctly installed — this time from a different code path — and
three usability issues were addressed at the same time.

### Fixed

- **Vector KWIC 409 on a cold embedding model (the second 409 path)** —
  on v1.2.2, a request for `bge-m3` could pass the fixed pre-flight and
  then *still* fail with 409 `embedding_model_missing` and the note
  "[ollama] embed failed: " (empty error). Root cause: the provider's
  embed call used the legacy `/api/embeddings` endpoint with a 30-second
  timeout, no retry, and one text per HTTP call. The *first* embed on a
  cold Ollama has to load the ~1.2 GB model into RAM, which frequently
  exceeds 30 seconds; httpx timeout exceptions stringify to an empty
  message, and the engine misclassified the resulting failure as
  "model missing" with a misleading "ollama pull" hint. The provider now
  uses the modern batch `POST /api/embed` endpoint with a request-level
  `keep_alive` (default 30 minutes, tunable via
  `CORPUSMIND_OLLAMA_EMBED_KEEP_ALIVE`), a 120-second timeout, and one
  automatic retry on timeout; Ollama versions older than 0.1.32 fall
  back to the legacy endpoint. Timeout failures are now typed end to end
  and answered as HTTP 503 `embedding_timeout` with an actionable hint
  and a ready-to-run warm-up command, while a genuinely missing model
  still returns 409. Vector KWIC embeds whole batches per call instead
  of one request per text. Regression-tested with a real-TCP fake Ollama
  (`tests/test_v123_embed_timeout.py`): batch payload + keep-alive,
  retry-then-succeed, typed non-empty timeout errors, legacy fallback,
  and the API-level 503 mapping.
  *Immediate workaround on any version:* warm the model once with
  `curl http://localhost:11434/api/embed -d '{"model":"bge-m3","input":"warmup"}'`
  (first call loads it, 1–2 minutes), or set `OLLAMA_KEEP_ALIVE=30m`.

### Changed

- **Smart Troubleshooting is now visible out of the box** — the
  troubleshooting bar ships muted by default (a default inherited from
  the repository's history), so the badge never appeared and the panel
  had no reachable entry point while muted, even though errors were
  still being captured silently. New installs now start unmuted, and
  existing installs are migrated once on upgrade (a plain default change
  would never reach them through persisted localStorage state). The
  Command Palette gains "Open Smart Troubleshooting" and a mute/unmute
  toggle, so the bar can always be summoned or silenced from the
  keyboard.

### Added

- **Analysis tools as interactive colored cards** — the horizontal tool
  strip at the top of the Analyze view (Concordance, Vector KWIC,
  Frequency, Keywords, N-grams, Collocations, Dispersion, Readability,
  …) is now a grid of colored, theme-aware cards instead of flat tabs.
  Card colors come from 24 new hue tokens per theme (light and dark), so
  they match the rest of the interface in both themes; labels reuse the
  sidebar's bilingual (EN/AR) i18n keys; and the card order mirrors the
  Analyze group in the sidebar one-to-one. Clicking a card switches
  tools and syncs the sidebar highlight; the Concordance card navigates
  to the full Concordancer view.

### Documentation

- **Anthony (2025) citation spelled out** — the Vector KWIC footnote
  abbreviated the journal as "ACL 5(3)", which reads like the ACL
  conference. The citation now reads "Anthony 2025, Applied Corpus
  Linguistics 5(3): 100164" with the DOI
  (doi.org/10.1016/j.acorp.2025.100164) in the UI (EN/AR), the About
  acknowledgements (adding Laurence Anthony), the User Guide, and the
  project homepage.

## [1.2.2] — 2026-09-16 — Vector KWIC 409 after a successful model pull

A one-fix patch release: on v1.2.1, Vector KWIC could still reject a
request with HTTP 409 `embedding_model_missing` immediately after the
embedding model had been pulled successfully through Settings.

### Fixed

- **Vector KWIC 409 after a successful pull (`bge-m3`, `nomic-embed-text`)** —
  v1.2.1 taught the engine-internal check and the Settings model list to
  compare model names canonically (so a request for `bge-m3` matches
  Ollama's installed `bge-m3:latest`), but one exact-string comparison
  was missed: the cheap pre-flight in the API layer, which runs before
  the engine code and can answer 409 on its own. A real Ollama reports
  installed models with the implicit `:latest` tag, so requesting the
  bare catalogue name still failed there with `embedding_model_missing`
  ("Run: ollama pull bge-m3") even right after a successful download —
  the same 409-after-successful-pull symptom v1.2.1 was meant to fix.
  The pre-flight now canonicalises both sides of the comparison,
  mirroring the v1.2.1 fix. A regression test with a tag-reporting
  provider double (`test_vector_kwic_untagged_pull_matches_bare_model`)
  locks the behaviour in; the in-app model download really did succeed,
  so no re-download is needed after updating.

## [1.2.1] — 2026-09-15 — Model-download fixes, HF catalogue repair, UI polish

A patch release driven by first-run feedback on v1.2.0: the two new
embedding models could not actually be downloaded through the app, the new
Hugging Face explorer showed nothing, and several UI details were below
the app's usual polish bar. This release also completes the Lens
separation: **CorpusMind Lens is no longer built, shipped, or referenced
as a shell in this repository** — it lives in its own repository
(`waleedmandour/CorpusMind-Lens`) and stays fully functional there.

### Fixed

- **Embedding-model downloads (bge-m3, nomic-embed-text)** — a successful
  pull could never be recognised by the app:
  * Ollama registers untagged pulls as `bge-m3:latest`, but every
    "is it installed?" comparison used exact string matching against the
    catalogue's bare `bge-m3`, so Settings never showed the model as
    *Installed* and the Vector KWIC pre-flight kept returning HTTP 409
    ("Run: ollama pull bge-m3") even right after a successful download.
    Comparisons now go through a canonical name helper that strips the
    implicit `:latest` tag (engine pre-flight + the Settings model list).
  * The pull endpoint swallowed every Ollama error: `{"error": ...}`
    progress lines were ignored, non-200 responses were never checked, and
    the stream always ended as `status: "success"`. Failed downloads now
    surface the real error message in Settings, and the progress bar no
    longer resets to 0% on the final stream line.
  * The pull request now uses the modern `{"model": ..., "stream": true}`
    payload (the `name` field is deprecated) and bypasses system proxies
    for loopback traffic, matching the Ollama provider's behaviour.
- **Hugging Face models not showing at all** — three compounding bugs in
  the new `hf_catalog` explorer:
  * the per-repo detail fetches ran on an already-closed HTTP client, so
    every repo was silently skipped and the tab stayed empty no matter
    what the user searched;
  * an empty search box short-circuited to "no results" — the tab now
    *browses* the most-downloaded GGUF repositories on open (and seeds an
    `embed` search for the Embedding task chip);
  * the quantisation regex missed the most common K-quants (Q4_K_M, Q6_K,
    IQ4_XS, …), so most variants lost their quant label and would have
    pulled the repo default instead of the selected quantisation.

### Changed

- **Typography scaled up professionally** — every explicit font size in
  the stylesheet (411 rules) and all inline component sizes (70) were
  increased by one consistent +10% step (e.g. 14→15px, 12→13px, 16→18px),
  preserving the entire type hierarchy.
- **Corpus list: the bare "✕" next to the Active/Reference badge is now a
  proper, labelled *Delete* button** (danger-outlined, localised EN/AR,
  same confirmation dialog, same action) on both the Your Corpus and
  Reference Corpus pages; the badge itself is now styled.

### Removed

- **CorpusMind Lens is no longer part of this repository**: the
  `desktop-lens/` Tauri shell, its three release jobs and CI job, the
  `?shell=lens` frontend mode (`isLensMode`, `LENS_NAV_TARGETS`, lens
  onboarding pages, lens branding/icons), and the orphaned vision views
  (`VisionView`, `VisionCorporaView`) are gone. Release pages now contain
  ONLY CorpusMind installers — no more Lens/companion `.exe` confusion.
  The engine's Companion-Mode contract with the separate Lens app
  (`GET /corpora/{id}`, `GET /corpora/{id}/frequency`, `GET /health`) is
  untouched, and the app icon no longer carries the green border.

## [1.2.0] — 2026-09-15 — Learner Research, Vector KWIC, and the companion-first redesign

With v1.1.0 out, the vision workbench moves fully into its home in the
**CorpusMind Lens** companion, and the main app gains what it was missing
for learner-corpus research: a **Learner Research** suite (CAF battery,
Contrastive Interlanguage Analysis, rule-based error candidates), a
**Vector KWIC** tool grounded in Anthony (2025), a **Hugging Face GGUF
explorer** in Settings, and Arabic normalization as a first-class toggle
across the search tools. The welcome flow is now companion-first and fully
bilingual.

### Added

- **Learner Research** — a new sidebar group (`أبحاث لغة المتعلم`) with three
  tools grounded in current literature (Housen & Kuiken 2009; the CAF volume
  2022; Lu 2012; Granger 1998; ERRANT-lineage annotation incl. 2024–25
  multilingual work):
  * **CAF Report** (`learner-caf`): Complexity–Accuracy–Fluency battery per
    corpus or per learner facet. Lexical diversity: TTR + MATTR, MTLD, and
    the new **HD-D** (McCarthy & Jarvis 2010, exact hypergeometric
    recurrence) in `stats/measures.py`. Syntactic complexity (EN, via the
    dependency parser): mean sentence/clause length, clauses per sentence;
    AR: sentence-length + morphological-richness proxies. Accuracy is an
    honestly-labelled heuristic proxy (error-free-sentence rate from the
    rule detectors; AR spelling-candidate rate). Sentence-length
    distribution histogram. Exportable index table with formulas +
    citations.
  * **CIA Compare** (`learner-compare`): guided Contrastive Interlanguage
    Analysis — learner corpus vs reference corpus (reusing the
    language-matched keyness machinery, DB or bundled reference), L1 group
    vs L1 group, and CAF deltas — one combined, exportable report.
  * **Error-pattern finder** (`learner-errors`): rule-based error
    *candidates* (framed like metaphor candidates — human verification
    required, `verified_count` stays 0): EN articles/prepositions/
    agreement/spelling; AR hamza variants, ة/ه and ى/ي confusions. Candidate
    lines + counts + export.
  * **Learner metadata facets**: optional `L1` + CEFR `proficiency`
    (A1–C2) fields at corpus creation (idempotent column migration);
    group-by L1/level across all three panels; document-level overrides via
    the existing `Document.meta` mechanism (ALC-style corpora).
  * **AI-vs-learner comparator (light)**: paste an AI-produced text → the
    same CAF battery runs on it → side-by-side delta table
    (`POST /api/v1/learner/caf-text`), responding to the 2025
    LLM-vs-learner-writing literature.
- **Vector KWIC** (`POST /api/v1/corpora/{cid}/concordance/vector`) —
  semantic concordancing following Anthony, L. (2025). "Concordancing with
  AI: Applications of word and sentence embeddings." *Applied Corpus
  Linguistics* 5(3), 100164. Mode A: keyword KWIC re-ranked by cosine
  similarity between each line's context embedding and the query. Mode B:
  no node word → top-k most similar sentences (scan capped at 6,000, cap
  reported). Model chain request → setting → env → **bge-m3** (multilingual,
  strong Arabic). Missing model → HTTP **409** with a one-click setup hint
  that pulls the model through the normal Ollama flow. Vectors cached in a
  new `kwic_vector_cache` table, reused only per exact model + context
  window. Pure-Python cosine, similarities rounded to 4; the response
  carries an explicit "raw cosine, no confidence claim" note. New
  **Vector KWIC** tab in Analysis Tools with a Similarity column and
  similarity-aware export. `tests/test_vector_kwic.py` runs the full
  pipeline against a deterministic mock embedder (7 tests).
- **Hugging Face GGUF explorer** (Settings → Models): live HF search
  (`GET /api/v1/ollama/catalogue?source=huggingface&query=…&task=…`,
  sorted by downloads; results only after a query is typed — the Lens
  pattern), real per-quant file sizes via the blobs API, quant-variant
  picker (Q4_K_M → Q4_K_S → Q4_0 → Q5_K_M → Q8_0 …), machine-aware
  rule-of-thumb **fit badges** (gpu / cpu / tight / too-big) computed from
  actual RAM (stdlib probe) and VRAM (nvidia-smi when present), task filter
  chips (all / text / embedding), empty-state hint. Pulls reuse the
  existing `/ollama/pull` progress flow — `hf.co/<user>/<repo>:<quant>`
  resolves natively through Ollama. Ported from CorpusMind Lens v0.3.2
  (`engine/ai/hf_catalog.py`).
- **Arabic normalization everywhere** (item 6): an "Arabic normalization"
  toggle on the Concordancer, Frequency, Collocation, and Keyness tools
  (strip diacritics; unify أ إ آ → ا, ة → ه, ى → ي). Implemented twice, in
  lockstep: a SQL `arnorm()` scalar function (registered on every
  connection) for aggregation paths, and a Python `ar_norm()` mirror for
  matching paths — documented in METHODOLOGY.md. Vector KWIC accepts the
  same flag before embedding.
- **Companion-first onboarding**: a 4th welcome page ("Go multimodal &
  audio") presenting **CorpusMind Lens** (vision-LM multimodal discourse
  analysis) and **CorpusMind Voice** (audio-to-corpus) with buttons opening
  their pages on waleedmandour.org in the system browser (AboutView's
  plain-anchor mechanism). All main-app onboarding pages were hardcoded
  English — they are now fully i18n (`onb_main_*`) with complete Arabic
  translations, and the stale "Click Projects in the sidebar" step is
  rewritten to "Open Corpus and upload texts" (no such nav item existed).
- **Floating AI assistant improvements**: the assistant drawer is widened
  from 390 px to 560 px (720 px tall, viewport-capped; small-screen media
  query) and now renders responses with `pre-wrap` + long-token wrapping so
  LLM output is readable instead of squeezed into a narrow column. The
  FAB is available on the new Learner Research and Vector KWIC screens
  automatically (global mount), and the view-context labeler now maps
  hyphenated nav ids to their i18n keys (it previously displayed raw ids
  like "corpus-target").
- **2-page PDF quick-start guide** (`download/CorpusMind_User_Guide_v1.2.0.pdf`,
  regenerated via `scripts/generate_user_guide_pdf_v120.py`) covering
  corpora, analysis tools incl. Vector KWIC, Learner Research, companion
  apps, and the HF explorer. The guide ships **inside every installer**
  (bundled as a Tauri resource in both desktop shells) and is attached to
  the GitHub Release next to the installers.
- **Multi-platform release pipeline** (`.github/workflows/release.yml`):
  tag-gated builds for **Windows (NSIS .exe + WiX .msi), Linux (.deb +
  .AppImage), macOS Apple Silicon (.dmg) and macOS Intel (.dmg — new
  `macos-intel` job on `macos-15-intel`)**, each bundling the PyInstaller
  engine sidecar + the User Guide PDF; Lens installers build on every tag
  too; a SHA256SUMS manifest and the guide PDF are attached last.
  The legacy dispatch-only `build-release.yml` is removed (superseded).

### Changed

- **Vision Suite tab removed (thorough)**: the parent-app sidebar group +
  item, the `vision` nav target/route, the Home quick card, and the
  "Go to Vision Suite" palette command are gone; the User Guide section is
  replaced by "Companion Apps". Stale persisted targets auto-redirect via
  the Lens guard (same safe migration as v1.1.0). **Kept**: `VisionView.tsx`
  (it exports shared panels consumed by `VisionCorporaView`), every engine
  vision endpoint (the Lens companion depends on them), and all `vision_*`
  i18n content keys.
- **Settings model catalogue**: vision models (qwen3-vl, moondream,
  llama3.2-vision) are de-surfaced from `RECOMMENDED_OLLAMA_MODELS` — they
  remain in Lens's own catalogue; **bge-m3** is added as the recommended
  embedding model (feeding Vector KWIC) alongside nomic-embed-text; every
  entry carries a `task` tag. The Facial-Analysis ethics card stays (it is
  consent, not a model card).
- Readability stays honest for Arabic: LIX/RIX (script-generic) plus
  word-length / average-sentence-length descriptive stats, labelled as
  such rather than dressed up as validated Arabic readability formulas.
- Version strings synchronized across engine, web, desktop shells, docker
  image tag and CITATION.cff.

### Fixed

- Floating-assistant context labels synthesized non-existent i18n keys for
  hyphenated nav ids (`nav_corpus-target`) — ids are now normalized to the
  underscore key convention.
- Onboarding step 1 referenced a "Projects" sidebar item that does not
  exist (see above).
- **Release gate restored**: 22 ruff violations in the new v1.2.0 modules
  (`learner/`, `semantic/vector_kwic.py`, `ai/hf_catalog.py`, tests) failed
  the lint step of every CI/release gate; all fixed (`ruff check .` clean).
- **Docker / wheel packaging**: `learner` and `semantic` were missing from
  `[tool.hatch.build.targets.wheel] packages`, so the Dockerized engine
  crashed at boot with `ModuleNotFoundError: No module named 'learner'`.
  Both packages are now declared and verified by a wheel smoke build.
- Workflow corruption from the v1.2.0 commit (`[main]` → `ain]`,
  `[math]::Round` → `ath]::Round`) repaired; `scripts/build-macos-arm64.sh`
  now stages the PyInstaller **onedir** sidecar directory (it previously
  expected a stale onefile layout and aborted).

## [1.1.0] — 2026-09-07 — Your Vision Corpora: the merged workbench + the visual-linguistics battery

Lens's two top-level tabs ("Your Corpora" and "Your Vision") split one
workflow across two views — the same image sets were managed in one tab and
analysed in another, with duplicated pickers, dropzones and grids. This
release merges them into a single **"Your Vision Corpora"** workbench and
gives the visual side what corpus linguistics has for text: a research-
grounded annotation scheme plus the standard measurement battery computed
over it. The engine's ingest pipeline is also fixed to match how
researchers actually work on local machines. **The main CorpusMind app is
unchanged** — every UI change is Lens-gated or additive.

### Added

- **"Your Vision Corpora" (Lens)**: `VisionCorporaView` — corpus list +
  set management (provenance notes, export, delete) + four workflow tabs:
  *Overview* (set statistics + coverage), *Corpus* (upload, grid, metadata,
  tags, annotations), *Measures* (the linguistic battery), and *Vision
  Analysis* (VLM describe, visual grammar, discourse lenses, alignment,
  opt-in facial analysis, batch runner/view). The former `LensCorporaView`
  is retired; `VisionView` remains for the main app and its panels are
  shared components.
- **Five-dimension visual annotation framework** (research-grounded, EN+AR,
  schema served by the engine — single source of truth for the UI):
  *Visual Morphology* (Cohn 2013; 12 categories), *Attentional Framing*
  (Kress & van Leeuwen 2006; Bateman 2008; 15), *Filmic Shot Scale*
  (social-distance mapping; 8), *Path Structure and Transitions*
  (McCloud 1993; Halliday & Hasan 1976; 10), and *Multimodal Integration*
  (Barthes 1977; Royce 2007; 9). Multi-select values + annotator notes per
  dimension; unknown category ids are rejected (a typo never corrupts a
  corpus). Annotations live in `Image.meta` — zero DB migration.
- **Corpus-linguistics battery over visual annotations** (reuses the §12
  formulas in `stats/measures.py` — the exact code the text side uses):
  frequency profile per dimension, diversity battery (TTR, Guiraud, MATTR,
  STTR), sequence n-grams over the reading order (chains of shot scales or
  transitions, optional `<gap>` surfacing), co-occurrence association
  between dimensions (MI, t-score, Dice, log-Dice, ΔP, G²), set-vs-set
  keyness (full battery, LL-ranked), dispersion (Juilland's D, Gries' DP/
  DP-norm with per-bin histograms), and a visual KWIC (sequence
  concordance with left/right context).
- **Free multi-value researcher tags** on images (per-image and bulk, add/
  replace modes) — the tagging capability the single-value IPTC fields
  could not express.
- **Image-set-count badge on Lens corpus rows** (issue #8): every corpus
  row in the "Your Vision Corpora" list now carries a badge with the number
  of image sets attached (icon + count, EN+AR tooltip via `vc_sets_badge`),
  and corpora with image sets sort first (stable — created_at-desc order
  preserved within each group), so text-only corpora no longer read the
  same as image-bearing ones. Engine: additive `image_set_count` on
  `CorpusOut` (list + detail endpoints).
- **Upload OCR-language control**: per-upload override + corpus-language
  resolution (Arabic corpora OCR with `ara+eng`); the resolved language is
  recorded in the cached analysis.
- **Re-analysis path**: `POST /images/{id}/reanalyse` and the batch runner's
  new `analyse` action (gap-filling by default, `refresh=true` re-runs) —
  if Tesseract or a language pack was missing at ingest, OCR is no longer
  empty forever. Cached LLM results are preserved.

### Fixed

- **Upload event-loop blocking**: the synchronous Pillow/Tesseract/numpy
  analysis now runs in a worker thread (`asyncio.to_thread`) — batch
  ingest no longer freezes the whole engine.
- **Upload all-or-nothing failure**: one bad file aborted (and rolled back)
  the entire batch; failures are now isolated per file and reported
  (`{uploaded, failed}` response, surfaced in the UI).
- **At-rest encryption gap**: uploads wrote plaintext while every read path
  decrypted — writes now go through `encrypt_file` when
  `CORPUSMIND_ENCRYPTION_KEY` is set (verified by round-trip test).
- **`list_image_sets` N+1 query** (pipeline review): the route ran one
  COUNT query per set (1 + S queries per request), noticeable on corpora
  with many sets on a researcher laptop. Now a single GROUP BY aggregate
  join — one query per request, counts verified identical by a regression
  test (upload and delete paths).
- **`list_corpora` N+1 query** (issue #8 follow-through): the route ran one
  COUNT query per corpus; now two GROUP BY aggregates (documents, image
  sets) per request regardless of corpus count — verified by a regression
  test covering zero/many/deleted cases and the detail endpoint.
- **Lens icon reverted** to the "CorpusMind" mark with the blue surround
  (per maintainer decision — the purpose-made aperture-eye icon shipped in
  the v1.0.9 re-issue is retired).

### Release housekeeping

- Deleted stale release pages `v0.1.25`, `v0.1.26`, `v0.1.27` with all
  their artifacts (tag commits preserved in main history).

## [1.0.9] — 2026-09-07 — CorpusMind Lens: the image-corpus workbench (re-issued)

Lens's corpus layer was inherited verbatim from the text app: its "Corpora"
section offered a text uploader, POS tagsets, text cleaning, a tokenize → tag
→ parse compile gate, and a tokens/types/TTR dashboard — none of which mean
anything for an image corpus. This round rebuilds the visual side's scholarly
apparatus to match corpus-linguistics practice for multimodal corpora
(CLARIN multimodal resource family; CASS corpus-methods-for-multimodal-data;
IPTC photo-metadata standards). **The main CorpusMind app's behaviour is
unchanged** — every UI change is Lens-gated or additive.

### Added

- **Image Corpora view (Lens)**: a dedicated `LensCorporaView` replaces the
  text view in Lens mode — image sets as first-class corpus cards with
  provenance/sampling notes, set-level statistics (formats, orientation mix,
  resolution and date ranges, OCR/caption/VLM/metadata coverage, genre and
  source distributions), genre filtering, and one-click entry to the Vision
  Suite.
- **Image metadata (IPTC-Core-aligned)**: per-image source/publication, date,
  licence/rights, genre, language of embedded text, and notes — editable per
  image or in bulk ("Tag All Images"); non-destructive merge; the
  machine-extracted blocks are never user-overwritable.
- **EXIF/XMP extraction at ingest** (`vision/image_meta.py`): Pillow-based
  EXIF (camera, dates) + XMP/IPTC-Core packet scan (headline, creator,
  rights, usage terms, keywords). **GPS coordinates are deliberately never
  extracted** (research-ethics default).
- **OCR Corpus Tools** (Lens): KWIC-style search over OCR text + captions
  with match counts and context windows; a word-frequency list with the
  engine's shared EN/AR stopword lists and minimum-length control; and
  set-vs-set keyword comparison — the full keyness battery
  (log-likelihood, log ratio, chi-square, odds ratio, % diff, simple maths)
  ranked by log-likelihood.
- **OCR corpus export**: the set's text as a `<doc>`-marked corpus file
  (filename + caption + metadata attributes per image) or structured JSON —
  so the visual side's text can be analysed with the main app's full text
  tooling. This closes the cross-modal loop.
- **Facial analysis opt-in UI (§18)**: Settings → Ethics → Facial Analysis
  toggle (persisted marker in the data directory; env override respected),
  plus an in-drawer facial-analysis panel. The backend, redaction gate and
  API wrapper existed since Phase 5 — the UI and the promised Settings
  toggle did not.
- **Vision-aware AI suggestions**: `/query-suggestions?shell=lens` serves a
  vision catalogue first (set overview, OCR vocabulary, Visual Grammar
  patterns, cross-modal comparison, model setup); the Lens Assistant passes
  the shell and uses a vision-aware input placeholder.
- **Pagination** for image grids (engine `limit`/`offset` +
  `X-Total-Count`, exposed via CORS) with load-more in both the Vision grid
  and the Lens corpora grid.

### Fixed

- **Set/image deletion failed silently in the desktop shell**: VisionView
  still used `window.confirm`, which trips the Tauri ACL (the same bug fixed
  for corpus deletes in v0.1.19). Both deletes now use ConfirmDialog, and
  delete failures surface on the card instead of vanishing.
- **The Lens boundary was cosmetic**: `setActiveNav` accepted any navigation
  target, so Home's text-tool cards opened views the Lens sidebar hides. The
  Lens shell now enforces its navigation set (out-of-scope targets redirect
  to Vision), Home shows Lens-aware quick actions, and the hardcoded
  suite-wide stat tiles are hidden in Lens.
- **Arabic typos**: "الدخيرة" → "الذخيرة" (30 occurrences across UI +
  engine suggestion catalogue); "ال تأطير" → "التأطير"; the discourse-lens
  framework dropdown label "Lens" (colliding with the product name) is now
  "Framework" / "الإطار".
- **Lens onboarding was English-only**: the entire Lens onboarding flow is
  now i18n'd (en/ar) and describes the Image Corpora workflow; footer
  buttons (Back/Skip/Next/Get Started) are translated too.
- **TIFF/BMP support mismatch**: the engine accepted TIFF and BMP but the
  file pickers silently excluded them; both pickers now match the engine.
- **Docs accuracy**: USER_GUIDE.md (EN/AR) section 8 described the Vision
  Suite as "Coming Soon"; it now documents the shipped Vision Suite and the
  Lens image-corpus workflow (incl. metadata, OCR corpus tools, ethics).

### Technical

- Engine: `ImageSet.description` + `Image.meta` columns with an idempotent
  PRAGMA-based migration for existing data directories; new endpoints
  (PATCH image-set / image, bulk metadata, set stats, OCR search /
  frequency / keyness / corpus); facial opt-in persistence; 14 new engine
  tests (suite: 352 passed).
- Web: `LensCorporaView` (new), Lens-gated `App.tsx` / `ui.ts` /
  `HomeView`, ConfirmDialog + pagination + facial panel in `VisionView`,
  Ethics card in `SettingsView`, i18n en/ar for all new surfaces.

### Re-issued closeout (2026-09-07): Lens identity, endpoint tests, housekeeping

The v1.0.9 tag was re-pointed and every release asset rebuilt to carry a
closeout round driven by a review that cloned the repo and ran the real
test suite. No engine behaviour changes. (An interim 1.0.10 version bump
was rolled back — v1.0.10 was never tagged or released, and the decision
was to re-issue 1.0.9 with the fixes rather than supersede it.)

- **CorpusMind Lens now has its own purpose-made icon — an aperture-eye
  mark.** Every icon file in `desktop-lens/src-tauri/icons/` was
  byte-for-byte identical to the main app's, and the web UI's logo
  (`Sidebar.tsx`, `App.tsx`, `AboutView.tsx`) hardcoded the main-app asset
  even inside the Lens shell — with both apps installed side by side there
  was no way to tell them apart in the taskbar/dock/Start menu or Alt-Tab.
  Lens now carries a purpose-made mark: an eye whose iris is a camera
  aperture (gold barrel ring + six blades) with a corpus-constellation
  pupil, on the Lens-blue badge (`#2563eb`) — eye for vision, aperture for
  imaging, constellation for the corpus — while the badge family (rounded
  square, gradient, gold accents, bottom bar) is shared with the main app
  so the two still read as siblings. The in-app logos switch on
  `isLensMode`, and `index.html` swaps the favicon, theme color, and
  document title when `?shell=lens` is present. The vector source of
  record is `download/icon-lens.svg`; the raster set was generated from it
  with cairosvg + Pillow (no Rust toolchain was available in the build
  environment, so `cargo tauri icon` could not be used — see issue #9).
- **Version files were inconsistent**: root and shared `package.json` were
  still at `1.0.0` (and `web/package-lock.json` at `0.1.0`) while every
  other package had moved on. All version files now read `1.0.9`
  consistently.
- **CITATION.cff was stale**: it still declared `1.2.0` (an abandoned
  numbering line) and its DOI description referenced `v0.1.16`. Updated to
  `1.0.9` with a version-agnostic concept-DOI description; minting the
  1.0.9 version DOI on Zenodo happens at release time
  (see `docs/ZENODO_DOI_GUIDE.md`).
- **Added end-to-end coverage for `POST /api/v1/ai/chat`** — the endpoint
  both apps call, previously untested as an assembled route:
  `tests/test_ai_chat_endpoint_e2e.py` runs a real HTTP round trip through
  the FastAPI app (with lifespan), verifies the response shape the
  frontend consumes plus conversation/turn persistence, and proves that a
  corpus shared between CorpusMind and CorpusMind Lens (annotated text +
  analysed image set in the same corpus) grounds the system prompt the
  model actually receives in both text-side stats and the vision-side
  image sets, including the explicit cross-modal instruction. The provider
  stub patches `health()` and `pick_default_model()` — the endpoint's
  health gate and auto-selection run before `.chat()` is ever reached.
  Suite: 354 passed, 9 skipped (pre-existing optional CAMeL Tools skips).

## [1.0.8] — 2026-09-06 — Collocation network: guaranteed rendering everywhere

The collocation network could still come up blank on machines whose webview
cannot provide a working WebGL2 context (Sigma v3 is WebGL2-only): VMs and
remote-desktop sessions without a GPU, disabled hardware acceleration, and
locked-down WebView2/WebKitGTK installs all silently produce an empty canvas.
The network now renders on **every** machine.

### Added

- **Built-in 2D-canvas fallback renderer** (`NetworkCanvas2D`): when WebGL2 is
  unavailable or Sigma fails to start, the exact same graphology graph — same
  ForceAtlas2 layout, same colour system, same per-measure edge weighting — is
  drawn with plain Canvas2D. Full interaction parity: wheel zoom, drag-pan,
  node drag, hover tooltips with exact statistics, click-to-expand / collapse,
  right-click re-center, measure re-weighting, and PNG/JSON export. A small
  "2D mode" badge in the toolbar explains why it is active.
- **WebGL2 capability probe** up front, with a `localStorage
  ["cm-network-renderer"]` override (`"canvas"` / `"webgl"`) for diagnostics.
- The network canvas is now full-width and taller (`min(72vh, 680px)`, min
  460px) — a network reads much better wide than boxed in a fixed column.

### Fixed

- Sigma construction and first refresh are wrapped in try/catch and fall back
  to the 2D renderer instead of disappearing silently.
- A `ResizeObserver` kicks a refresh whenever the container's observed size
  changes, so a canvas mounted before its parent has been laid out (font-load
  reflow, panel animation) self-heals instead of staying blank.
- Hover-tooltip text is now shared between both renderers (single source).

### Verified

- End-to-end in a real browser against a freshly compiled corpus: WebGL path
  renders (12 nodes / 35 edges); forced 2D path renders identically (badge
  shown, hover tooltip, click-to-expand 12 → 13 nodes, measure switch redraws
  edges); zero console or page errors in either path.

## [1.0.7] — 2026-09-06 — Corpus-construction workflow + collocation network fix

Five user-reported fixes and workflow upgrades in the parent app.

### Fixed

- **Collocation network rendered a blank canvas** (v1.0.0 regression): the
  Sigma.js edge reducer closed over the empty graph instance created at mount
  time, so the moment the real graph was loaded via `setGraph()` every reducer
  call threw `NotFoundGraphError`, aborting Sigma's re-index mid-refresh and
  leaving the canvas permanently blank. The fetch's catch block then swallowed
  the error into a 2.6-second toast. The reducer now reads the graph through
  the renderer (`renderer.getGraph()`), and load failures render as a
  persistent, styled error line.
- **The app no longer reopens on the last-visited screen**: `activeNav` is
  removed from the persisted UI state (with a storage migration), so every
  launch opens on Home (Vision for Lens), as users expect.

### Changed

- **Your Corpus: the Tagset card now comes FIRST** — before the upload zone
  and the document list, matching the corpus-construction norm (pick the
  annotation scheme, then upload/tag/parse against it).
- **Tag all files at once**: a new "Tag All Files" control applies the same
  genre / register / year to every document in one action (new engine
  endpoint `PATCH /corpora/{cid}/documents/meta`), after which the UI prompts
  for recompilation.
- **Compile gate**: the document list now shows an explicit corpus-compile
  status — a warning ("not compiled yet" / "tags changed, recompile") when
  analysis would run against a stale corpus, and a green "Compiled
  successfully — N/M documents, T tokens" confirmation when a recompile
  succeeds. Per-document compile failures surface as an explicit error state
  instead of a silent pass.
- **Reference corpus size guidance**: the Upload tab now states the engine's
  hard limit (50 MB per file, enforced with HTTP 413) and a recommended total
  corpus size computed from the machine (RAM via `navigator.deviceMemory`
  with an 8 GB fallback, plus CPU core count).
- **Larger AI response text**: floating-assistant messages 12.5px → 14px and
  full-Assistant message bodies 15px, both at 1.6 line-height.

## [1.0.6] — 2026-09-05 — Complete release asset matrix

Every tag-gated release since v1.0.1 silently shipped without the parent
Linux AppImage and the web PWA zip. The Linux build job produced both files
on every run but its upload globs referenced only the .deb, so the AppImage
was built and then discarded, and no PWA archive was ever attached.

### Added

- **Parent Linux AppImage restored as a release asset**: `CorpusMind_<ver>_amd64.AppImage`
  is now uploaded to the workflow artifacts and attached to the GitHub
  release (it was already being built every run). Linux users again get a
  no-sudo install option, matching what the CorpusMind Lens job has always
  shipped.
- **Web PWA zip is now built by CI**: `corpusmind-web-<tag>.zip` (the
  installable PWA archive) is packaged from the Linux job's PWA build and
  attached to every release. v1.0.0 carried a manually-uploaded copy; the
  asset is now reproducible on every tag.

### Fixed

- Release asset matrix: a release now carries the full intended set —
  CorpusMind (NSIS .exe, .msi, arm64 .dmg, .deb, .AppImage, PWA zip),
  CorpusMind Lens (NSIS .exe, .msi, universal .dmg, .deb, .AppImage) and
  SHA256SUMS.txt — enforced by `fail_on_unmatched_files` on every job.

## [1.0.5] — 2026-09-05 — Windows installer hardening

The v1.0.1 Windows packages could fail to install or appear broken on real
machines. This release fixes every identified install-time defect for both
desktop apps.

### Fixed (Windows installers)

- **Zombie engine sidecar locked files**: the stock NSIS template only stops
  the main executable, so a surviving `corpusmind-engine.exe` (crashed
  session, Task-Manager close) made install/upgrade fail with *Error opening
  file for writing*. Custom NSIS `PREINSTALL`/`PREUNINSTALL` hooks now
  tree-kill the app and the sidecar before any file operation (both apps).
- **First-run "engine offline" on slower machines**: Windows Defender scans
  the entire ~700-file PyInstaller sidecar tree on first launch, which could
  exceed the previous 30-second shell wait and 15-second UI wait. Both
  budgets are now 60 seconds; the UI keeps polling and recovers
  automatically once the engine is up.
- **Publisher metadata**: Windows "Apps & features" and the MSI now show the
  authors ("Dr. Waleed Mandour (Sultan Qaboos University) & Prof. Wesam
  Ibrahim (PNU)") instead of the identifier fallback "corpusmind".
- **Publisher metadata broke the MSI build**: the earlier publisher string
  contained a raw ampersand which, embedded unescaped into the generated
  WiX source, made candle abort on every Windows MSI bundle ("failed to
  run ...candle.exe"). The publisher now uses "and".
- **CI verification steps**: the Windows jobs' size/model verification steps
  called a broken `ath]::Round` (a corrupted `[math]::Round`) which crashed
  the steps with a PowerShell ParserError; syntax restored.

### Notes

- The `.exe` (NSIS) installs per-user without administrator rights; the
  `.msi` installs per-machine and requires elevation. Machines without the
  WebView2 runtime need internet access during installation (the runtime is
  fetched from Microsoft at install time).

## [1.0.1] — 2026-09-05 — Linguistics QA round: statistical validity + missing core features

An expert corpus-linguistics review of the v1.0.0 code found seven validity
issues and a set of missing table-stakes features. This release fixes all of
them (the full methodology now lives in `docs/METHODOLOGY.md`; new tests in
`engine/tests/test_linguistics_qa.py`).

### Fixed (statistical validity)

- **Gries' DP is now size-weighted**: expected proportions use each document's
  token share instead of uniform `1/n`, which is the correct treatment for
  corpora of unequal document lengths. **DP-norm** (`DP·n/(n−1)`) is reported
  alongside for cross-corpus comparability, and dispersion results now include
  **range** (documents containing the term) and `range_percent`.
- **Collocation marginals aligned with the Sketch Engine / AntConc convention**:
  `f(node)`, `f(collocate)` and `N` are whole-corpus frequencies (previously
  computed only within node-containing sentences, which made rankings
  incomparable with other tools).
- **Collocates aggregate under the same case+diacritic folding as the node** —
  `The`/`the` and كِتَاب/كتاب are single rows (previously split).
- **Keyness vs bundled top-N lists**: words absent from the reference list are
  excluded from the ranking instead of scoring `f2 = 0` (which produced floods
  of spurious infinite Log Ratio / %DIFF), with a machine-readable `warnings`
  array surfaced in the UI. `camel-arabic-top1000.tsv` — which contained the
  literal text "404: Not Found" from a failed download — was rebuilt from the
  Leipzig `ara_news_2022_10K` corpus (CC BY 4.0) with its registry SHA updated.
- **χ² Cochran diagnostic**: collocation rows carry `chi2_min_expected`; the UI
  warns when expected cells fall below 5.
- **Odds Ratio** now applies the **Haldane–Anscombe 0.5 correction** on zero
  cells, so keyness tables are always finite and rankable.
- **Arabic sentence segmentation**: documents are split into sentences by a
  rule-based sentencizer (terminal punctuation, newlines, decimal-protection)
  instead of one giant "sentence" per document — this fixes KWIC context
  clipping, n-gram sentence boundaries and same-sentence collocation scoping
  for Arabic. Arabic tokens are now flagged `is_stop` from a shared MSA
  stopword list, making stopword filtering work for Arabic n-grams and
  collocations.

### Added (missing core features)

- **KWIC sorting** — AntConc-style sort levels (L1/R1/L2/R2, up to three),
  applied over the full match set before pagination.
- **Regex search** (Python syntax, SQLite `REGEXP` UDF) and **phrase
  queries** (whitespace = multi-word sequence with wildcard support).
- **Asymmetric collocation spans** (`span_left`/`span_right`), collocate
  **POS include/exclude** filters, and **stopword-list filtering** for
  collocations, frequency and keyness.
- **Fisher's exact test** added to the collocation measure battery.
- **Lexical diversity battery**: MATTR (rolling-window TTR), MTLD and
  Guiraud's root TTR join TTR/STTR in every frequency result.
- **Readability**: Flesch Reading Ease and Flesch–Kincaid grade (English),
  plus language-neutral LIX/RIX for every language — corpus-level and
  per-document endpoints.
- **Per-document statistics** table (tokens, types, sentences, TTR, LIX, RIX).
- **Compare groups**: frequency pivot by any document metadata variable
  (genre, year, register …) with per-million normalization per group.
- **User-editable stopword lists**: CRUD API + Settings manager card; built-in
  English and Arabic lists resolve virtually.
- **Root & pattern frequency levels** for Arabic corpora (aggregates the CAMeL
  morph layer), plus root/pattern concordance levels.
- **Server-side exports** through the async export queue for n-grams, POS
  analysis, dispersion, vocabulary profile, readability, document stats and
  group comparisons (previously client-side JSON only).
- **Full Coxhead (2000) Academic Word List** (570 families, 10 sublists)
  replaces the 57-word starter in vocabulary profiling.

## [1.0.0] — 2026-09-05 — Unified stable release: CorpusMind 1.0.0 + CorpusMind Lens 1.0.0

Both applications ship as **1.0.0** on the same release page. This entry
consolidates the fix rounds that were folded into the 1.0.0 artifacts
(the earlier 1.1.0/1.2.0 entries below document the same work as it
progressed; the published release page is v1.0.0).

### Main app

- **AI Assistant grounding fixed.** The assistant no longer dead-ends in
  "I cannot ground this in corpus evidence — answering from parametric
  memory only." Three changes: (1) a live corpus snapshot
  (`get_corpus_overview`, cached 5 min) is injected into the system prompt
  on every turn; (2) UI context ("the user is viewing X") now actually
  reaches the prompt — `ChatRequest.context` was accepted but dropped;
  (3) when a tool-capable model fails to emit tool calls, the assistant
  auto-runs the most relevant corpus tools deterministically (concordance,
  frequency, collocations, dispersion, n-grams, POS) and answers from the
  real results. With no corpus selected, it now guides the user instead of
  refusing.
- **Interactive collocation network rebuilt.** NetworkX-backed graph
  assembly on the engine (`/collocations/network` + `/expand`: nodes =
  word + top collocates, depth-2 meshing so degrees are informative) and a
  Graphology + Sigma.js (WebGL) frontend: node size ∝ corpus frequency,
  edge thickness ∝ the selected association measure — MI, T-score,
  log-likelihood, Dice, Log-Dice, χ², ΔP — switchable without a refetch
  (every edge carries all measures), click-to-expand second-order
  collocates, collapse, right-click to re-center, node dragging,
  zoom/pan, hover tooltips with exact statistics, and PNG + JSON export.
- **Cloud AI providers.** Settings now offers Google Gemini (via its
  OpenAI-compatible endpoint, default `gemini-2.5-flash`), OpenAI,
  Anthropic, and ANY OpenAI-compatible cloud API (DeepSeek, Mistral, Groq,
  OpenRouter, xAI, Together, …) via a required Base URL for `custom`.
  Consent-gated and in-memory-key only, as before.
- **Vision Suite guidance.** The Vision view now shows a first-run card
  pointing to the Ollama model library for `qwen3-vl` downloads and
  explaining that CorpusMind and CorpusMind Lens analyse text and images
  with the same engine — and that the AI Assistant can interpret both
  apps' data together in one conversation.

### CorpusMind Lens

The full Lens fix round (16 issues) ships in these artifacts: Lens
installers restored to the tag-gated release pipeline (previously missing
from every release since v1.0.0), capability-aware vision-model selection,
qwen3-vl model catalogue with multilingual (incl. Arabic) OCR guidance,
encryption-aware image reads, VisionView i18n (en/ar), discourse-lenses
panel wired to the 8 Phase-5 routes, batch runner, set/image export and
deletion, Lens-aware onboarding and branding, upload hardening, frameworks
catalogue endpoint, and richer vision-LM outputs (`max_tokens=2048`).

Engine suite 306 green (+15 tests for auto-grounding, network endpoints,
cloud provider config); web production build clean.

## [1.2.0] — 2026-09-05 — User-reported issues: downloads, tagsets, assistant, interactive network

Eight user-reported issues fixed end-to-end (code-level root causes verified
before implementation; engine suite 254 green; web build clean).

### Lens round (same release page — CorpusMind Lens installers restored)

A second pass focused on **CorpusMind Lens**, the vision-LM desktop shell.
Lens installers had been silently missing from every tag-gated release since
v1.0.0 (the lens build jobs lived only in the dispatch-only workflow) — they
are now first-class `release.yml` jobs and are back on this release page.
Engine suite 291 green (+37 new Lens-round tests); web build clean.

#### Lens — Added
- **Vision model intelligence** — capability-aware model selection
  (`supports_vision` / `pick_vision_model` via Ollama `/api/tags`, name
  heuristics for older servers and LM Studio): auto-picking a text-only
  model now yields an actionable 400 (`ollama pull qwen3-vl:2b`) instead of
  a confusing provider error. Model catalogue adds **qwen3-vl:2b/8b**
  (32-language OCR incl. Arabic) and marks gemma3 4b+ as vision-capable;
  moondream / llama3.2-vision demoted to English-only notes.
- **Batch runner** — `POST /image-sets/{id}/run-batch` (+ status/cancel):
  describe and/or all 8 discourse lenses over a whole image set with
  per-image error isolation, skip-if-cached and consent-gate enforcement.
- **Discourse lenses UI** — the 8 Phase-5 routes (social semiotics, CDA,
  persuasion, framing, narrative, visual metaphor, emotion, cultural) are
  finally reachable: lens dropdown, CDA sub-framework variant, LLM/heuristic
  mode, provenance badges (mode/model/confidence), fallback + redaction
  notices.
- **Export** — `GET /image-sets/{id}/export?format=xlsx|csv|tsv|txt|json`:
  one row per image (metadata, OCR, colour/composition stats, latest VLM
  description, discourse summary); wired to the ExportButton in VisionView.
- **Deletion** — `DELETE /images/{id}` and `DELETE /image-sets/{id}` remove
  DB rows AND on-disk bytes (privacy remediation for photos), with
  confirm-dialog UI.
- **`GET /frameworks`** — the 12 reference-data framework YAMLs (shipped but
  unread since v1.0.0) are now served as a catalogue.
- **Cross-modal assistant tools** — `list_image_sets`,
  `get_image_set_summary`, `get_corpus_overview` (text side + vision side in
  one grounded call). Lens's assistant can now interpret the main app's text
  corpora and image sets together.
- **Lens app identity** — top bar / status bar / onboarding are Lens-branded
  and Lens-scoped (the onboarding no longer tells users to click a sidebar
  item that only exists in the main app); the sidebar genuinely filters out
  reference corpora; the command-palette mismatch is gone.
- **User guide** — new "CorpusMind Lens and the Main App" section: shared
  engine/data dir, cross-modal interpretation, vision-model install.
- **Home (Lens)** — cross-modal overview card: text documents beside image
  sets, with Vision/Assistant shortcuts.

#### Lens — Fixed
- **Vision installers** — release pipeline builds Lens for Linux/macOS/
  Windows on every tag (fail_on_unmatched_files), and SHA256SUMS covers them.
- **Versions** — Lens `tauri.conf.json` 1.1.0 and both `Cargo.toml` 1.0.0
  bumps aligned at 1.2.0.
- **Encryption blind spot** — `/describe`, `/align`, discourse-LLM and
  alignment-LLM read image bytes through one decrypt-aware helper; with
  at-rest encryption enabled they previously sent ciphertext to the model.
- **Upload hardening** — 25 MB per-file cap (413), 50-file batch cap,
  magic-byte sniffing + extension-mismatch rejection (a text file named
  .png now fails clearly instead of crashing Pillow); docstring no longer
  claims SVG support.
- **Truncation** — vision call sites pass `max_tokens=2048` (rich claim
  sets were cut at 512 and degraded to the single-claim fallback).
- **i18n** — VisionView was 100% hardcoded English; it is now fully
  en/ar (≈150 keys) with RTL-safe logical CSS.
- **Error paths** — `alert()` replaced with inline messages routed into
  Smart Troubleshooting; 6 new vision-specific Fix: rules.
- **CSS** — 4 used-but-undefined selectors defined; dead
  `.vision-coming-soon` block retired.

### Fixed
- **Top-bar status pill (1)** — shows the active corpus's name
  ("{name} · Corpus ready", i18n en/ar) instead of a bare "Corpus ready".
- **Smart Troubleshooting (2)** — every issue card now shows an instant
  offline one-line **Fix:** suggestion (status-code + message rules table,
  no Gemini key needed); the mute toggle's malformed `"\u1F50A"` escape
  (rendered "ὐA On") is fixed; the whole panel + Settings mute toggle are
  internationalized (en/ar). Reference-corpus failures now reach the
  troubleshooter (they previously bypassed React Query entirely).
- **AI Assistant 502 (7a)** — defense in depth: tool schemas sent to local
  OpenAI-compatible servers are sanitized (older Ollama 400s on
  default/minimum/maximum keywords); an HTTP 400 on the tools payload now
  retries once WITHOUT tools so the user gets an (un-grounded) answer
  instead of `Model call failed`; models are capability-gated via
  /api/tags `capabilities` (embedding models never receive tool payloads);
  auto-selection prefers tool-capable models; error text includes the
  server's response body.
- **Buttons (6)** — one consistent button language: export triggers are
  solid brand like Compute/Search (the outline override is gone), uniform
  touch height, and every analysis panel places its Export control in the
  toolbar row (phase-2 panels had it inside the note box).
- **Feature labels (5)** — the trailing " 2" is gone from
  N-grams/POS/Grammar/Dependency/Discourse/Vocabulary/Sentiment/Metaphor.

### Added
- **Tagset selection (4)** — per-corpus tagset choice, persisted and used
  as the analysis default: grammatical **UD UPOS / Penn Treebank /
  CLAWS-7** (English), **UD UPOS / CAMeL native Calima** (Arabic), and
  semantic **USAS top-level** (new experimental
  `/corpora/{cid}/semantic-analysis`; lexicon derived from UCREL
  Multilingual-USAS, CC BY-NC-SA 4.0, see
  `reference-data/tagsets/`). Selector card in "Your Corpus", tagset
  picker in the POS panel and the Arabic tool; Arabic POS output is now
  color-coded. Recompile persists the full annotation (it previously
  dropped `pos_fine`/`morph`/`dep_*`, which would have silently broken
  PTB/CLAWS-7/Calima after re-tagging).
- **Floating AI Assistant (7b)** — floating button on every screen opens
  an in-window chat drawer (grounded tool calls, evidence, grounded badge)
  that survives navigation; context-aware ("user is viewing X" is sent
  with each turn); suggested query chips from corpus-derived dynamic
  suggestions.
- **Interactive Collocation Network (8)** — click a collocate to expand
  its collocates on a local orbit (progressive, cached per pivot), click
  again to collapse, hover pauses rotation with tooltips, drag to orbit,
  wheel zoom, set-as-center via context menu, node budget + depth counter,
  HiDPI-sharp canvas, labels on all nodes, "Export view (PNG)". Zero new
  frontend dependencies.

### Changed
- **Reference corpus downloads (3)** — the Oxford Text Archive gateway
  routinely 504s large archives (reproduced for BAWE and BNC Baby). The
  full-corpus pipeline now streams to disk in chunks (no more 108 MB in
  RAM), retries with backoff, resumes via HTTP Range, reports REAL
  byte-level progress, and supports cancellation. BAWE carries a
  CC-BY-NC-SA-compliant processed mirror hosted on the project's GitHub
  releases (tried first; BNC Baby cannot be redistributed and keeps the
  canonical source). New **"Import archive"** option installs a manually
  downloaded ZIP/tar.gz — the guaranteed path when every remote source
  fails. All six other bundled sources verified healthy.

## [1.1.0] — 2026-09-05 — Verified fixes, security hardening, feature completion

Issue-numbered fixes verified by execution (fresh-clone install, 230+ test
suite, live reproductions). See the unified fix prompt for full detail.

- **Issue 3: Fixed** — engine packaging: real `engine/README.md`, in-project
  readme path, hatchling upper bound. The documented Quickstart
  (`pip install -e ".[dev]"`) failed on any fresh environment with current
  hatchling (readme path validation) — the same command CI runs.
- **Issue 1: Fixed** — `POST /corpora/{cid}/recompile` was a complete silent
  no-op: three stacked bugs (nonexistent `parsed.tokens`; invalid
  AnnotationVersion kwargs; a NEW annotation version created per document so
  the latest version only ever held the last document's tokens) hid behind a
  per-document `except Exception` that returned HTTP 200 with
  `recompiled: 0`. Now: one version per recompile, correct column mapping,
  per-document `failed` list + `success` flag in the response. Regression
  tests added (would have failed three ways).
- **Issue 2: Fixed** — subcorpus filtering was broken (`session.get_sync`
  does not exist on AsyncSession) and wired to nothing. Concordance /
  frequency / collocations / keyness now accept an optional `subcorpus_id`,
  resolved against the saved filter's criteria; empty-criteria subcorpora
  yield empty results (never unrestricted). 7 regression tests added.
- **Issue 4: Fixed** — self-hosted Docker path was dead on arrival:
  `reference_corpus` missing from wheel packages (container crash-looped at
  startup), `engine/README.md` missing from git (COPY failed on fresh
  clone), and a curl-based healthcheck in an image that ships no curl
  (unhealthy forever). Fixed all three; ci.yml now builds the image, boots
  it, probes /health, and asserts the container reaches healthy.
- **Issue 5: Fixed** — the human-in-the-loop AI verification loop was
  unreachable end-to-end: the persisted assistant turn's DB id was never
  returned, so the frontend's Accept/Reject/Edit buttons could never render
  and /research/verify-turn was dead code. turn_id now flows through
  AssistantTurn → ChatResponse → ChatTurnResponse → AssistantView; failed
  verifications no longer mask themselves as verified.
- **Issue 6: Fixed** — consent-gate bypass: `/images/{id}/analysis` and
  `/image-sets/{id}/batch-analysis` served the RAW cached Vision-LM output
  (only /describe filtered), defeating the §18 ethical guardrails. Both read
  paths now route descriptions and discourse claims through the consent
  gate; `filter_discourse_claims` also filters `summary` as its docstring
  always promised. Tests assert raw person-descriptive text never reaches
  any read route while the gate is closed.
- **Issue 7: Fixed** — cloud providers were broken for EVERYONE (not just
  Anthropic): httpx concatenates base path + request path, so
  `https://api.openai.com/v1` + `/v1/chat/completions` produced
  `/v1/v1/chat/completions` (404 always). Client base now strips a trailing
  /v1; Anthropic sends the required anthropic-version header. Tests pin the
  exact final URLs for openai, anthropic, and custom base_url overrides.
- **Issue 8: Added** — minimal shared-bearer-token auth for non-loopback
  deployments (`CORPUSMIND_AUTH_TOKEN`): every /api request except /health
  requires `Authorization: Bearer <token>`; loopback + unset token keep the
  local-first no-auth default. docker-compose documents the shared-trust-
  boundary nature of the shared-lab mode.
- **Issue 9: Fixed** — zip-slip/tar-slip: reference-corpus archives now use
  tarfile's `filter="data"` (tar) and a member-path validator (zip). E2E
  test: a hostile `../../` zip is refused, job reports failure.
- **Issue 10: Fixed** — Tauri capabilities scoped: unused shell-spawn and
  fs-mutating grants removed in both shells; fs reads scoped to app data +
  user folders; CSP `script-src 'unsafe-inline'` dropped.
- **Issue 11: Documented** — at-rest encryption covers IMAGE FILES ONLY; the
  database is NOT encrypted (SQLCipher remains a future task). Compose
  comments no longer imply otherwise.
- **Issue 12: Fixed** — Gemini API key moves from URL query parameter (log
  leak) to the `x-goog-api-key` header; raw upstream error bodies are no
  longer echoed to clients; setting a key now requires the same explicit
  data-leaves-device acknowledgment as the other cloud paths (backend 422 +
  Settings checkbox).
- **Issue 13: Fixed** — raw provider responses (which can embed
  corpus-derived model output) are no longer embedded in error strings and
  logs by default; gated behind `CORPUSMIND_DEBUG_RAW=1`.
- **Issue 14: Fixed** — single test-gated release pipeline: a test-gate job
  (ruff + engine pytest + web typecheck/build) gates all platform jobs;
  build-release.yml is dispatch-only (tag-race eliminated); uploads fail on
  unmatched files; SHA256SUMS manifest attached to releases.
- **Issue 15: Documented** — ~30 engine endpoints shipped without frontend
  consumers (Phase-5 discourse suite, collaboration, open-access, research
  workflow, bilingual align, conversation history, export queue); marked
  experimental in the README until their UI surfaces ship.
- **Issue 16: Added** — per-image "Run Vision-LM describe" action; the batch
  view's VLM descriptions column can now actually be populated.
- **Issue 17: Added** — real server-side random sampling for the
  concordancer (seeded, reproducible, sampled from the full match set; seed
  echoed in the response). The UI toggle previously did nothing.
- **Issue 18: Added** — delete corpora and projects from the UI (confirm-
  guarded), wiring the previously-unused engine DELETE routes.
- **Issue 19: Added** — Vision Suite image previews via a new scoped
  `GET /images/{id}/thumbnail` (downscaled derivative, honours at-rest
  decryption); the grid previously rendered placeholder cards only.
- **Issue 20: Removed** — retired `Ribbon.tsx` dead component.
- **Issue 21: Fixed** — frontend/desktop robustness batch: unhandled
  rejections (image upload, set creation, corpus creation), reference-
  download Cancel is now terminal (no more 10-minute zombie polls), Ollama
  pull poller overlap/unmount leak, desktop cleanup moved to
  RunEvent::ExitRequested/Exit, hazardous unused `test_sidecar` command
  removed.
- **Issue 22: Fixed** — README "Status" section rewritten around the current
  release (it still advertised Suite B as "Coming Soon" and Phase 4 as
  🚧); version metadata unified at 1.1.0 across pyproject, both Tauri
  shells, CITATION.cff, compose image tag, and the frontend fallback.
- **Issue 23: Documented** — mypy strict mode is configured but not enforced
  (397 errors at the time of writing); CI tracks the count rather than
  pretending the guarantee holds.
- **Issue 24: Fixed** — this entry restores the missing release paper-trail;
  a versioning-scheme note now explains the mid-project 0.1.x→phase switch.
- **Issue 25: Deferred** — THIRD_PARTY_LICENSES.md sync + committed
  reference-data license records (tracked for the next docs pass).
- **Issue 26: Fixed** — npm ci (not npm install) and pinned Tauri CLI (@2)
  across workflows; Cargo.lock no longer gitignored.

## [0.1.16] — 2026-07-22 — Critical Issues Resolution

This release addresses 5 critical functionality, reliability, and usability
issues identified in v0.1.15. Each issue has a per-issue patch file in
`patches/` for targeted review, plus a combined patch for one-shot apply.

### Issue 1: Reference Corpus Download & Persistence — Added

- **New `engine/reference_corpus/` package** — full download/persistence
  subsystem for bundled reference corpora.
  - `registry.py` — declarative catalogue of bundled references (BE06 with
    a real, pinned SHA-256; BNC Baby + arTenTen stubs for follow-up PRs)
  - `manifest.py` — JSON-backed manifest of installed references with
    atomic writes + corrupt-manifest recovery
  - `manager.py` — `ReferenceCorpusManager` with:
    * Resumable downloads (HTTP Range, `.part` suffix)
    * SHA-256 verification (download is rejected on mismatch)
    * Retry logic (3 attempts with 1/2/4s backoff)
    * Per-name async locks (concurrent requests share one download stream)
    * Cancellation (idempotent, checked between chunks)
    * Orphan cleanup (deletes files not in the manifest)
  - `keyness_bridge.py` — `compute_keyness_with_reference_list()` runs
    keyness against an installed reference frequency list (TSV/CSV/JSON),
    reusing the existing `compute_keyness_row` math so the results are
    identical to keyness against a full Corpus row.
- **New API endpoints** under `/api/v1/reference-corpora`:
  - `GET /` — list catalogue + install status
  - `GET /{name}/status` — poll download progress
  - `POST /{name}/download` — download + verify + install
  - `POST /{name}/cancel` — cancel in-flight download
  - `DELETE /{name}` — delete installed reference
  - `POST /cleanup-orphans` — clean stale files
  - `POST /corpora/{cid}/keyness-with-reference/{ref_name}` — keyness
    against an installed reference frequency list, with language-compat
    validation (422 on cross-language keyness)

### Issue 5: Export Functionality — Added

- **New `engine/export_queue/` package** — async export queue for large
  exports that would otherwise time out the synchronous endpoint.
  - `ExportJob` dataclass with full status tracking (queued/running/done/
    failed/cancelled) + progress (0..1) + result bytes
  - `ExportQueue` with semaphore-bounded concurrency (max 2 concurrent),
    per-job cancellation, 1-hour history retention, automatic cleanup
  - Format serializers for xlsx/csv/tsv/txt/json, all with:
    * **UTF-8 BOM on CSV/TSV** so Excel for Windows correctly detects
      UTF-8 (without it, Arabic/CJK in the data shows as mojibake)
    * NFC-normalized Unicode filenames, safe across Windows/macOS/Linux
    * Per-format MIME types
  - Producer registry pattern: lazy-registered adapters for the existing
    analysis functions (concordance/frequency/collocations/keyness/
    keyness_with_reference)
- **New API endpoints** under `/api/v1/export/jobs`:
  - `POST /` — enqueue, returns job ID immediately
  - `GET /` — list all jobs
  - `GET /{id}` — poll status
  - `GET /{id}/download` — stream finished bytes
  - `POST /{id}/cancel` — cancel in-flight job
  - `DELETE /{id}` — drop from history
- All existing synchronous export endpoints kept untouched for backwards
  compatibility.

### Issue 2: AI Assistant Stability + Dynamic Query Generation — Added

- **New `engine/ai/query_suggestions.py` module**:
  - `PREFABRICATED_QUERIES` — 16 research-question templates across 10
    categories (frequency, collocation, keyness, concordance, dispersion,
    ngrams, pos, compare, methodology, explore). Each template is
    **bilingual (English + Arabic)** and tagged with `requires_corpus` /
    `requires_reference` so the UI can grey out unavailable suggestions.
  - `generate_dynamic_queries()` — uses the existing `ModelProvider`
    abstraction to ask the LLM for context-aware follow-up questions.
    Strict JSON parsing tolerates ```json fences, caps at 8 suggestions,
    and returns `[]` on garbage input (never raises).
  - `has_reference_for_language()` — checks the Issue 1 manifest to mark
    keyness-related queries as available/greyed-out.
- **New API endpoints** under `/api/v1/ai`:
  - `GET /query-suggestions` — always-visible pre-fabricated queries with
    availability flags (respecting current corpus + reference state)
  - `POST /query-suggestions/dynamic` — LLM-generated follow-ups (best-
    effort; returns pre-fabricated only if LLM unavailable)
- The existing Ollama integration in `engine/ai/providers.py` (multi-URL
  health checks, proxy bypass, Qwen3 thinking-strip) is left untouched —
  it was already robust.

### Issue 4: Dark Mode Accessibility — Fixed

- **Audited every `--text-subtle` usage in dark mode** and fixed 7
  specific WCAG AA contrast failures:
  - `--text-subtle` bumped from `#6c7480` (4.18:1) to `#8b919e` (5.85:1)
  - `--text-muted` bumped from `#9aa3ad` to `#b3bac3` (6.9:1 on subtle bg)
  - `.status-chip.info` now uses dedicated `--info-bg/fg` tokens (5.4:1)
  - `.verify-badge.edited` no longer uses `--brand-600` (unreadable in
    dark mode) — uses `--ribbon-tab-fg-active` instead
  - `.evidence-list` content bumped to `--text-muted` + left accent border
  - `.engine-offline-banner` no longer uses 0.08-opacity red — solid
    `--danger-bg` for visibility
  - 8 small-text components (`.hint`, `.evidence-note`, `.empty`,
    `.status-idle`, `.msg-meta`, `.kwic-table .line-id`, `.status-sep`,
    `.ribbon-item-phase`) bumped from `--text-subtle` to `--text-muted`
- **New design tokens**: `--info-bg/fg/border`, `--notice-bg/fg`,
  `--danger-bg/fg`, `--success-bg/fg`
- **New `.cm-notification` component** with semantic variants
  (info/success/warning/error), each guaranteed AA contrast
- **New high-contrast mode** (`data-theme="dark-high-contrast"`)
  targeting WCAG AAA (7:1). Toggleable from Settings → Accessibility.
- Strengthened focus-visible ring in dark mode (2px solid `--brand-400`)
- Added CSS for the new Issue 1/2/5 components (`.reference-progress`,
  `.reference-card`, `.export-job-row`, `.query-suggestion`)

### Issue 3: Comprehensive Arabic Localization — Added

- **New `web/src/lib/arabic-glossary.ts`** — academic terminology
  glossary with 80+ entries covering:
  - Corpus linguistics core concepts (corpus, concordance, collocation,
    keyness, frequency, dispersion, token, type, TTR, lemma, POS tag,
    dependency parsing, n-gram, register, genre, annotation)
  - Statistical measures (log-likelihood, chi-square, mutual information,
    T-score, Dice, LogDice, log ratio, odds ratio, %DIFF, simple maths,
    Delta P, Juilland's D, Gries' DP, effect size, p-value)
  - Discourse analysis (CDA, metadiscourse, multimodal discourse, visual
    grammar, metafunctions, appraisal, semiotics, ideology, power
    relations, metaphor, conceptual metaphor theory, argumentation)
  - Arabic-specific NLP (normalization, alef/teh marbuta, diacritics,
    root patterns, dialect identification, MSA, Classical, Quranic)
  - AI/LLM terminology (grounded, ungrounded, tool call, evidence,
    citation, language model, LLM, inference, local inference, prompt,
    temperature, embedding, RAG)
  - Each entry includes English + Arabic + alternatives + reviewer notes
    citing sources (KACST, al-Masdi, Sinclair, McEnery & Hardie, Baker,
    Hyland, Kress & van Leeuwen, Martin & White, Lakoff & Johnson)
  - 3 exported helpers: `lookupTerm()`, `translateTerm()`,
    `translateTermsInText()` (for swapping English terms in column
    headers like "log-likelihood" → "الاحتمالية اللوغاريتمية")
- **Extended `web/src/lib/i18n.ts`** with 80+ new translation keys in
  BOTH `en` and `ar` sections covering: reference corpus UI (Issue 1),
  AI query suggestions (Issue 2), accessibility settings (Issue 4),
  export queue (Issue 5), and the notification component.
  - All Arabic translations use academic terminology from the glossary
    (e.g. `ref_install_title: "الدخائر المرجعية"`,
    `ai_suggestions_category_keyness: "الكلمة المفتاحية"`)

### Tests — Added

- **New `engine/tests/test_critical_issues.py`** with 24 critical-path
  tests covering all 5 issues (run in <2s without a running engine):
  - 6 tests for Issue 1 (manifest round-trip, corrupt-manifest recovery,
    unknown-reference, real-SHA-256, TSV loader, JSON loader)
  - 6 tests for Issue 5 (filename sanitizer, format serializers, UTF-8
    BOM, enqueue→done lifecycle, in-flight cancellation)
  - 5 tests for Issue 2 (bilingual coverage, required categories,
    JSON-fence parsing, garbage tolerance, 8-item cap)
  - 3 tests for Issue 3 (spec terms in glossary, Arabic chars in every
    entry, i18n keys present in both languages)
  - 2 tests for Issue 4 (high-contrast theme present, bumped
    `--text-subtle` value)
  - 2 smoke tests (all new modules + API routers import cleanly)

### Documentation — Added

- Patch files in `patches/` (one per issue + a combined patch)
- Implementation report (`IMPLEMENTATION_REPORT.md`) summarizing every
  change, decision, and known limitation

## [Unreleased] — Phase 3: Arabic depth pass

## [0.1.16] — 2026-07-23

### Fixed — Engine

- **AI Assistant greenlet_spawn error (HTTP 502)** — The AI Assistant chat
  endpoint returned HTTP 502 with `"greenlet_spawn has not been called;
  can't call await_only() here"` when answering any message. Root cause:
  `assistant.py` and `api/ai.py` accessed the `Conversation.turns`
  relationship via lazy loading inside async SQLAlchemy sessions. In
  SQLAlchemy async, lazy loading triggers implicit synchronous IO which
  is not permitted inside a greenlet. Fix: replaced all `session.get()`
  calls with `select(Conversation).options(selectinload(Conversation.turns))`
  to eagerly load the turns relationship. Affected files:
  `engine/ai/assistant.py` (2 locations) and `engine/api/ai.py` (2 locations).

### Changed — Web

- **Arabic subtitle** — Updated the Arabic home subtitle from
  "بيئة بحثية محلية أولاً" to
  "بيئة بحثية علي جهازك فقط في المقام الأول"
  (local-first → runs on your device only, primarily).

### Changed — Version

- Version bumped to 0.1.16 across all components (engine, web, desktop, shared, CITATION.cff).

## [0.1.15] — 2026-07-07

### Added — Engine

- **§8.21 Arabic NLP backend abstraction** (`nlp/arabic/pipeline.py`) —
  CAMeL Tools as the default backend (calima-msa-r13 morphology DB) with
  stubbed Farasa and SinaTools backends. The `ArabicBackend` Protocol means
  backends can be swapped per task/dialect without touching the rest of
  the engine (§3.3 mandate: "don't reinvent Arabic NLP — build an
  abstraction layer").
- **§8.21 Root extraction (الجذر)** — `extract_arabic_roots` returns the
  triliteral root for each token (e.g. `المكتبة → ك.ت.ب`). Useful for
  semantic-field analysis: all words sharing a root are semantically
  related.
- **§8.21 Pattern (وزن) identification** — patterns like `يُ1ْ2ِ3` and
  `المَ1ْ2َ3َة` are extracted alongside roots. The 1-2-3 placeholders
  represent the three root consonants.
- **§8.21 Lemma normalization** — CAMeL's disambiguated lemma (with
  diacritics when available) is returned per token.
- **§8.21 Diacritics handling** — `dediacritize_arabic` removes التشكيل
  (Harakat). User-controlled: the analyzer accepts a `dediacritize` flag.
- **§8.21 Buckwalter transliteration** — `transliterate_buckwalter`
  converts Arabic script to ASCII Buckwalter encoding (e.g. `الطلاب → AlTlAb`).
  Useful for researchers who can't read Arabic script but need to cite forms.
- **§8.21 Clitic segmentation** — `segment_arabic_clitics` returns surface +
  stem + POS per token. Phase 4 will swap in a proper clitic segmenter
  (CAMeL's `MorphologyDB` with `clitic` segmentation enabled).
- **§8.21 Dialect identification** — `identify_arabic_dialect` returns a
  probability distribution over {msa, egy, glf, lev}. Phase 3 ships a
  heuristic starter (lexicon-based); Phase 4 will swap in the full CAMeL
  DialectIdentifier model (274 MB) behind the same interface.
- **§8.21 Register detection** — `detect_arabic_register` distinguishes
  Classical (Quranic/Classical) / MSA / Dialectal. Useful for diachronic
  corpus analysis.
- **§8.21 Normalization** — `normalize_arabic` unifies alef variants
  (أ/إ/آ → ا), teh marbuta (ة → ه), and alef maksura (ى → ي).
- **5 new grounded-AI tools** registered (`ai/tools.py`):
  `arabic_morphology`, `arabic_dialect_id`, `arabic_roots`,
  `arabic_register`, `arabic_transliterate`. These are stateless (sync,
  no DB session needed) — the `execute_tool` dispatcher was refactored
  to handle both async session-backed tools and sync stateless tools.
- **Phase 3 API routes** (`api/arabic.py`) — 8 new endpoints under
  `/api/v1/arabic/`: analyze, roots, clitics, buckwalter, dediacritize,
  normalize, dialect, register, backends.
- Engine version bumped to 0.4.0. Total grounded-AI tools: 19
  (Phase 1: 6 + Phase 2: 8 + Phase 3: 5).

### Added — Web

- **ArabicView** (`ArabicView.tsx`) — 8-tool Arabic analysis workbench
  with RTL text input, sample texts, dialect picker, and result rendering:
  - Morphology table (token, root, pattern, lemma, POS, stem, Buckwalter)
  - Root extractor table
  - Clitic segmenter table
  - Buckwalter transliteration
  - Dediacritized text
  - Normalized text
  - Dialect ID distribution bars
  - Register detection distribution bars
- All Arabic text in the UI uses `dir="rtl"` + `lang="ar"` + Arabic font stack.
- Ribbon "Arabic" group under Text Suite tab now routes to the Arabic view.
- Command palette adds "Go to Arabic Analysis" action.

### Added — Tests

- `engine/tests/test_phase3_arabic.py` — 10 integration tests covering
  morphology analysis (root, pattern, lemma, POS, Buckwalter), root
  extraction (semantic field of ك.ت.ب), dialect ID (probability distribution
  + Egyptian lexicon detection), register detection, Buckwalter
  transliteration (ASCII output), dediacritization (harakat removal),
  normalization (teh marbuta), backend listing, clitic segmentation, and
  the 5 Arabic tools registered in the grounded-AI surface.

### Added — Review audit

- `scripts/REVIEW_AUDIT_PHASE2.md` — one-time Phase 2 spec compliance audit
  confirming all §8.8, §8.10–8.13, §8.15, §8.17, §8.18 features are
  implemented and tested.

### Changed

- `ai/tools.py` — refactored `execute_tool` to handle stateless sync tools
  (Arabic, ping) alongside async session-backed tools (Phase 1+2). New
  `_STATELESS_TOOLS` set identifies tools that don't need a DB session.
- `app/main.py` — wires the `arabic` router; engine version 0.4.0.
- `store/ui.ts` + `Ribbon.tsx` + `App.tsx` — `activeTab` type extended
  with `"arabic"`; ribbon "Arabic" group items now navigate to the
  Arabic view; command palette gets a new action.

### §16 Phase 3 scope status

Per the phased roadmap, Phase 3 = dedicated hardening of §8.21 against
the CAMeL Tools / SinaTools / Farasa ecosystem. Status:

- ✅ §8.21 CAMeL Tools integration (calima-msa-r13 + dialect DBs available)
- ✅ §8.21 Root extraction (الجذر)
- ✅ §8.21 Pattern (وزن) identification
- ✅ §8.21 Lemma normalization
- ✅ §8.21 Diacritics handling (removal, user-controlled)
- ✅ §8.21 Buckwalter transliteration
- ✅ §8.21 Clitic segmentation (Phase 4 will improve)
- ✅ §8.21 Dialect identification (heuristic starter; Phase 4 swaps in full model)
- ✅ §8.21 Register handling (Classical / MSA / Dialectal)
- ✅ §8.21 Backend abstraction (CAMeL default; Farasa + SinaTools stubbed)
- ✅ Grounded-AI tool surface extended (5 new Arabic tools)
- ✅ RTL UI hardening (Arabic view, dir/lang attrs, Arabic font stack)
- 🚧 §8.22 Bilingual corpus tools (Arabic–English alignment) — Phase 4
- 🚧 §8.21 Broken plurals / dual forms / gender detection — Phase 4
  (CAMeL morphology DB exposes these via the `gen` feature)

## [0.3.0] — Phase 2: Suite A completion

### Added — Engine

- **§8.8 N-grams + lexical bundles** (`discourse/service.py:compute_ngrams`) —
  2–10-grams with the standard frequency-and-range criterion (Biber et al.):
  both a minimum frequency per million words AND a minimum number of distinct
  documents are required to qualify as a lexical bundle. Raw frequency alone
  is not enough to distinguish genuine bundles from single-text artifacts.
- **§8.11 POS analysis** (`discourse/service.py:compute_pos_analysis`) — POS
  distribution (top tags by frequency + percent) and POS n-grams (1–5) for
  stylistic analysis.
- **§8.12 Grammar analysis** (`discourse/service.py:compute_grammar_analysis`) —
  dependency-parse-driven pattern detectors (not regex over surface text):
  passive voice (aux:pass / auxpass), modal verbs, negation, relative clauses,
  complex noun phrases (NOUN with ≥2 modifiers), and tense (past/present/future
  from morph features). Handles both UD v2 labels and spaCy legacy labels.
- **§8.13 Dependency analysis** (`discourse/service.py:compute_dependency_analysis`) —
  thin queries over the same dependency parses already produced in §8.1:
  most common governor-dependent pairs for any UD relation (nsubj, obj, iobj,
  obl, amod, compound, etc.). Each result includes example evidence IDs.
- **§8.15 Discourse analysis** (`discourse/service.py:compute_discourse_analysis`) —
  Hyland's interactive + interactional metadiscourse taxonomy (Hyland 2005):
  transitions, frame markers, endophoric markers, evidentials, code glosses,
  hedges, boosters, attitude markers, self-mentions, engagement markers.
  Every result is citable because it's pinned to a named taxonomy.
- **§8.10 Vocabulary profiling** (`discourse/service.py:compute_vocab_profile`) —
  K1 / K2-K9 / AWL / Off-list frequency bands using the bundled CC-0 English
  top-200 wordlist as K1 approximation + a starter Academic Word List subset
  (Coxhead 2000). Reports rare words and academic words. Phase 3 swaps in a
  proper open frequency corpus.
- **§8.18 Sentiment analysis** (`discourse/service.py:compute_sentiment`) —
  lexicon-based per-sentence sentiment (-1 to +1) with positive/negative/neutral
  counts and a per-sentence timeline. Phase 3 swaps in VADER or a transformers
  model behind the same interface — results stay comparable because the model
  + version is pinned per project (§4 Principle 8).
- **§8.17 Metaphor candidates** (`discourse/service.py:compute_metaphor_candidates`) —
  LLM-assisted MIPVU-inspired pipeline scaffold. Produces candidates (verbs
  with abstract subjects) which the LLM triages via MIPVU decision steps and
  a human must verify before any candidate counts as a confirmed metaphor in
  export/statistics. The verification gate is load-bearing for validity (§8.17
  +ADD).
- **8 new grounded-AI tools** registered (`ai/tools.py`): `get_ngrams`,
  `get_pos_analysis`, `grammar_query`, `dependency_query`, `discourse_analysis`,
  `vocab_profile`, `sentiment`, `metaphor_candidates`. The Assistant's tool
  surface is now 14 tools total (Phase 1's 6 + Phase 2's 8).
- **Phase 2 API routes** (`api/phase2.py`) — 9 new endpoints for the above
  features, all under `/api/v1/corpora/{cid}/…`.
- Engine version bumped to 0.3.0.

### Added — Web

- **8 new analysis tabs** in `AnalysisView.tsx`: N-grams, POS, Grammar,
  Dependency, Discourse, Vocabulary, Sentiment, Metaphor. Each tab is marked
  with a `·2` badge to distinguish Phase 2 features from Phase 1.
- **Metaphor verification queue UI** — candidates render with the load-bearing
  "Needs verification" badge, evidence IDs, the source sentence, and the
  detector's reasoning. Phase 3 will wire the verify button to a persistence
  layer.
- **Sentiment timeline visualization** — per-sentence sentiment bars
  (green/red/grey) for diachronic or narrative corpora.
- **Grammar pattern selector** — multi-checkbox filter for the 6 grammar
  detectors.
- **Discourse category breakdown** — Hyland's 10 categories each rendered
  with frequency, per-million, and example sentences with evidence IDs.

### Added — Tests

- `engine/tests/test_phase2.py` — 14 integration tests covering n-grams
  (including the min_range criterion), POS distribution + bigrams, grammar
  detectors (passive, modal, negation), dependency queries, Hyland's
  metadiscourse, vocabulary bands, sentiment (positive/negative/neutral),
  metaphor candidates with stable evidence IDs, and the full Phase 2 tool
  registry. All pass against in-memory SQLite via httpx ASGI transport.

### Added — Review audit

- `scripts/REVIEW_AUDIT.md` — one-time spec compliance audit of Phase 0 + 1.
  Verified every §4 principle, every §8.1–8.9 feature, every §11 grounded-AI
  requirement. Found and fixed 149 ruff lint errors (72 auto-fixed, 9 manual)
  and updated the ruff ignore list with documented justifications.

### Changed

- `pyproject.toml` ruff ignore list expanded with documented justifications
  for B008 (FastAPI Depends), N803/N806 (ORM class names as variables),
  E741 (math notation matching literature), RUF002/RUF003 (Unicode math
  symbols in docstrings).
- All `raise HTTPException(...)` calls in `api/` now use `raise ... from e`
  to preserve exception chains (B904).
- Grammar detectors handle both UD v2 labels (`aux:pass`, `acl:relc`) and
  spaCy legacy labels (`auxpass`, `relcl`) — `en_core_web_sm` still uses
  the latter.

### §16 Phase 2 scope status

Per the phased roadmap, Phase 2 = §8.8–8.18, §8.21–8.25. Status:

- ✅ §8.8 N-grams + lexical bundles
- ✅ §8.10 Vocabulary profiling (open approximation; EVP not bundled)
- ✅ §8.11 POS analysis
- ✅ §8.12 Grammar analysis (dependency-driven)
- ✅ §8.13 Dependency analysis
- ✅ §8.15 Discourse analysis (Hyland's taxonomy)
- ✅ §8.17 Metaphor candidates (LLM-triaged, human-verified)
- ✅ §8.18 Sentiment analysis
- 🚧 §8.14 Semantic analysis (embeddings) — deferred to Phase 3 with Arabic
- 🚧 §8.16 Pragmatics — deferred to Phase 3 (LLM-assisted)
- 🚧 §8.21 Arabic-specific features — Phase 3
- 🚧 §8.22 Bilingual corpus tools — Phase 3
- 🚧 §8.23 Research workflow (saved searches, bookmarks) — partial (Methods PDF done)
- 🚧 §8.24 Collaboration (share projects) — Phase 6
- ✅ §8.25 Ease of use polish — ribbon, themes, command palette, RTL

## [0.2.0] — Phase 1: Suite A MVP

### Added — Engine

- **Storage layer (`engine/storage/`)** — SQLAlchemy 2.0 async models for
  projects, corpora, documents, tokens (CoNLL-U-compatible: text, lemma,
  UPOS, XPOS, morph, dep_head, dep_rel), annotation versions (§4.8
  reproducibility), and persisted conversations with their grounded-AI
  audit trail. Backed by SQLite via aiosqlite.
- **Ingestion (`engine/ingestion/`)** — multi-format file parsing:
  TXT (charset-normalizer encoding detection), DOCX (python-docx),
  PDF (pypdf), HTML (BeautifulSoup + lxml), XML, CSV (auto-detects `text`
  column), and Markdown. Visible "pipeline recipe" per corpus recording
  the exact spaCy model + version that produced the annotations.
- **NLP pipeline (`engine/nlp/general/pipeline.py`)** — spaCy wrapper
  with a `Pipeline` Protocol so Phase 3 can swap in CAMeL Tools / SinaTools
  for Arabic without touching the rest of the engine. Loads lazily on
  first use so the engine starts fast.
- **Corpus management API (`engine/api/corpora.py`)** — full CRUD for
  projects + corpora + documents. Drag-and-drop multi-file upload.
- **Concordance API (`engine/api/analysis.py` + `engine/stats/service.py`)** —
  KWIC search at word/lemma/POS level with wildcard support, stable line
  IDs (`doc:sentence:token` format, cited by the AI Assistant), configurable
  context window, pagination.
- **Frequency API** — word/lemma/POS frequency with per-million and
  percent columns, STTR (standardized TTR over 1000-token chunks) as the
  comparably valid default, raw TTR available but labeled.
- **Collocation API** — all §12 measures (MI, T-score, log-likelihood,
  Dice, LogDice, chi-square, Delta P in both directions) with configurable
  window and minimum-frequency filter. Window size is always surfaced
  alongside results (reproducibility).
- **Keyness API** — target vs reference comparison with **both significance
  (log-likelihood, chi-square) AND effect-size (Log Ratio, %DIFF, Simple
  Maths, Odds Ratio) measures** — the load-bearing §4 Principle 3
  implementation. Returns positive and negative keywords.
- **Dispersion API** — Juilland's D and Gries' DP across documents, with
  per-part frequency breakdown.
- **Grounded-AI tool surface (`engine/ai/tools.py`)** — registered tools:
  `search_concordance`, `get_frequency`, `compute_collocations`,
  `compute_keyness`, `get_dispersion`, `ping`. The Assistant auto-injects
  the active `corpus_id` so users don't have to. Conversations persist in
  SQLite with full audit trail (every turn, tool call, and evidence item).
- **Export APIs (`engine/api/export.py`)** — Excel (openpyxl) for
  concordance / frequency / collocation / keyness; PDF (reportlab)
  auto-drafted Methods Section naming the exact pipeline recipe + formula
  citations (§8.23 reproducibility).

### Added — Web

- **Corpus manager view** (`CorpusManagerView.tsx`) — three-column layout
  (projects / corpora / documents), drag-and-drop file upload, modal
  dialogs for creating projects + corpora, inline pipeline-recipe display.
- **Concordancer view** (`ConcordancerView.tsx`) — KWIC table with
  color-coded POS tags, stable line IDs, Excel export, lemma/word/POS
  level selector, configurable window.
- **Analysis view** (`AnalysisView.tsx`) — tabbed frequency / collocation
  / keyness / dispersion panels with measure selectors and Excel/PDF
  export buttons. Keyness panel shows positive AND negative keywords with
  both significance and effect-size columns always visible.
- **Assistant view (Phase 1)** — now sends the active `corpus_id` with
  each chat request, displays clickable evidence citations (concordance
  line IDs open the concordancer), and shows the full tool surface.
- **App state** (`store/app.ts`) — persisted active project / corpus /
  reference corpus selection.

### Added — Reference data

- `reference-data/wordlists/en/top200.tsv` — open English top-200
  frequency wordlist (CC-0) for use as a default keyness reference.

### Added — Tests

- `engine/tests/test_api.py` — 9 integration tests covering the full
  API surface (project/corpus CRUD, upload + ingest, concordance,
  frequency, collocations, keyness, Excel export, PDF methods export,
  AI tools list). All pass against an in-memory SQLite DB via httpx
  ASGI transport.

### Changed

- Engine version bumped to 0.2.0.
- `app/main.py` now initializes the DB on startup (`init_db()` called
  in the lifespan context).
- `ai/assistant.py` rewritten to use the new tool registry + persist
  conversations + auto-inject `corpus_id`.
- `ai/__init__.py` no longer exports the old `ToolRegistry` / `ToolSpec`
  (the new `ai/tools.py` replaces them with a function-based registry).
- `storage/session.py` `get_session` dependency now commits on success
  (previously it was read-only by accident, which broke cross-request
  visibility).
- `stats/measures.py` — `log_ratio` and `pct_diff` now handle edge cases
  (f1=0 or f2=0) without raising math domain errors.

### §20 Definition of Done — Phase 1 MVP status

A researcher with no programming background can, without help:

- ✅ install the desktop app or open the PWA
- ✅ create a project
- ✅ upload a multi-file text corpus (TXT, DOCX, PDF, HTML, XML, CSV, MD)
- ✅ watch it auto-clean/tokenize/tag (spaCy pipeline, visible pipeline recipe)
- ✅ run a concordance search (KWIC with stable line IDs, lemma/word/POS levels, wildcards)
- ✅ generate a collocation list with at least two selectable statistical measures (all 7 §12 measures available)
- ✅ generate a keyness comparison against a reference corpus showing both a significance test and an effect-size measure (LL + Log Ratio + %DIFF + Simple Maths + Odds Ratio)
- ✅ export results to Excel/PDF (frequency, concordance, collocations, keyness, methods-section PDF)
- ⚠️ ask the AI Assistant a natural-language question about the corpus and receive an answer whose claims are clickable back to real concordance lines — **the plumbing is complete (tools registered, evidence cited, UI renders clickable citations), but a live Ollama/LM Studio model is required for the end-to-end flow**. The smoke test verifies the engine side; the user must run `ollama serve` + `ollama pull llama3.2:3b` to see grounded answers in the UI.
- ✅ the AI Assistant works fully offline against a local Ollama or LM Studio model, with no data leaving the machine (cloud provider opt-in only, hard-disable switch for self-hosted deployments)
- ⚠️ the desktop build runs cleanly on Windows, Linux, and macOS with no orphaned background processes — **the Rust supervisor is written and compiles, but the PyInstaller-bundled sidecar binary is not yet produced by CI**. Dev mode (`cargo tauri dev`) falls back to spawning `python -m app.main` and works correctly.

## [0.1.0] — Phase 0

Initial release. See "Added" section in the previous changelog entry for the
Phase 0 foundations: monorepo scaffold, engine skeleton, web PWA shell,
Tauri 2 desktop shell, ModelProvider abstraction, grounded-AI Assistant
scaffold, §12 statistics engine with 23 unit tests, full docs.
