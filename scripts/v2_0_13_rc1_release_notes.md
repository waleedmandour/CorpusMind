# CorpusMind v2.0.13-rc1 — Pre-release notes

**Pre-release — metadata handling & analysis; AI assistant coverage.**

This release completes the metadata lifecycle end-to-end and upgrades the
grounded AI assistant to cover every corpus feature the app exposes.

## Metadata handling & analysis

- **Project metadata profile** — the dormant `Project.metadata_schema` is now
  a versioned, typed profile (enum/string/text/integer/date/language) with
  EN + AR labels, controlled vocabularies and `personal_data` marks. A
  default profile is auto-seeded; legacy metadata keeps validating unchanged.
- **Get metadata IN** — CSV/TSV/XLSX/JSON sidecar import with a mandatory
  dry-run report (Arabic encodings honored: utf-8-sig, cp1256, utf-16);
  TEI `teiHeader` harvesting at ingest (`parse_file()` output stays
  byte-identical); optional batch metadata on upload.
- **Get metadata OUT** — metadata sheet export (xlsx/csv/json),
  subcorpus-membership workbook (sampling frames), DataCite 4.x JSON for the
  Zenodo DOI flow.
- **Validate & audit** — write-time validation (types, ranges, enums, ISO
  8601 dates, ISO 639 languages via babel) with per-file error isolation, and
  a full provenance trail (`metadata_audit`) for every mutation.
- **Analyze** — group-frequency pivot with date bucketing and profile
  ordering; `comparison_meta` stability warnings (5 docs / 2,000 tokens) on
  every scoped comparison; metadata-group keyness endpoint; honest subcorpus
  scoping across n-grams, POS, sentiment and per-text comparison.
- **Web UI** — metadata manager, import wizard, value suggestions, coverage
  panel; bilingual EN/AR throughout.

## AI assistant

- Tool registry grows from 28 to 40+: metadata schema/distribution, document
  listing, grouped frequency, readability, learner CAF, OCR
  search/frequency/keyness, subcorpus catalogue, learner errors, CIA,
  collocation networks, vector KWIC, document stats and more.
- Existing analysis tools gained `subcorpus_id` scoping; group comparisons
  carry size-annotated `comparison_meta` and the assistant is instructed to
  refuse or qualify unstable comparisons.
- Corpus snapshots and overview carry metadata coverage; question-named
  metadata fields are pre-fetched as live context; new `metadata`/`coverage`
  evidence kinds; deterministic grounding verification with a corrective pass.

## Platform

- Zero new runtime dependencies (babel was already shipped; its lazy import
  is now PyInstaller-wired).
- Engine suite: **1,454 passing tests** (1,343 baseline + 111 new), web
  vitest 79 passing, ruff clean.
- Version lockstep across all surfaces; `engine/pyproject.toml` uses the PEP
  440 normalized `2.0.13rc1`; both User Guide PDFs regenerated for the rc1 tag.

**Full details:** [CHANGELOG.md](https://github.com/waleedmandour/CorpusMind/blob/main/CHANGELOG.md)
