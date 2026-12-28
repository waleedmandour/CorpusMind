"""
High-level ingestion service: parse file → clean → tokenize/tag → persist.

Used by the corpus-management API (§8.1, §8.2).
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from ingestion.parsing import extract_tei_metadata, parse_file
from nlp.general.pipeline import get_pipeline
from storage.models import AnnotationVersion, Corpus, Document, MetadataAudit, Project, Token

log = get_logger(__name__)


async def ingest_document(
    session: AsyncSession,
    corpus: Corpus,
    filename: str,
    raw: bytes,
    *,
    metadata: dict | None = None,
    language: str | None = None,
) -> Document:
    """Parse, clean, tokenize, tag, and persist one document into `corpus`."""
    lang = language or corpus.language or "en"
    # v2.0.3 rebuild: parse_file is CPU-bound (RTF stripping runs at a few
    # MB/s) and was called directly in this async function — a 50 MB RTF
    # froze the event loop for ~15 s. Same rationale as the parse_document
    # to_thread wrap below (Fix #2).
    # v2.0.6: the declared corpus language is passed through so legacy
    # single-byte codepage text (cp1256 Arabic, cp1255 Hebrew, …) gets a
    # deterministic decode candidate instead of statistical guesswork.
    # v2.0.13-rc1 (B2): the TEI header is harvested in the SAME worker pass
    # as the parse — additive, never touches the text path; parse_xml keeps
    # decomposing <teiHeader> and cleaned_text stays byte-identical.
    def _parse_and_harvest(filename: str, raw: bytes, lang: str) -> tuple[str, str, str, dict | None]:
        cleaned, fmt, enc = parse_file(filename, raw, language=lang)
        return cleaned, fmt, enc, extract_tei_metadata(raw)

    cleaned_text, fmt, encoding, tei_meta = await asyncio.to_thread(
        _parse_and_harvest, filename, raw, lang
    )

    # Detect language if not pinned (best-effort — falls back to corpus default)
    detected = lang
    try:
        if not language and len(cleaned_text) > 100:
            from langdetect import detect
            detected = detect(cleaned_text[:2000])
    except Exception:
        pass  # langdetect occasionally throws on very short / noisy text

    # Run the NLP pipeline FIRST — before any DB write.
    # Fix #2: spaCy's parse_document() is CPU-bound and synchronous.
    # Calling it directly in an async function blocks the entire event loop,
    # freezing all other API requests. Wrap in asyncio.to_thread() so it
    # runs on a thread pool without blocking.
    #
    # post-2.0.4 write-lock fix: the Document INSERT used to be flushed BEFORE
    # parse_document(), which opened a SQLite write transaction and then held
    # it across the entire (potentially minutes-long) parse — a 1.5 MB text
    # held it for ~44 s in the repro. Any concurrent write in that window
    # (e.g. changing the corpus tagset, deleting a document) blocked on the
    # writer lock, exhausted the 30 s busy timeout, and died with
    # OperationalError("database is locked") → a bare HTTP 500 "Internal
    # Server Error". Parsing before the first statement keeps the write
    # transaction short (INSERTs only, bounded by bulk-insert time), so
    # concurrent writes wait at most seconds, inside the busy timeout.
    pipeline = get_pipeline(backend="spacy", language=lang)
    info = pipeline.info()
    # v1.2.12: when the real tagger model could not be loaded, the pipeline
    # runs blank (tokenization only). Record that on the version row and the
    # corpus recipe — silently claiming the requested model name is how a
    # POS-less corpus used to pass unnoticed (field report: POS-KWIC empty).
    if info.degraded:
        log.warning(
            "ingest_degraded_pipeline",
            language=lang,
            model=info.model_name,
            hint="Tokens will be stored with pos='X' and surface-form lemmas. "
                 "POS/lemma analyses will be empty until the model is available "
                 "and the corpus is recompiled.",
        )
    model_label = f"{info.backend}:{info.model_name}" + (":degraded-blank" if info.degraded else "")
    parsed = await asyncio.to_thread(pipeline.parse_document, cleaned_text)

    # Create the document row — the first DB statement of this request. From
    # here to the request's commit, only bounded INSERTs run (see the
    # post-2.0.4 write-lock fix note above).
    # v2.0.13-rc1 (B2): harvested TEI provenance merges UNDER the caller's
    # metadata — explicitly supplied metadata always wins. Harvested values
    # are validated SOFT (strict=False): a non-ISO TEI date warns and is
    # stored as-is, never failing an ingest (rule 5 — never raise on bad
    # metadata).
    final_meta: dict = {**(tei_meta or {}), **(metadata or {})}
    if tei_meta and final_meta:
        try:
            from storage.metadata import ensure_default_schema, validate_meta

            project = (
                await session.get(Project, corpus.project_id)
                if getattr(corpus, "project_id", None)
                else None
            )
            if project is not None:
                schema = ensure_default_schema(project)
                final_meta, soft_warnings = validate_meta(schema, final_meta, strict=False)
                for w in soft_warnings[:10]:
                    log.warning("ingest_meta_validation_warning", filename=filename, warning=w)
        except Exception as e:  # schema problems never block ingestion
            log.debug("ingest_meta_schema_check_skipped", error=str(e))
    doc = Document(
        corpus_id=corpus.id,
        filename=filename,
        format=fmt,
        encoding=encoding,
        detected_language=detected,
        raw_size_bytes=len(raw),
        cleaned_text=cleaned_text,
        meta=final_meta,
    )
    session.add(doc)
    await session.flush()  # get doc.id
    # v2.0.13-rc1 (B2/D4): provenance for the harvested header.
    if tei_meta:
        session.add(
            MetadataAudit(
                entity_type="document",
                entity_id=doc.id,
                action="tei_harvest",
                changed={k: {"old": None, "new": v} for k, v in tei_meta.items()},
                origin="ingest",
            )
        )

    # Reuse the latest annotation version for this corpus if the pipeline recipe
    # matches; otherwise create a new one (§4.8 reproducibility — versioning
    # is per pipeline-change, not per document).
    existing = await session.scalar(
        select(AnnotationVersion).where(AnnotationVersion.corpus_id == corpus.id)
        .order_by(AnnotationVersion.created_at.desc()).limit(1)
    )

    needs_new_version = (
        existing is None
        or existing.model_name != model_label
        or existing.model_version != info.model_version
    )

    if needs_new_version:
        version_n = 1
        if existing and existing.version_label.startswith("v"):
            try:
                version_n = int(existing.version_label[1:]) + 1
            except ValueError:
                pass
        av = AnnotationVersion(
            corpus_id=corpus.id,
            version_label=f"v{version_n}",
            model_name=model_label,
            model_version=info.model_version,
            tokenizer=info.backend,
            tagger=info.backend,
            parser=info.backend,
            token_count=0,
            type_count=0,
            sentence_count=0,
        )
        session.add(av)
        await session.flush()
    else:
        av = existing

    # Bulk-insert tokens. SQLAlchemy 2.0 async uses session.add_all for bulk.
    # For very large corpora we'd switch to session.run_sync(session.bulk_insert_mappings),
    # but for Phase 1's MVP scale (single documents of <1 MB each) this is fine.
    # v1.2.11: blank-language tokenizers (ur/hi/fa fallback) can emit raw
    # newline/whitespace tokens that pos-filters cannot see (no tagger);
    # whitespace-only tokens are never stored.
    #
    # v2.0.13 (tagging performance): ORM add_all() materializes one ORM
    # object per token and runs the unit-of-work per row — measured 5,086
    # rows/s on this stack, i.e. ~40 s for a 200k-token document, AFTER the
    # (now cached) NLP pass had already finished. An ORM-enabled
    # executemany (session.execute(insert(Token), <dicts>)) inserts the
    # identical columns through one INSERT..VALUES batch — measured
    # 46,934 rows/s (9.2x) — with no per-token ORM object and no identity
    # map growth. Nothing downstream reads Token identities or PKs before
    # the request's commit, so the stored rows are unchanged.
    started = time.perf_counter()
    token_rows: list[dict[str, Any]] = []
    for sent_idx, sent in enumerate(parsed.sentences):
        for tok_idx, tok in enumerate(sent.tokens):
            if not tok.text or not tok.text.strip():
                continue
            token_rows.append(dict(
                version_id=av.id,
                document_id=doc.id,
                sentence_idx=sent_idx,
                token_idx=tok_idx,
                text=tok.text,
                lemma=tok.lemma,
                pos=tok.pos,
                pos_fine=tok.pos_fine,
                morph=tok.morph,
                dep_head=tok.dep_head,
                dep_rel=tok.dep_rel,
                is_punct=tok.is_punct,
                is_stop=tok.is_stop,
            ))
    if token_rows:
        await session.execute(insert(Token), token_rows)

    # v2.0.13-2 (corpus-inflation audit): type_count is the EXACT corpus-wide
    # distinct count under this version, read back from the stored rows —
    # ix_tokens_version_text (version_id, text) turns the COUNT(DISTINCT)
    # into an index scan. The old code ADDED each document's unique types,
    # so types shared across documents were counted once per document: an
    # upload-only two-document corpus reported 37 types where its true
    # vocabulary was 28 (probe: scripts/probe_corpus_inflation.py). Recompile,
    # clean and document delete already wrote exact counts; ingest now
    # matches them. token_count stays additive — tokens are disjoint across
    # documents, so the sum IS the corpus-wide count.
    exact_type_count = (
        await session.scalar(
            select(func.count(func.distinct(Token.text))).where(Token.version_id == av.id)
        )
        or 0
    )

    # Update corpus stats cache — v2.0.8: stored-row counts (see the
    # version-count note below; sentence_count stays pipeline-reported).
    corpus.stats = {
        **(corpus.stats or {}),
        "token_count": (corpus.stats or {}).get("token_count", 0) + len(token_rows),
        "type_count": exact_type_count,
        "sentence_count": (corpus.stats or {}).get("sentence_count", 0) + len(parsed.sentences),
        "document_count": ((corpus.stats or {}).get("document_count", 0) + 1),
    }
    # post-2.0.6: MERGE the pipeline keys into the current recipe instead of
    # replacing it wholesale. The tagset selector stores the user's tagset
    # choice under the same JSON ("tagset" key) — a wholesale replacement
    # silently erased it whenever another writer's commit landed between our
    # read and our write (possible again now that multi-file uploads commit
    # per file instead of holding one request-long write transaction).
    corpus.pipeline_recipe = {
        **(corpus.pipeline_recipe or {}),
        "backend": info.backend,
        "model_name": info.model_name,
        "model_version": info.model_version,
        "spacy_version": info.spacy_version,
        "language": info.language,
        # v1.2.12: honest record of degraded (blank) tagging — the corpus
        # list API surfaces this as tagging_degraded so the UI can ask for
        # a recompile once the model is available.
        "degraded": info.degraded,
    }
    # Update the annotation version's aggregate counts — v2.0.8: from the
    # STORED rows, not parsed.token_count. spaCy emits a whitespace token for
    # every newline (and blank fallback tokenizers emit raw whitespace
    # tokens); those rows are never stored (guard above), so counting them
    # made corpus.stats and the version row report more tokens than any
    # query could ever return. Recompile has counted stored rows since its
    # two-phase fix; ingest now matches (corpus-cleaning audit).
    av.token_count += len(token_rows)
    av.type_count = exact_type_count
    av.sentence_count += len(parsed.sentences)
    await session.flush()

    # v1.2.14-8 (r8, P0-1): the token set under `av` just grew — and when the
    # pipeline recipe matched, `av` is a REUSED annotation version, so every
    # version-keyed memo cache (vocab fold, collocation results) is stale
    # from this moment. Bump the global data epoch so the next scan misses.
    from stats.service import bump_data_epoch

    bump_data_epoch()

    elapsed = time.perf_counter() - started
    log.info(
        "ingest_complete",
        corpus_id=corpus.id,
        document_id=doc.id,
        version_id=av.id,
        tokens=len(token_rows),
        sentences=len(parsed.sentences),
        elapsed_ms=int(elapsed * 1000),
    )
    return doc
