"""Corpus management API routes (§8.1, §8.2)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from ingestion.parsing import SUPPORTED_FORMATS as _INGEST_SUPPORTED_FORMATS
from ingestion.service import ingest_document
from storage.metadata import (
    describe_coverage,
    ensure_default_schema,
    merge_meta,
    normalize_project_schema,
    schema_value_warnings,
    validate_meta,
)
from storage.models import Corpus, Document, Image, ImageSet, MetadataAudit, Project, Subcorpus
from storage.session import get_session

log = get_logger(__name__)
router = APIRouter()


class TagsetRequest(BaseModel):
    tagset: str = Field(..., min_length=2, max_length=32)


# --------------------------------------------------------------------------- #
# Projects
# --------------------------------------------------------------------------- #


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    language: str = "en"
    visibility: str = "private"


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    language: str
    visibility: str
    created_at: datetime
    corpus_count: int = 0


@router.post("/projects", response_model=ProjectOut)
async def create_project(
    body: ProjectCreate, session: AsyncSession = Depends(get_session)
) -> ProjectOut:
    p = Project(
        name=body.name,
        description=body.description,
        language=body.language,
        visibility=body.visibility,
    )
    # v2.0.13-rc1 (D2): every new project gets the default metadata profile
    # seeded immediately — the schema drives validation, coverage and the AI
    # snapshot from the first document on.
    ensure_default_schema(p)
    session.add(p)
    await session.flush()
    return ProjectOut(
        id=p.id,
        name=p.name,
        description=p.description,
        language=p.language,
        visibility=p.visibility,
        created_at=p.created_at,
        corpus_count=0,
    )


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(session: AsyncSession = Depends(get_session)) -> list[ProjectOut]:
    stmt = select(Project).order_by(Project.created_at.desc())
    projects = (await session.execute(stmt)).scalars().all()
    out = []
    for p in projects:
        n = (
            await session.scalar(select(func.count(Corpus.id)).where(Corpus.project_id == p.id))
            or 0
        )
        out.append(
            ProjectOut(
                id=p.id,
                name=p.name,
                description=p.description,
                language=p.language,
                visibility=p.visibility,
                created_at=p.created_at,
                corpus_count=n,
            )
        )
    return out


@router.get("/projects/{pid}", response_model=ProjectOut)
async def get_project(pid: str, session: AsyncSession = Depends(get_session)) -> ProjectOut:
    p = await session.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    n = await session.scalar(select(func.count(Corpus.id)).where(Corpus.project_id == pid)) or 0
    return ProjectOut(
        id=p.id,
        name=p.name,
        description=p.description,
        language=p.language,
        visibility=p.visibility,
        created_at=p.created_at,
        corpus_count=n,
    )


@router.delete("/projects/{pid}")
async def delete_project(pid: str, session: AsyncSession = Depends(get_session)) -> dict:
    p = await session.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    await session.delete(p)
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: drop memoised vocab/collocation state
    return {"deleted": pid}


# --------------------------------------------------------------------------- #
# Corpora
# --------------------------------------------------------------------------- #


class CorpusCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    language: str = "en"
    genre: str = "mixed"  # academic, news, spoken, fiction, blog, legal, medical, mixed, etc.
    # v1.2.0 (item 5) Learner Research facets — optional, ALC-style learner
    # corpora: the learners' first language and CEFR proficiency level.
    # Per-document overrides remain possible via Document.meta under the
    # same keys (no schema migration needed on the document side).
    l1: str = Field("", max_length=64)
    proficiency: str = Field("", max_length=16, description="CEFR A1–C2 or empty")


class CorpusOut(BaseModel):
    id: str
    project_id: str
    name: str
    language: str
    genre: str = "mixed"
    pipeline_recipe: dict
    stats: dict
    created_at: datetime
    document_count: int = 0
    # v1.1.0 (issue #8): lets the Lens corpus list badge corpora that already
    # carry image sets, and sort them first — additive, defaults to 0.
    image_set_count: int = 0
    # v1.2.0 learner facets
    l1: str = ""
    proficiency: str = ""
    # v1.2.12: True when the corpus was tagged by a degraded pipeline (the
    # real NLP model was unavailable, so tokens carry pos='X' and surface
    # lemmas). The UI badges such corpora and offers a recompile, which
    # re-tags everything once the model is present.
    tagging_degraded: bool = False


@router.post("/projects/{pid}/corpora", response_model=CorpusOut)
async def create_corpus(
    pid: str, body: CorpusCreate, session: AsyncSession = Depends(get_session)
) -> CorpusOut:
    p = await session.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    c = Corpus(
        project_id=pid, name=body.name, language=body.language or p.language, genre=body.genre,
        l1=(body.l1 or "").strip(),
        proficiency=(body.proficiency or "").strip().upper(),
    )
    session.add(c)
    await session.flush()
    return CorpusOut(
        id=c.id,
        project_id=c.project_id,
        name=c.name,
        language=c.language,
        genre=c.genre,
        pipeline_recipe=c.pipeline_recipe,
        stats=c.stats,
        created_at=c.created_at,
        document_count=0,
        image_set_count=0,
        l1=c.l1,
        proficiency=c.proficiency,
        tagging_degraded=bool((c.pipeline_recipe or {}).get("degraded", False)),
    )


@router.get("/projects/{pid}/corpora", response_model=list[CorpusOut])
async def list_corpora(pid: str, session: AsyncSession = Depends(get_session)) -> list[CorpusOut]:
    # v1.1.0 (issue #8 + pipeline review): one GROUP BY aggregate per count
    # instead of a per-corpus COUNT inside the loop — list_corpora was the
    # classic N+1 (1 + C queries per request) on projects with many corpora,
    # and the image-set count is what the Lens badge (issue #8) reads.
    corpora = (
        await session.execute(
            select(Corpus).where(Corpus.project_id == pid).order_by(Corpus.created_at.desc())
        )
    ).scalars().all()
    if not corpora:
        return []
    ids = [c.id for c in corpora]
    doc_counts = dict(
        (await session.execute(
            select(Document.corpus_id, func.count(Document.id))
            .where(Document.corpus_id.in_(ids))
            .group_by(Document.corpus_id)
        )).all()
    )
    set_counts = dict(
        (await session.execute(
            select(ImageSet.corpus_id, func.count(ImageSet.id))
            .where(ImageSet.corpus_id.in_(ids))
            .group_by(ImageSet.corpus_id)
        )).all()
    )
    return [
        CorpusOut(
            id=c.id,
            project_id=c.project_id,
            name=c.name,
            language=c.language,
            genre=c.genre,
            pipeline_recipe=c.pipeline_recipe,
            stats=c.stats,
            created_at=c.created_at,
            document_count=doc_counts.get(c.id, 0),
            image_set_count=set_counts.get(c.id, 0),
            l1=getattr(c, "l1", "") or "",
            proficiency=getattr(c, "proficiency", "") or "",
            tagging_degraded=bool((c.pipeline_recipe or {}).get("degraded", False)),
        )
        for c in corpora
    ]


@router.get("/corpora/{cid}", response_model=CorpusOut)
async def get_corpus(cid: str, session: AsyncSession = Depends(get_session)) -> CorpusOut:
    c = await session.get(Corpus, cid)
    if not c:
        raise HTTPException(404, "Corpus not found")
    n = await session.scalar(select(func.count(Document.id)).where(Document.corpus_id == cid)) or 0
    # v1.1.0 (issue #8): image-set count for the detail view as well.
    n_sets = (
        await session.scalar(select(func.count(ImageSet.id)).where(ImageSet.corpus_id == cid)) or 0
    )
    return CorpusOut(
        id=c.id,
        project_id=c.project_id,
        name=c.name,
        language=c.language,
        genre=c.genre,
        pipeline_recipe=c.pipeline_recipe,
        stats=c.stats,
        created_at=c.created_at,
        document_count=n,
        image_set_count=n_sets,
        l1=getattr(c, "l1", "") or "",
        proficiency=getattr(c, "proficiency", "") or "",
        tagging_degraded=bool((c.pipeline_recipe or {}).get("degraded", False)),
    )


@router.delete("/corpora/{cid}")
async def delete_corpus(cid: str, session: AsyncSession = Depends(get_session)) -> dict:
    c = await session.get(Corpus, cid)
    if not c:
        raise HTTPException(404, "Corpus not found")
    await session.delete(c)
    # v1.2.10: drop cached parse streams for the corpus's versions (see
    # delete_document) — unreachable keys would otherwise linger in memory.
    from app.version_cache import invalidate_all

    invalidate_all()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: drop memoised vocab/collocation state
    return {"deleted": cid}


# --------------------------------------------------------------------------- #
# Document upload + ingestion (§8.1)
# --------------------------------------------------------------------------- #


class DocumentOut(BaseModel):
    id: str
    corpus_id: str
    filename: str
    format: str
    encoding: str
    detected_language: str | None
    raw_size_bytes: int
    meta: dict
    created_at: datetime


# v2.0.13-rc1: metadata SIDECARS must never become corpus text. A researcher
# dropping "metadata.csv" (or metadata.tsv/xlsx/txt/json) together with the
# study texts used to ingest the SPREADSHEET as a document — its rows became
# tokens and every cached analysis counted them. Files with sidecar names are
# rejected up front with a pointer to the import-metadata endpoint. Rename
# the file if it genuinely IS corpus text.
_SIDECAR_NAME_RE = re.compile(r"(?:^|_)metadata\.(?:csv|tsv|txt|xlsx|xls|json)$", re.IGNORECASE)


@router.post("/corpora/{cid}/documents", response_model=list[DocumentOut])
async def upload_documents(
    cid: str,
    files: list[UploadFile] = File(...),
    language: str | None = Form(None),
    meta: str | None = Form(None),
    session: AsyncSession = Depends(get_session),
) -> list[DocumentOut]:
    """Upload one or more files into the corpus. Each is parsed, cleaned,
    tokenized, tagged, and persisted as a new annotation version (§4.8).

    post-2.0.6 write-lock fix: the request used to commit ONCE at the end,
    so with N files the write transaction opened by file 1's Document INSERT
    stayed open across the parses of files 2..N — the exact lock-across-parse
    shape the ingest fix removed for single files, made worse by folder
    upload (desktop + README curl both send multi-file POSTs). Each file is
    now committed BEFORE the next file's parse starts, so the writer lock is
    never held across a parse. Honest trade-off: a file that fails mid-batch
    no longer rolls back its predecessors — the files committed so far stay
    (folder-friendly), the request still answers 400 naming the failed file.

    v2.0.13-rc1 (B3): optional ``meta`` form field — a JSON object applied to
    ALL files in the batch (e.g. ``{"genre":"news"}``). Validated against
    the project profile up front: hard violations answer 422 and NOTHING is
    ingested. Per-file sidecar metadata remains the import-metadata path.
    """
    c = await session.get(Corpus, cid)
    if not c:
        raise HTTPException(404, "Corpus not found")

    # v2.0.13-rc1: sidecar-named files are rejected BEFORE anything is ingested —
    # a metadata.csv uploaded alongside the texts must not become a document.
    sidecar_hits = [
        f.filename or ""
        for f in files
        if _SIDECAR_NAME_RE.search(os.path.basename(f.filename or ""))
    ]
    if sidecar_hits:
        raise HTTPException(
            400,
            detail={
                "message": (
                    "These files look like metadata sidecars, not corpus text — "
                    "uploading them as documents would ingest the spreadsheet "
                    "as tokens. Import them through POST "
                    "/corpora/{cid}/documents/import-metadata instead (the "
                    "Metadata panel's Import wizard). If a file really IS "
                    "corpus text, rename it."
                ),
                "rejected_files": sidecar_hits,
            },
        )
    # v2.0.13-rc1 (B3): validate the batch metadata BEFORE any file is read
    # — a bad enum value must not leave half a batch behind.
    batch_meta: dict | None = None
    if meta:
        try:
            parsed_meta = json.loads(meta)
        except json.JSONDecodeError as e:
            raise HTTPException(400, f"meta must be a JSON object: {e}") from e
        if not isinstance(parsed_meta, dict):
            raise HTTPException(400, "meta must be a JSON object")
        schema = await _project_schema_for_corpus(session, c)
        _, errors = merge_meta({}, parsed_meta, schema)
        if errors:
            raise HTTPException(422, detail={"errors": errors})
        # Normalized copy (canonical enum casing, trimmed strings).
        from storage.metadata import validate_meta

        batch_meta, _ = validate_meta(schema, parsed_meta, strict=True)

    out: list[DocumentOut] = []
    for f in files:
        # Fix #6: Enforce a maximum upload size (50 MB per file)
        MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB
        raw = await f.read()
        if not raw:
            log.warning("upload_empty", filename=f.filename)
            continue
        if len(raw) > MAX_UPLOAD_SIZE:
            raise HTTPException(
                413,
                f"File '{f.filename}' is {len(raw) // 1024 // 1024} MB. "
                f"Maximum upload size is {MAX_UPLOAD_SIZE // 1024 // 1024} MB.",
            )
        # Fix #7: Sanitize filename to prevent path traversal and log injection
        # (v2.0.13-rc1: os is imported at module level — the function-local import
        # shadowed the module global and broke the sidecar-name check above).
        safe_filename = os.path.basename(f.filename or "untitled.txt")
        try:
            # post-2.0.6: per-file commits mean concurrent writers (PATCH
            # tagset, recompile, another upload) can commit between our
            # files. Re-read the corpus row so this file's stats/recipe
            # changes build on the latest committed state — the pre-fix code
            # never needed this because its single request-long transaction
            # blocked every concurrent writer instead.
            await session.refresh(c)
            doc = await ingest_document(
                session, c, safe_filename, raw, language=language, metadata=batch_meta
            )
            # Snapshot the response row BEFORE the commit (expire_on_commit is
            # disabled, but reading live ORM state pre-commit is the order the
            # write-lock tests pin, and it keeps the response independent of
            # session lifecycle).
            out.append(
                DocumentOut(
                    id=doc.id,
                    corpus_id=doc.corpus_id,
                    filename=doc.filename,
                    format=doc.format,
                    encoding=doc.encoding,
                    detected_language=doc.detected_language,
                    raw_size_bytes=doc.raw_size_bytes,
                    meta=doc.meta,
                    created_at=doc.created_at,
                )
            )
        except Exception as e:
            log.error("ingest_failed", filename=safe_filename, error=str(e))
            raise HTTPException(400, f"Failed to ingest '{safe_filename}': {e}") from e
        # post-2.0.6 write-lock fix: close THIS file's write transaction now.
        # The next loop iteration starts with no transaction open, so its
        # parse runs (potentially minutes for a large RTF/PDF) without
        # holding SQLite's writer lock — a concurrent PATCH tagset, document
        # delete, or another upload proceeds inside the busy timeout instead
        # of dying with 'database is locked' -> bare HTTP 500.
        await session.commit()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: the reused version's token set grew
    return out


@router.get("/corpora/{cid}/documents", response_model=list[DocumentOut])
async def list_documents(
    cid: str, session: AsyncSession = Depends(get_session)
) -> list[DocumentOut]:
    stmt = select(Document).where(Document.corpus_id == cid).order_by(Document.created_at.desc())
    docs = (await session.execute(stmt)).scalars().all()
    return [
        DocumentOut(
            id=d.id,
            corpus_id=d.corpus_id,
            filename=d.filename,
            format=d.format,
            encoding=d.encoding,
            detected_language=d.detected_language,
            raw_size_bytes=d.raw_size_bytes,
            meta=d.meta,
            created_at=d.created_at,
        )
        for d in docs
    ]


@router.delete("/corpora/{cid}/documents/{did}")
async def delete_document(cid: str, did: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Delete a document from a corpus and recompute corpus stats.

    v0.1.17: This endpoint was missing — users couldn't remove individual
    files from a corpus. Now they can.
    """
    doc = await session.get(Document, did)
    if not doc or doc.corpus_id != cid:
        raise HTTPException(404, "Document not found in this corpus")

    # Get the corpus for stats recompute
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")

    # Delete the document AND its tokens. r8 P0-1 root cause #2 (field
    # report: analyses kept counting a deleted document): tokens belong to
    # the annotation version (Token.document_id is a plain FK) — there is
    # NO ORM cascade from Document to Token, and SQLite only enforces the
    # declared ondelete="CASCADE" when PRAGMA foreign_keys=ON, which the
    # engine never sets. The old comment claimed the DB cascade covered
    # this; in reality the deleted document's token rows survived forever
    # and every frequency/collocation scan kept counting them.
    from sqlalchemy import delete as _sa_delete

    from storage.models import Token as _Token

    filename = doc.filename
    await session.execute(_sa_delete(_Token).where(_Token.document_id == did))
    await session.delete(doc)
    await session.flush()

    # v1.2.10: document deletion cascades tokens under EXISTING annotation
    # versions, so any cached parse stream for this corpus is now stale.
    # The cache is keyed by version id and versions are append-only — this
    # is the only mutation path, hence the blunt full clear.
    from app.version_cache import invalidate_all

    invalidate_all()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: same version_id, fewer tokens — must invalidate

    # Recompute corpus stats
    from storage.models import AnnotationVersion, Token

    latest_version = await session.scalar(
        select(AnnotationVersion)
        .where(AnnotationVersion.corpus_id == cid)
        .order_by(AnnotationVersion.created_at.desc())
        .limit(1)
    )
    token_count = 0
    type_count = 0
    if latest_version:
        token_count = (
            await session.scalar(
                select(func.count(Token.id)).where(Token.version_id == latest_version.id)
            )
            or 0
        )
        type_count = (
            await session.scalar(
                select(func.count(Token.text.distinct())).where(
                    Token.version_id == latest_version.id
                )
            )
            or 0
        )

    doc_count = (
        await session.scalar(select(func.count(Document.id)).where(Document.corpus_id == cid)) or 0
    )

    # v2.0.13-2 (corpus-inflation audit): sentence_count is recomputed like
    # token/type — as the distinct (document, sentence) pairs still STORED
    # under the latest version. The old value was the ingest accumulation,
    # which kept counting the deleted document's sentences forever
    # (stale-high; probe: scripts/probe_corpus_inflation.py). The stored-pair
    # count is exact for every version lineage: ingest/recompile sentences
    # all carry at least one stored token (only whitespace-only tokens are
    # filtered, never a whole sentence's non-blank tokens).
    sentence_count = 0
    if latest_version:
        sent_pairs = (
            select(Token.document_id, Token.sentence_idx)
            .where(Token.version_id == latest_version.id)
            .distinct()
        )
        sentence_count = len((await session.execute(sent_pairs)).all())

    # Fix: SQLAlchemy JSON columns don't detect in-place mutations. Must
    # reassign the dict to trigger the UPDATE.
    new_stats = dict(corpus.stats or {})
    new_stats.update(
        {
            "document_count": doc_count,
            "token_count": token_count,
            "type_count": type_count,
            "sentence_count": sentence_count,
        }
    )
    corpus.stats = new_stats  # reassign triggers SQLAlchemy change detection

    await session.commit()
    log.info("document_deleted", cid=cid, did=did, filename=filename, remaining_docs=doc_count)
    return {"deleted": did, "filename": filename, "remaining_documents": doc_count}


@router.patch("/corpora/{cid}/tagset")
async def set_corpus_tagset(
    cid: str, body: TagsetRequest, session: AsyncSession = Depends(get_session)
) -> dict:
    """v1.2.0 (Issue 4): persist the user's tagset choice per corpus.

    Stored inside ``corpus.pipeline_recipe`` (JSON) under ``tagset`` so no
    schema migration is needed. The POS panel reads this as the default
    tagset for the corpus.
    """
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")

    from nlp.tagsets import is_valid_tagset, valid_tagsets_for_language

    language = corpus.language or "en"
    # post-2.0.4: the UI's tagset selector (AnalysisView POSPanel, TagsetSelector)
    # offers USAS alongside the grammatical tagsets, but every choice was
    # validated with the default kind="grammatical" — so picking USAS in the
    # UI always failed with 422 and the choice could never be persisted.
    # USAS is a semantic tagset: validate it against the semantic list
    # (en + ar lexicons) instead.
    kind: Literal["grammatical", "semantic"] = (
        "semantic" if body.tagset == "usas" else "grammatical"
    )
    if not is_valid_tagset(body.tagset, language, kind=kind):
        valid = ", ".join(valid_tagsets_for_language(language))
        if language in ("en", "ar"):
            valid += ", usas"
        raise HTTPException(
            422,
            f"Tagset '{body.tagset}' is not valid for a '{language}' corpus. "
            f"Valid tagsets: {valid}.",
        )

    new_recipe = dict(corpus.pipeline_recipe or {})
    new_recipe["tagset"] = body.tagset
    corpus.pipeline_recipe = new_recipe  # reassign triggers SQLAlchemy change detection
    await session.commit()
    log.info("corpus_tagset_set", cid=cid, tagset=body.tagset)
    return {"ok": True, "corpus_id": cid, "tagset": body.tagset}


@router.post("/corpora/{cid}/recompile")
async def recompile_corpus(cid: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Re-run the full NLP pipeline on all documents in a corpus.

    v0.1.17: This re-cleans and re-tags every document, creating a new
    annotation version. Useful after changing cleaning options or after
    adding/removing documents.
    """
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")

    # Get all documents
    stmt = select(Document).where(Document.corpus_id == cid).order_by(Document.created_at)
    docs = (await session.execute(stmt)).scalars().all()
    if not docs:
        raise HTTPException(400, "No documents to recompile")

    # Re-ingest every document into ONE new annotation version.
    # Issue 1 fix — three stacked bugs hid behind the old per-document
    # try/except (which returned HTTP 200 with "recompiled": 0):
    #   1. `parsed.tokens` — ParsedDocument has no such attribute (tokens
    #      live on each sentence; indexes come from enumeration).
    #   2. Invalid AnnotationVersion kwargs (`backend=`, `spacy_version=`)
    #      — the model has neither column; the backend folds into model_name.
    #   3. A new version was created PER DOCUMENT, so the latest version only
    #      ever contained the last document's tokens. A recompile is a single
    #      pipeline re-run over the whole corpus → one version row, tokens
    #      from every successfully re-parsed document.
    from nlp.general.pipeline import get_pipeline
    from storage.models import AnnotationVersion, Token

    pipeline = get_pipeline(backend="spacy", language=corpus.language or "en")
    info = pipeline.info()
    # v1.2.12: same honest degraded recording as ingestion/service.py — a
    # recompile under a missing model must be detectable too.
    if info.degraded:
        log.warning(
            "recompile_degraded_pipeline",
            cid=cid,
            model=info.model_name,
            hint="Recompiled tokens will carry pos='X'; re-run once the model "
                 "is available.",
        )
    model_label = f"{info.backend}:{info.model_name}" + (":degraded-blank" if info.degraded else "")

    # post-2.0.6 write-lock fix (review gap 3), phase 1 — parse EVERYTHING
    # before any write. The old code flushed the AnnotationVersion INSERT
    # first, opening the request's write transaction and then holding
    # SQLite's writer lock across every document's parse — the same failure
    # shape the ingest fix removed for uploads: a concurrent PATCH
    # /corpora/{cid}/tagset blocked on the lock, exhausted the 30 s busy
    # timeout, and died with 'database is locked' → a bare HTTP 500. The old
    # code also called parse_document() synchronously on the event loop,
    # freezing every other request while it parsed. The recompile is now
    # two-phase:
    #   Phase 1 (below) — release the read snapshot (expire_on_commit=False
    #   keeps `corpus`/`docs` usable), then parse each document on the thread
    #   pool exactly like ingestion does, collecting compact token tuples.
    #   NO database work happens while parsing.
    #   Phase 2 — ONE bounded write transaction: AnnotationVersion INSERT,
    #   token bulk insert, stats/recipe update, commit.
    # The single-version semantics are unchanged: one version row, tokens
    # from every successfully re-parsed document, all-or-nothing per request.
    await session.commit()

    recompiled = 0
    failed: list[dict] = []
    total_tokens = 0
    # v2.0.13-2 (corpus-inflation audit): count sentences during phase 1 so
    # the new version row and corpus.stats carry the same pipeline-reported
    # sentence count ingest writes — recompiled versions previously left the
    # column at its 0 default (probe: scripts/probe_corpus_inflation.py).
    total_sentences = 0
    all_texts: set[str] = set()
    # Compact per-token row: (document_id, sentence_idx, token_idx, text,
    # lemma, pos, pos_fine, morph, dep_head, dep_rel, is_punct, is_stop) —
    # 12 fields, exactly the Token() kwargs built from it in phase 2.
    _TokenRow = tuple[str, int, int, str, str, str, str, str, int, str, bool, bool]
    parsed_rows: list[list[_TokenRow]] = []
    for doc in docs:
        try:
            # Re-parse from the stored cleaned text
            parsed = await asyncio.to_thread(pipeline.parse_document, doc.cleaned_text)
            total_sentences += len(parsed.sentences)
            rows: list[_TokenRow] = []
            for sent_idx, sent in enumerate(parsed.sentences):
                for tok_idx, tok in enumerate(sent.tokens):
                    # v1.2.11 parity with ingestion: whitespace-only tokens
                    # are never stored (blank-language tokenizers can emit
                    # raw newline tokens no pos-filter can see). Recompile
                    # used to store them, so a recompiled corpus carried
                    # garbage rows its ingest-built twin never had.
                    if not tok.text or not tok.text.strip():
                        continue
                    rows.append(
                        (
                            doc.id, sent_idx, tok_idx, tok.text, tok.lemma,
                            tok.pos, tok.pos_fine, tok.morph, tok.dep_head,
                            tok.dep_rel, tok.is_punct, tok.is_stop,
                        )
                    )
                    all_texts.add(tok.text)
                    total_tokens += 1
            parsed_rows.append(rows)
            recompiled += 1
        except Exception as e:
            log.error("recompile_doc_failed", doc=doc.filename, error=str(e))
            # Issue 1 fix: report per-document failures in the response body
            # instead of silently claiming success.
            failed.append({"document_id": doc.id, "filename": doc.filename, "error": str(e)})

    # Phase 2 — ONE bounded write transaction. No parsing inside.
    existing = await session.scalar(
        select(AnnotationVersion)
        .where(AnnotationVersion.corpus_id == cid)
        .order_by(AnnotationVersion.created_at.desc())
        .limit(1)
    )
    version_n = 1
    if existing and existing.version_label.startswith("v"):
        try:
            version_n = int(existing.version_label[1:]) + 1
        except ValueError:
            pass

    av = AnnotationVersion(
        corpus_id=cid,
        version_label=f"v{version_n}",
        # Mirror ingestion/service.py's column mapping exactly.
        model_name=model_label,
        model_version=info.model_version,
        tokenizer=info.backend,
        tagger=info.backend,
        parser=info.backend,
        token_count=0,
        type_count=0,
        sentence_count=total_sentences,
    )
    session.add(av)
    await session.flush()

    # post-2.0.6: a document deleted while phase 1 parsed must not receive
    # orphan token rows — our document snapshot predates the delete, and the
    # delete endpoint removes a document's tokens alongside it.
    # v2.0.13 (tagging performance): ORM executemany instead of add_all() —
    # identical columns, ~9x faster on large corpora (see the matching note
    # in ingestion/service.py); live_ids filtering stays per-row.
    live_ids = set(
        (await session.execute(select(Document.id).where(Document.corpus_id == cid))).scalars()
    )
    for rows in parsed_rows:
        row_dicts = [
            dict(
                version_id=av.id,
                document_id=doc_id,
                sentence_idx=sent_idx,
                token_idx=tok_idx,
                text=text,
                lemma=lemma,
                pos=pos,
                # v1.2.0: persist the FULL annotation — recompile
                # previously dropped pos_fine/morph/dep_*, which
                # silently broke the PTB/CLAWS-7/Calima tagsets
                # for any corpus the user re-tagged. is_stop joins
                # them now: ingest always stored it, but recompiled
                # corpora silently marked every token non-stop.
                pos_fine=pos_fine,
                morph=morph,
                dep_head=dep_head,
                dep_rel=dep_rel,
                is_punct=is_punct,
                is_stop=is_stop,
            )
            for (doc_id, sent_idx, tok_idx, text, lemma, pos, pos_fine,
                 morph, dep_head, dep_rel, is_punct, is_stop) in rows
            if doc_id in live_ids
        ]
        if row_dicts:
            await session.execute(insert(Token), row_dicts)

    av.token_count = total_tokens
    av.type_count = len(all_texts)
    await session.flush()

    # v2.0.8 (corpus-cleaning audit): when the recompile fully succeeded,
    # every OLDER version's token rows are pure duplicates of `av` —
    # recompile never deleted them, so each recompile doubled the corpus's
    # token-row disk usage and multiplied the counts of any consumer that
    # reads tokens without filtering by version_id (field report: a
    # 2M-token corpus's token table grew past 5M rows). Superseded versions
    # are only pruned on FULL success: if any document failed, its old
    # version rows are the only tokens those documents have, and deleting
    # them would be data loss. Analyses resolve the latest version at query
    # time and nothing persists a version reference outside tokens (FK
    # CASCADE), so pruning is invisible to every consumer.
    pruned_versions = 0
    if not failed:
        superseded = (
            await session.execute(
                select(AnnotationVersion).where(
                    AnnotationVersion.corpus_id == cid,
                    AnnotationVersion.id != av.id,
                )
            )
        ).scalars().all()
        for old_av in superseded:
            await session.execute(delete(Token).where(Token.version_id == old_av.id))
            await session.delete(old_av)
            pruned_versions += 1
    # post-2.0.6: the parse phase no longer blocks concurrent writers, so a
    # PATCH tagset (or another upload) may have committed while we parsed.
    # Re-read the corpus row before writing stats/recipe so this recompile
    # builds on the latest committed state instead of clobbering it from the
    # request-start snapshot (pre-fix this could not happen: the recompile's
    # own write transaction blocked every writer until it committed).
    await session.refresh(corpus)
    latest = av
    if latest:
        new_stats = dict(corpus.stats or {})
        new_stats.update(
            {
                "token_count": latest.token_count,
                "type_count": latest.type_count,
                # v2.0.13-2: recomputed like token/type — the ingest-accumulated
                # value went stale after document deletions (delete_document
                # recomputes token/type counts but not sentence_count).
                "sentence_count": latest.sentence_count,
                "document_count": len(docs),
            }
        )
        corpus.stats = new_stats  # reassign triggers SQLAlchemy change detection

    # Update pipeline recipe — same pattern
    new_recipe = dict(corpus.pipeline_recipe or {})
    new_recipe.update(
        {
            "backend": info.backend,
            "model_name": info.model_name,
            "model_version": info.model_version,
            "spacy_version": info.spacy_version,
            "degraded": info.degraded,
        }
    )
    corpus.pipeline_recipe = new_recipe  # reassign triggers SQLAlchemy change detection

    await session.commit()
    log.info(
        "corpus_recompiled",
        cid=cid,
        docs=recompiled,
        total=len(docs),
        pruned_versions=pruned_versions,
    )
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: new version row — keep every memo honest
    return {
        "recompiled": recompiled,
        "total_documents": len(docs),
        "failed": failed,
        "success": recompiled == len(docs),
        "token_count": latest.token_count if latest else 0,
        "type_count": latest.type_count if latest else 0,
        # v2.0.8: superseded annotation versions pruned after this fully
        # successful recompile (0 when any document failed — old versions
        # stay as the only token source for failed documents).
        "pruned_versions": pruned_versions,
        # v1.2.12: lets the UI tell a degraded recompile (model still absent)
        # apart from a real one.
        "degraded": info.degraded,
    }


# --------------------------------------------------------------------------- #
# v0.1.19: Document metadata + Subcorpus management
# --------------------------------------------------------------------------- #


class DocumentMetadataUpdate(BaseModel):
    """Update a document's metadata (genre, register, year, etc.)."""

    meta: dict = Field(default_factory=dict)
    # v2.0.13-rc1 (A2/D4): provenance origin of this write. "ui" from the
    # web/desktop app, "api" from scripts. Recorded in MetadataAudit.
    origin: Literal["ui", "api"] = "api"


async def _project_schema_for_corpus(session: AsyncSession, corpus: Corpus) -> dict:
    """v2.0.13-rc1: the corpus's project metadata profile, seeded on first
    read (D2). Lazily creates the default profile for legacy projects."""
    project = None
    if corpus.project_id:
        project = await session.get(Project, corpus.project_id)
    if project is None:
        project = Project(name="(orphan)")
    return ensure_default_schema(project)


async def _write_metadata(
    session: AsyncSession,
    *,
    doc: Document,
    patch: dict,
    schema: dict,
    origin: str,
    action: str,
) -> tuple[dict, list[str], list[str]]:
    """Shared metadata write path (A2): validate → merge → reassign JSON →
    audit row. Returns (merged_meta, hard_errors, warnings); the caller
    422s on errors and must bump_data_epoch() AFTER its commit (rule 3).
    Warnings are controlled-vocabulary misses — reported, never rejected."""
    old = dict(doc.meta or {})
    merged, errors = merge_meta(old, patch, schema)
    if errors:
        return old, errors, []
    doc.meta = merged  # reassign (never in-place) — SQLAlchemy change detection
    session.add(
        MetadataAudit(
            entity_type="document",
            entity_id=doc.id,
            action=action,
            changed={
                k: {"old": old.get(k), "new": merged.get(k)}
                for k in set(old) | set(merged)
                if old.get(k) != merged.get(k)
            },
            origin=origin,
        )
    )
    return merged, [], schema_value_warnings(schema, merged)


@router.patch("/corpora/{cid}/documents/{did}/meta")
async def update_document_metadata(
    cid: str, did: str, body: DocumentMetadataUpdate, session: AsyncSession = Depends(get_session)
) -> dict:
    """Update a document's metadata (genre, register, year, author, etc.).

    v0.1.19: This metadata is used for subcorpus filtering — e.g., creating
    a subcorpus that only includes documents where genre="news".

    v2.0.13-rc1 (A2): values are validated/normalized against the project's
    metadata profile; hard violations answer 422 with the error list and
    write NOTHING. Every applied write records a MetadataAudit row (D4) and
    bumps the data epoch AFTER commit (rule 3) so no memoized analysis can
    serve pre-edit results.
    """
    doc = await session.get(Document, did)
    if not doc or doc.corpus_id != cid:
        raise HTTPException(404, "Document not found in this corpus")
    corpus = await session.get(Corpus, cid)
    schema = await _project_schema_for_corpus(session, corpus)
    merged, errors, warnings = await _write_metadata(
        session, doc=doc, patch=body.meta, schema=schema,
        origin=body.origin, action="update",
    )
    if errors:
        raise HTTPException(422, detail={"errors": errors})
    await session.commit()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: subcorpus filters resolve over metadata
    return {"ok": True, "document_id": did, "meta": merged, "warnings": warnings}


@router.patch("/corpora/{cid}/documents/meta")
async def update_all_document_metadata(
    cid: str, body: DocumentMetadataUpdate, session: AsyncSession = Depends(get_session)
) -> dict:
    """v1.0.7: bulk metadata update — apply genre/register/year to EVERY
    document in the corpus in one call.

    Corpus-construction workflow (Biber-style): the linguist tags all files
    with the same genre/register labels first, then recompiles so the new
    classification is reflected consistently across the analysis pipeline
    and subcorpus filters. Returns the number of documents updated.

    v2.0.13-rc1 (A2): validated against the project profile (422 + error
    list on hard violations, nothing written), per-document MetadataAudit
    rows for documents whose values actually changed, ONE epoch bump after
    commit.
    """
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")
    docs = (
        (await session.execute(select(Document).where(Document.corpus_id == cid)))
        .scalars()
        .all()
    )
    if not docs:
        raise HTTPException(404, "Corpus has no documents to tag")
    schema = await _project_schema_for_corpus(session, corpus)
    changed = 0
    warnings: list[str] = []
    for doc in docs:
        old_meta = dict(doc.meta or {})
        merged, errors, doc_warnings = await _write_metadata(
            session, doc=doc, patch=body.meta, schema=schema,
            origin=body.origin, action="bulk_update",
        )
        if errors:
            raise HTTPException(422, detail={"errors": errors})
        warnings = doc_warnings or warnings
        if merged != old_meta:
            changed += 1
    await session.commit()
    log.info("bulk_meta_updated", cid=cid, documents=len(docs), keys=sorted(body.meta.keys()))
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: subcorpus filters resolve over metadata
    return {"ok": True, "updated": changed, "meta": body.meta, "warnings": warnings}


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (B1): sidecar metadata import — Sketch-Engine-style, per-row
# validation report, dry-run by default, one row never aborts the batch.
# --------------------------------------------------------------------------- #

_IMPORT_MATCH_STAGES = ("filename", "basename", "stem")

# v2.0.14-rc2: extensions the ingester accepts (ingestion.parsing.
# SUPPORTED_FORMATS is the single source of truth). Stem matching strips
# ONLY these, so dots inside a name survive: "2024.report" must not be
# truncated to "2024" just because ".report" looks like an extension.
_IMPORT_KNOWN_EXTS = {f".{ext}" for ext in _INGEST_SUPPORTED_FORMATS}

# v2.0.14-rc2: alternative spellings of the match-key column. When one of
# them is the key column, the OTHERS are alternative forms of the same key,
# not metadata — they must not be imported as custom fields.
_IMPORT_KEY_ALTERNATIVES = ("filename", "file", "basename", "stem")


def _strip_known_ext(name: str) -> str:
    """Strip ONE trailing ingester-known extension (case-insensitive).

    Unlike ``Path.stem`` — which strips ANY trailing suffix — only known
    formats are removed, so dots inside the name survive: "a.txt" → "a",
    "A.TXT" → "A", "v1.2.notes.txt" → "v1.2.notes", "2024.report" →
    "2024.report" (unchanged), "noext" → "noext".
    """
    dot = name.rfind(".")
    if dot > 0 and name[dot:].lower() in _IMPORT_KNOWN_EXTS:
        return name[:dot]
    return name


def _import_key_forms(key: str) -> tuple[str, str, str]:
    """Normalise a sidecar match key into the three ladder forms.

    Trim, convert ``\\`` to ``/`` (Windows-exported spreadsheets), then
    derive the basename and the stem (of the basename). Documents are
    stored by basename only, so a key such as "Thorax/Thorax_2024_38.txt"
    must be comparable with a document stored as "Thorax_2024_38.txt".
    """
    norm = key.strip().replace("\\", "/")
    base = os.path.basename(norm)
    return norm, base, _strip_known_ext(base)


def _build_import_lookups(docs: list[Any]) -> dict[str, dict[str, list[Any]]]:
    """v2.0.14-rc2: the three ladder stages as dict lookups (key → list of
    documents), built ONCE per request.

    Matching was O(rows × documents × stages): every row rescanned the whole
    corpus up to three times, ~9 s for 16k matching rows and ~12 minutes for
    16k NON-matching rows — the UI looked frozen. With the dicts each row is
    O(1) per stage. A LIST value preserves the ambiguity reporting: one key
    resolving to several documents is still reported as ambiguous, and two
    rows resolving to one document still collide on claimed_docs.
    """
    lookups: dict[str, dict[str, list[Any]]] = {"filename": {}, "basename": {}, "stem": {}}
    for d in docs:
        norm, base, stem = _import_key_forms(d.filename)
        lookups["filename"].setdefault(norm, []).append(d)
        lookups["basename"].setdefault(base, []).append(d)
        lookups["stem"].setdefault(stem, []).append(d)
    return lookups


def _decode_import_bytes(raw: bytes, explicit: str | None) -> str:
    """Encoding ladder (B1): explicit wins; else BOM-detected utf-16; else
    utf-8-sig; else cp1256 (Excel-Arabic reality)."""
    if explicit:
        return explicit
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "utf-16"
    try:
        raw.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "cp1256"


def _parse_sidecar_rows(raw: bytes, filename: str, explicit_encoding: str | None) -> list[dict]:
    """Read a .csv | .tsv | .xlsx | .json sidecar into row dicts.

    The match column is a column literally named ``filename`` (any case) or
    the FIRST column; every other column is a metadata field. XLSX: first
    sheet only, leading empty rows/columns skipped. JSON: ``[{"filename":
    …, …}, …]`` or ``{"a.txt": {…}}``. Raises ValueError with a readable
    message for structurally unreadable files (never a traceback).
    """
    suffix = Path(filename).suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except Exception as e:
            raise ValueError(f"JSON sidecar is not valid UTF-8 JSON: {e}") from e
        items: list[dict] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    items.append(item)
        elif isinstance(data, dict):
            for key, fields in data.items():
                if isinstance(fields, dict):
                    items.append({"filename": key, **fields})
        if not items:
            raise ValueError(
                "JSON sidecar must be a list of objects or a {filename: fields} object"
            )
        # Normalize to the same {key, fields} shape the delimited readers emit.
        # v2.0.14-rc2: the key may come from any of the alternative key-column
        # names; when it does, the OTHERS are alternative forms of the same
        # key and must not be imported as custom metadata fields.
        out: list[dict] = []
        for item in items:
            key_src = next((a for a in _IMPORT_KEY_ALTERNATIVES if item.get(a)), None)
            key = str(item.get(key_src) or "").strip() if key_src else ""
            if key_src:
                fields = {
                    k: v for k, v in item.items()
                    if k.lower() not in _IMPORT_KEY_ALTERNATIVES and v is not None
                }
            else:
                fields = {k: v for k, v in item.items() if v is not None}
            out.append({"key": key, "fields": fields})
        return out

    try:
        import pandas as pd
    except ImportError as e:  # pragma: no cover — pandas is frozen-in
        raise ValueError(f"pandas unavailable: {e}") from e

    if suffix == ".xlsx":
        buf = io.BytesIO(raw)
        df = pd.read_excel(buf, engine="openpyxl", sheet_name=0, header=0)
        # Leading empty rows/columns skipped; sheet names ignored (first sheet).
        df = df.dropna(axis=0, how="all").dropna(axis=1, how="all")
        df = df.fillna("")
    else:
        enc = _decode_import_bytes(raw, explicit_encoding)
        sep = "\t" if suffix == ".tsv" else None  # None = pandas sniffs , ; \t
        if enc == "utf-16":
            # Excel "Unicode Text" exports are tab-separated UTF-16.
            sep = "\t"
        try:
            df = pd.read_csv(
                io.BytesIO(raw), sep=sep, encoding=enc, engine="python", dtype=str
            )
        except Exception as e:
            raise ValueError(f"Cannot read sidecar as delimited text ({enc}): {e}") from e
        df = df.fillna("")

    cols = [str(c).strip() for c in df.columns]
    df.columns = cols
    key_col = next((c for c in cols if c.lower() == "filename"), cols[0] if cols else None)
    if not key_col:
        raise ValueError("Sidecar has no columns to import")
    # v2.0.14-rc2: when the key column is one of the alternative match-key
    # names, the OTHERS are alternative spellings of the same key — exclude
    # them from the imported fields (they used to be stored as custom
    # metadata on every matched document).
    drop_cols: set[str] = set()
    if key_col.lower() in _IMPORT_KEY_ALTERNATIVES:
        drop_cols = {c for c in cols
                     if c.lower() in _IMPORT_KEY_ALTERNATIVES and c.lower() != key_col.lower()}
    out: list[dict] = []
    for rec in df.to_dict(orient="records"):
        rec = {str(k).strip(): v for k, v in rec.items()}
        key = str(rec.get(key_col, "") or "").strip()
        fields = {
            k: v for k, v in rec.items()
            if k != key_col and k.lower() not in drop_cols and str(v).strip() != ""
        }
        out.append({"key": key, "fields": fields})
    return out


def _resolve_import_match(
    key: str, lookups: dict[str, dict[str, list[Any]]], start_stage: str
) -> tuple[object | None, str | None]:
    """Matching ladder: exact filename → basename → stem (B1), over the
    prebuilt lookup dicts from ``_build_import_lookups``. The ``match_key``
    parameter sets where the ladder STARTS (default filename = full ladder).

    v2.0.14-rc2: the KEY is normalised the same way as the document side
    (trim, ``\\`` → ``/``, basename, known-extension stem). Previously only
    the document name was basenamed/stemmed, so a key carrying a folder
    path ("Thorax/Thorax_2024_38.txt" or "Thorax\\Thorax_2024_38.txt")
    failed every stage, and a key with its extension ("name.txt") failed
    when ``match_key="stem"`` was selected.

    Returns (document, None) or (None, reason)."""
    norm, base, stem = _import_key_forms(key)
    key_by_stage = {"filename": norm, "basename": base, "stem": stem}
    for stage in _IMPORT_MATCH_STAGES[_IMPORT_MATCH_STAGES.index(start_stage):]:
        matches = lookups[stage].get(key_by_stage[stage]) or []
        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            return None, f"ambiguous at stage '{stage}' ({len(matches)} documents match)"
    return None, "no document matched the filename ladder"


@router.post("/corpora/{cid}/documents/import-metadata")
async def import_metadata_sidecar(
    cid: str,
    file: UploadFile = File(...),
    match_key: Literal["filename", "basename", "stem"] = Form("filename"),
    dry_run: bool = Form(True),
    encoding: str | None = Form(None),
    origin: Literal["ui", "api"] = Form("ui"),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Import per-document metadata from a sidecar spreadsheet (teacher-only,
    off the student allowlist like every metadata write — rule 10).

    .csv | .tsv | .xlsx | .json; the match column is ``filename`` (any case)
    or the first column; every other column is a metadata field validated
    against the project profile. ``dry_run`` defaults to TRUE: you see the
    per-row report before anything is committed. Arabic reality is honored:
    BOM-prefixed utf-8-sig, Excel utf-16 "Unicode Text" and cp1256 fallbacks
    are auto-detected, and one bad row never aborts the batch (rule 5).

    Commit: merge per document in ONE transaction, one MetadataAudit row per
    changed document (action="import"), exactly ONE epoch bump after commit.
    Re-importing the same file is a no-op (values equal → no update rows)."""
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Empty sidecar file")
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "Sidecar file exceeds the 20 MB limit")

    schema = await _project_schema_for_corpus(session, corpus)
    docs = (
        (await session.execute(select(Document).where(Document.corpus_id == cid)))
        .scalars()
        .all()
    )

    try:
        rows = _parse_sidecar_rows(raw, file.filename or "", encoding)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    errors: list[dict] = []
    schema_warnings: list[dict] = []
    schema_keys = {f["key"] for f in schema.get("fields", [])}
    # v2.0.14-rc2: "not in project schema" is reported ONCE PER COLUMN, not
    # once per row per column (a 16k-row sidecar with 6 custom columns minted
    # ~96k warnings and a 14 MB response). First-seen row/filename kept for
    # the report shape; the schema_value_warnings below stay per-row (they
    # are value-level findings).
    custom_field_columns: dict[str, dict[str, Any]] = {}
    matched = 0
    skipped = 0
    unmatched = 0
    plans: dict[str, dict] = {}
    seen_keys: set[str] = set()
    claimed_docs: set[str] = set()
    # v2.0.14-rc2: ladder lookups built ONCE per request (see
    # _build_import_lookups) — per-row matching is O(1) per stage.
    lookups = _build_import_lookups(docs)

    for row_no, row in enumerate(rows, start=1):
        key = row["key"]
        fields = row["fields"]
        if not key:
            skipped += 1
            errors.append({"row": row_no, "filename": "", "field": "match", "message": "empty match key"})
            continue
        if key in seen_keys:
            skipped += 1
            errors.append({"row": row_no, "filename": key, "field": "match",
                           "message": "duplicate match key within the file (first occurrence wins)"})
            continue
        seen_keys.add(key)
        for f_key in fields:
            if f_key not in schema_keys and f_key not in custom_field_columns:
                custom_field_columns[f_key] = {"row": row_no, "filename": key}
        doc, reason = _resolve_import_match(key, lookups, match_key)
        if doc is None:
            if reason and reason.startswith("ambiguous"):
                skipped += 1
                errors.append({"row": row_no, "filename": key, "field": "match", "message": reason})
            else:
                unmatched += 1
                errors.append({"row": row_no, "filename": key, "field": "match", "message": reason})
            continue
        if doc.id in claimed_docs:
            skipped += 1
            errors.append({"row": row_no, "filename": key, "field": "match",
                           "message": "another row already targets this document"})
            continue
        norm_fields, row_errors = validate_meta(schema, fields, strict=True)
        if row_errors:
            skipped += 1
            for err in row_errors:
                field_name = err.split(":", 1)[0] if ":" in err else ""
                errors.append({"row": row_no, "filename": key, "field": field_name, "message": err})
            continue
        claimed_docs.add(doc.id)
        matched += 1
        merged, merge_errors = merge_meta(doc.meta or {}, norm_fields, schema)
        if merge_errors:
            skipped += 1
            for err in merge_errors:
                field_name = err.split(":", 1)[0] if ":" in err else ""
                errors.append({"row": row_no, "filename": key, "field": field_name, "message": err})
            continue
        for warn in schema_value_warnings(schema, {**(doc.meta or {}), **norm_fields}):
            schema_warnings.append({"row": row_no, "filename": key, "field": warn.split(":", 1)[0], "message": warn})
        plans[doc.id] = {"doc": doc, "merged": merged, "old": dict(doc.meta or {})}

    # v2.0.14-rc2: one "not in project schema" warning per COLUMN (first-seen
    # row kept in the report shape).
    for f_key, first in custom_field_columns.items():
        schema_warnings.append({
            "row": first["row"], "filename": first["filename"], "field": f_key,
            "message": "not in project schema — stored as custom field",
        })

    updated = 0
    if not dry_run and plans:
        for plan in plans.values():
            doc = plan["doc"]
            merged = plan["merged"]
            if merged == plan["old"]:
                continue  # idempotent re-import — nothing changed
            doc.meta = merged  # reassign — SQLAlchemy change detection
            session.add(
                MetadataAudit(
                    entity_type="document",
                    entity_id=doc.id,
                    action="import",
                    changed={
                        k: {"old": plan["old"].get(k), "new": merged.get(k)}
                        for k in set(plan["old"]) | set(merged)
                        if plan["old"].get(k) != merged.get(k)
                    },
                    origin=origin,
                )
            )
            updated += 1
        await session.commit()
        from stats.service import bump_data_epoch

        bump_data_epoch()  # exactly ONE bump per commit (rule 3)

    return {
        "rows_total": len(rows),
        "matched": matched,
        "updated": updated,
        "skipped": skipped,
        "unmatched": unmatched,
        "errors": errors,
        "schema_warnings": schema_warnings,
        "dry_run": bool(dry_run),
    }


class SubcorpusCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = ""
    filter_criteria: dict = Field(default_factory=dict)


class SubcorpusFromCql(BaseModel):
    """v1.2.13-2: create a subcorpus from a CQL query.

    Members are the documents containing at least one match. The query is
    stored (kind="cql") and re-resolved at analysis time, so the member set
    follows re-annotation.
    """

    name: str = Field(..., min_length=1, max_length=128)
    query: str = Field(..., min_length=1)
    description: str = ""


class SubcorpusOut(BaseModel):
    id: str
    corpus_id: str
    name: str
    description: str
    filter_criteria: dict
    created_at: datetime


@router.post("/corpora/{cid}/subcorpora", response_model=SubcorpusOut)
async def create_subcorpus(
    cid: str, body: SubcorpusCreate, session: AsyncSession = Depends(get_session)
) -> SubcorpusOut:
    """Create a named subcorpus (saved filter) for a corpus.

    v0.1.19: A subcorpus is a saved filter over document metadata, e.g.:
        filter_criteria = {"genre": "news", "year_min": 2010}

    Analysis endpoints can optionally accept a subcorpus_id to restrict
    results to only matching documents.
    """
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    sc = Subcorpus(
        corpus_id=cid,
        name=body.name,
        description=body.description,
        filter_criteria=body.filter_criteria,
    )
    session.add(sc)
    await session.flush()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: analysis scoping changed
    return SubcorpusOut(
        id=sc.id,
        corpus_id=sc.corpus_id,
        name=sc.name,
        description=sc.description,
        filter_criteria=sc.filter_criteria,
        created_at=sc.created_at,
    )


@router.post("/corpora/{cid}/subcorpora/from-cql", response_model=SubcorpusOut)
async def create_subcorpus_from_cql(
    cid: str, body: SubcorpusFromCql, session: AsyncSession = Depends(get_session)
) -> SubcorpusOut:
    """v1.2.13-2: create a named subcorpus from a CQL query (teacher-only).

    OFF the student allowlist on purpose — this is subcorpus management.
    The query is validated up front (CqlSyntaxError → 422); membership is
    re-resolved at analysis time so re-annotation keeps the filter honest.
    """
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    from stats.cql import (
        CqlDeadlineExceededError,
        CqlSyntaxError,
        CqlTooExpensiveError,
        find_cql_spans,
    )

    # Dry-run validation only — membership is re-resolved at analysis time so
    # re-annotation keeps the filter honest. The match set itself is discarded.
    try:
        await find_cql_spans(session, cid, body.query)
    except CqlSyntaxError as exc:
        raise HTTPException(422, detail=f"Invalid CQL query: {exc}") from exc
    except CqlTooExpensiveError as exc:
        raise HTTPException(422, detail=f"CQL query too expensive: {exc}") from exc
    except CqlDeadlineExceededError as exc:
        raise HTTPException(504, detail=f"CQL query timed out: {exc}") from exc
    criteria = {"kind": "cql", "query": body.query}
    sc = Subcorpus(
        corpus_id=cid,
        name=body.name,
        description=body.description or f"CQL: {body.query}",
        filter_criteria=criteria,
    )
    session.add(sc)
    await session.flush()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: analysis scoping changed
    return SubcorpusOut(
        id=sc.id,
        corpus_id=sc.corpus_id,
        name=sc.name,
        description=sc.description,
        filter_criteria=sc.filter_criteria,
        created_at=sc.created_at,
    )


@router.get("/corpora/{cid}/subcorpora", response_model=list[SubcorpusOut])
async def list_subcorpora(
    cid: str, session: AsyncSession = Depends(get_session)
) -> list[SubcorpusOut]:
    """List all subcorpora (saved filters) for a corpus."""
    stmt = select(Subcorpus).where(Subcorpus.corpus_id == cid).order_by(Subcorpus.created_at.desc())
    subs = (await session.execute(stmt)).scalars().all()
    return [
        SubcorpusOut(
            id=s.id,
            corpus_id=s.corpus_id,
            name=s.name,
            description=s.description,
            filter_criteria=s.filter_criteria,
            created_at=s.created_at,
        )
        for s in subs
    ]


@router.delete("/corpora/{cid}/subcorpora/{sid}")
async def delete_subcorpus(
    cid: str, sid: str, session: AsyncSession = Depends(get_session)
) -> dict:
    """Delete a subcorpus (saved filter). Does NOT delete documents."""
    sc = await session.get(Subcorpus, sid)
    if not sc or sc.corpus_id != cid:
        raise HTTPException(404, "Subcorpus not found")
    await session.delete(sc)
    await session.commit()
    from stats.service import bump_data_epoch

    bump_data_epoch()  # r8 P0-1: analysis scoping changed
    return {"deleted": sid}


async def resolve_subcorpus_document_ids(session: AsyncSession, subcorpus_id: str) -> list[str]:
    """Resolve a saved subcorpus (named filter) to its matching document IDs.

    Issue 2 fix: the previous helper (``apply_subcorpus_filter``) called
    ``session.get_sync()``, which does not exist on AsyncSession, and was not
    called from anywhere — so subcorpora could be created but never used for
    analysis. The analysis handlers (concordance / frequency / collocations /
    keyness) now accept an optional ``subcorpus_id``, resolve it through this
    function, and restrict their token queries to the returned documents.

    v1.2.13-2: a subcorpus created by-CQL stores
    ``filter_criteria = {"kind": "cql", "query": …}`` and resolves to the
    documents containing at least one match (the CQL pattern is re-run at
    resolution time under the standard matcher guards, so the member set
    always reflects the current annotation version).

    Raises HTTPException(404) if the subcorpus does not exist. Returns the
    (possibly empty) list of matching document IDs.
    """
    sc = await session.get(Subcorpus, subcorpus_id)
    if not sc:
        raise HTTPException(404, "Subcorpus not found")
    if not sc.filter_criteria:
        return []
    # v1.2.13-2: CQL-defined subcorpus — documents with ≥1 match.
    if sc.filter_criteria.get("kind") == "cql":
        from stats.cql import (
            CqlDeadlineExceededError,
            CqlSyntaxError,
            CqlTooExpensiveError,
            find_cql_spans,
        )

        query = str(sc.filter_criteria.get("query", ""))
        if not query:
            return []
        try:
            match_set = await find_cql_spans(session, sc.corpus_id, query)
        except (CqlSyntaxError, CqlTooExpensiveError) as exc:
            raise HTTPException(422, detail=f"Subcorpus CQL query failed: {exc}") from exc
        except CqlDeadlineExceededError as exc:
            raise HTTPException(504, detail=f"Subcorpus CQL query timed out: {exc}") from exc
        return sorted(match_set.per_document().keys())
    # Find documents whose meta matches the filter criteria
    doc_stmt = select(Document.id).where(Document.corpus_id == sc.corpus_id)
    # Apply each filter criterion as a JSON match
    # For simple key-value pairs: meta->>'key' = 'value'
    # For year_min/year_max: meta->>'year' >= year_min
    # v2.0.13-rc1 (D6): two new criteria shapes — ``<key>_in`` (set
    # membership) and ``<key>_exists`` (coverage filtering). Exact-value and
    # numeric-range criteria are unchanged.
    for key, value in sc.filter_criteria.items():
        if key == "year_min":
            doc_stmt = doc_stmt.where(Document.meta["year"].as_string() >= str(value))
        elif key == "year_max":
            doc_stmt = doc_stmt.where(Document.meta["year"].as_string() <= str(value))
        elif key.endswith("_in"):
            base = key[: -len("_in")]
            values = value if isinstance(value, list) else [value]
            doc_stmt = doc_stmt.where(
                Document.meta[base].as_string().in_([str(v) for v in values])
            )
        elif key.endswith("_exists"):
            base = key[: -len("_exists")]
            if value:
                doc_stmt = doc_stmt.where(Document.meta[base].as_string().isnot(None))
            else:
                doc_stmt = doc_stmt.where(Document.meta[base].as_string().is_(None))
        else:
            doc_stmt = doc_stmt.where(Document.meta[key].as_string() == str(value))
    rows = (await session.execute(doc_stmt)).scalars().all()
    return list(rows)


# --------------------------------------------------------------------------- #
# v2.0.13-rc1: metadata schema + coverage + audit (Workstream A)
# --------------------------------------------------------------------------- #


class MetadataFieldIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    label_en: str | None = None
    label_ar: str | None = None
    type: Literal["string", "text", "integer", "date", "language", "enum"]
    values: list[str] | None = None
    required: bool = False
    min: int | None = None
    max: int | None = None
    max_length: int | None = None
    personal_data: bool = False


class MetadataSchemaIn(BaseModel):
    version: int = 1
    fields: list[MetadataFieldIn]


async def _schema_counts_for_keys(
    session: AsyncSession, project: Project, keys: list[str]
) -> dict[str, int]:
    """Documents-per-key usage counts (PUT deletion guard, D2)."""
    corpus_ids = (
        (await session.execute(select(Corpus.id).where(Corpus.project_id == project.id)))
        .scalars()
        .all()
    )
    if not corpus_ids:
        return {}
    counts: dict[str, int] = {}
    for key in keys:
        stmt = select(func.count(Document.id)).where(
            Document.corpus_id.in_(corpus_ids), Document.meta[key].as_string().isnot(None)
        )
        counts[key] = (await session.execute(stmt)).scalar() or 0
    return counts


@router.get("/projects/{pid}/metadata/schema")
async def get_metadata_schema(pid: str, session: AsyncSession = Depends(get_session)) -> dict:
    """The project's metadata profile (v2.0.13-rc1 A3).

    Lazily seeds the default profile for legacy projects (D2). READ is on
    the student allowlist; only PUT is teacher-only (rule 10)."""
    project = await session.get(Project, pid)
    if not project:
        raise HTTPException(404, "Project not found")
    schema = ensure_default_schema(project)
    await session.commit()  # persist a lazy seed
    return {"project_id": pid, **schema}


@router.put("/projects/{pid}/metadata/schema")
async def put_metadata_schema(
    pid: str, body: MetadataSchemaIn, session: AsyncSession = Depends(get_session)
) -> dict:
    """Replace the project's metadata profile (teacher-only; off the student
    allowlist like every metadata write, rule 10).

    Allowed (D2): adding fields, editing labels/values/required. Refused
    with 409: deleting a key that any document still carries (keys are
    immutable once data exists — renames need a migration endpoint, out of
    scope for rc1, so the UI must not offer rename)."""
    project = await session.get(Project, pid)
    if not project:
        raise HTTPException(404, "Project not found")
    try:
        new_schema = normalize_project_schema(body.model_dump(exclude_none=False))
    except ValueError as e:
        raise HTTPException(422, detail=str(e)) from e

    current = ensure_default_schema(project)
    old_keys = {f["key"] for f in current.get("fields", [])}
    new_keys = {f["key"] for f in new_schema.get("fields", [])}
    removed = sorted(old_keys - new_keys)
    if removed:
        usage = await _schema_counts_for_keys(session, project, removed)
        carried = {k: n for k, n in usage.items() if n > 0}
        if carried:
            raise HTTPException(
                409,
                detail={
                    "message": (
                        "Cannot remove schema fields that documents still carry — "
                        "keys are immutable once data exists. Clear the values "
                        "first or keep the field."
                    ),
                    "counts": carried,
                },
            )
    project.metadata_schema = new_schema  # reassign — change detection
    await session.commit()
    log.info("metadata_schema_updated", project_id=pid, fields=len(new_schema["fields"]))
    return {"ok": True, "project_id": pid, "schema": new_schema}


@router.get("/corpora/{cid}/metadata/coverage")
async def get_metadata_coverage(cid: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Per-field completeness for the corpus (allowlisted read — S1).

    Powers the coverage panel (D-UI4) and the AI snapshot (E4): researchers
    cannot claim representativeness without seeing what is tagged."""
    corpus = await session.get(Corpus, cid)
    if not corpus:
        raise HTTPException(404, "Corpus not found")
    schema = await _project_schema_for_corpus(session, corpus)
    docs = (
        (await session.execute(select(Document.meta).where(Document.corpus_id == cid)))
        .scalars()
        .all()
    )
    coverage = describe_coverage(list(docs), schema)
    return {"corpus_id": cid, "schema_version": schema.get("version"), **coverage}


@router.get("/corpora/{cid}/metadata/audit")
async def get_metadata_audit(
    cid: str, limit: int = Query(100, ge=1, le=500), session: AsyncSession = Depends(get_session)
) -> dict:
    """Provenance trail for the corpus's metadata (teacher-only, D4)."""
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    doc_ids = (
        (await session.execute(select(Document.id).where(Document.corpus_id == cid)))
        .scalars()
        .all()
    )
    image_ids = (
        (
            await session.execute(
                select(Image.id)
                .join(ImageSet, Image.image_set_id == ImageSet.id)
                .where(ImageSet.corpus_id == cid)
            )
        )
        .scalars()
        .all()
    )
    entity_ids = list(doc_ids) + list(image_ids) + [cid]
    stmt = (
        select(MetadataAudit)
        .where(
            MetadataAudit.entity_type.in_(["document", "image", "corpus"]),
            MetadataAudit.entity_id.in_(entity_ids),
        )
        .order_by(MetadataAudit.created_at.desc(), MetadataAudit.id.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return {
        "corpus_id": cid,
        "items": [
            {
                "id": r.id,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "action": r.action,
                "changed": r.changed or {},
                "origin": r.origin,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


