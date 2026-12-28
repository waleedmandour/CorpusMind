# TEI round-trip export — deliberately deferred (v2.0.13-rc1)

**Status:** NOT implemented in rc1 (Workstream C3, priority P2). This file is
the clearly-marked TODO the build prompt requires — the endpoint is omitted
rather than shipping a half-correct TEI writer.

## What was shipped instead

- `extract_tei_metadata()` (`engine/ingestion/parsing.py`) — TEI **in**: the
  `teiHeader` is harvested into `Document.meta` at ingest.
- `POST /corpora/{cid}/export/metadata.{xlsx|csv|json}` — metadata **out** as
  sheets (`engine/api/export.py`).
- ~~`GET /corpora/{cid}/metadata/datacite` — DataCite 4.x citation JSON~~ —
  **retired in v2.0.14** before it ever shipped in a tagged release: it
  derived `publicationYear` from the earliest year in document meta, and the
  earliest text year is not the corpus's publication year. Revisit only with
  citation metadata modelled explicitly (publisher/year per release, not per
  text).

## What the deferred endpoint must do

`POST /corpora/{cid}/export/tei`, streaming per-document TEI:

1. Generate a `teiHeader` from `Document.meta`:
   - `titleStmt/title` ← `title` (or filename);
   - `titleStmt/author` ← `author`;
   - `publicationStmt/date[@when]` ← `date` (ISO 8601 only — non-ISO values
     must degrade to `<date>text</date>` without `@when`);
   - `sourceDesc/bibl` ← `source`;
   - `profileDesc/textClass/keywords` ← `keywords` (+ `@scheme`);
   - `profileDesc/langUsage/language[@ident]` ← `language`.
2. Emit `cleaned_text` inside `<body>` as `<p>` paragraphs (split on blank
   lines — the same paragraph boundaries ingest produced).
3. Respect the privacy rule (D5): `personal_data` fields never emit.
4. Byte-identity discipline: the export must be reproducible — same corpus
   state, same bytes (pin with a golden-file test before shipping).

## Acceptance for a future release

- Round-trip property: `extract_tei_metadata(export(doc))` reproduces the
  stored meta keys it consumes.
- `cleaned_text` in `<body>` equals the stored text after whitespace
  normalization (paragraph-per-`<p>`).
- Streaming (not one giant in-memory string) for large corpora.
