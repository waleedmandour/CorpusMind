# CorpusMind v2.0.14-rc1 — Pre-release notes

**Pre-release — metadata handling & analysis; AI assistant coverage.**
The files carry `2.0.14`; the tag and this GitHub pre-release carry
`v2.0.14-rc1` (a `-rc1` suffix on an unchanged release number would sort
OLDER than the released 2.0.13 under semver, and Tauri's Windows MSI
target needs a numeric product version).

This release completes the metadata lifecycle end-to-end and upgrades the
grounded AI assistant to cover every corpus feature the app exposes.

## Metadata handling & analysis

- **Project metadata profile** — the dormant `Project.metadata_schema` is now
  a versioned, typed profile (enum/string/text/integer/date/language) with
  EN + AR labels, controlled vocabularies and `personal_data` marks. A
  default profile is auto-seeded; legacy metadata keeps validating unchanged
  (unknown enum values and free-text language values are soft warnings,
  never rejections).
- **Get metadata IN** — CSV/TSV/XLSX/JSON sidecar import with a mandatory
  dry-run report (Arabic encodings honored: utf-8-sig, cp1256, utf-16);
  TEI `teiHeader` harvesting at ingest with the text's own date from
  `creation`/`sourceDesc` (publicationStmt dates the electronic edition and
  is deliberately not used); optional batch metadata on upload. Sidecar-named
  files (`metadata.csv` & friends) are REJECTED at upload with a pointer to
  the import endpoint — a metadata sheet can never become corpus text.
- **Get metadata OUT** — metadata sheet export (xlsx/csv/json) and a
  subcorpus-membership workbook (sampling frames). The staged DataCite 4.x
  export is retired before the tag: it derived `publicationYear` from the
  earliest text year, which is not the corpus's publication year.
- **Validate & audit** — write-time validation (types, ranges, enums, ISO
  8601 dates, ISO 639 languages) with per-file error isolation, and
  a full provenance trail (`metadata_audit`) for every mutation.
- **Analyze** — group-frequency pivot with date bucketing and profile
  ordering; `comparison_meta` stability warnings on every scoped comparison
  (thresholds are an uncited heuristic, so they are configurable via
  `CORPUSMIND_COMPARISON_MIN_DOCS` / `_MIN_TOKENS` and echoed in every
  response); metadata-group keyness with target AND reference scoping;
  honest subcorpus scoping across dispersion, n-grams, POS and sentiment —
  every analysis either filters by the requested subcorpus or answers 404,
  never silently returns whole-corpus numbers.
- **Group comparisons on per-text rates** — pooled token counts hide
  between-text variation (Brezina & Meyerhoff 2014), so every group pivot
  can carry a per-text comparison of one term: Mann–Whitney U /
  Kruskal–Wallis on per-text normalized rates plus a rank-based effect
  size.
- **Web UI** — metadata manager, import wizard, value suggestions, coverage
  panel, and a corpus-wide subcorpus selector that scopes every analysis
  request; bilingual EN/AR throughout.

## AI assistant

- Tool registry grows from 28 to 40+: metadata schema/distribution, document
  listing, grouped frequency, readability, learner CAF, OCR
  search/frequency/keyness, subcorpus catalogue, learner errors, CIA,
  collocation networks, vector KWIC, document stats, semantic analysis and
  more.
- Multi-round tool loop (up to three rounds: compute → read a random
  concordance sample → interpret) so "check the distribution, then compare"
  questions can actually run; every answer is deterministically verified
  against tool output — quoted concordance lines and large numbers are
  checked and one corrective rewrite is attempted — because models have
  been observed to make false inferences about concordance lines and to
  alter lines they quote.
- Existing analysis tools gained `subcorpus_id` scoping; `get_frequency`
  accepts the frequency panel's on-screen settings (min_freq, include_punct,
  stopword list); `get_dispersion` reports DP-norm alongside DP;
  `compute_keyness` accepts a bundled reference frequency list;
  group comparisons carry size-annotated `comparison_meta` and the
  assistant is instructed to refuse or qualify unstable comparisons.
- Corpus snapshots and overview carry metadata coverage; question-named
  metadata fields are pre-fetched as live context; the snapshot cache is
  keyed on the global data epoch so a summary can never predate the last
  edit; new `metadata`/`coverage` evidence kinds.

## Platform

- Engine suite: **1,463 passing tests, 3 environment-skipped** (1,466
  collected on the release commit with the spaCy model and the CAMeL
  Arabic data pack provisioned), web vitest 79 passing, ruff clean,
  mypy strict report shows no per-package regression.
- `babel` is now a DECLARED engine dependency (`babel>=2.18` in
  `engine/pyproject.toml`) — the ISO 639 validation used it without
  declaring it.
- Version lockstep across all surfaces at `2.0.14`; the release plan's
  "parser output stays byte-identical" rule is amended for markup leaks
  only (XML comments, TEI headers, non-TEI `<header>/<metadata>` blocks —
  metadata must never be corpus text). Both User Guide PDFs are
  regenerated for the `2.0.14` file version.

**Full details:** [CHANGELOG.md](https://github.com/waleedmandour/CorpusMind/blob/main/CHANGELOG.md)
