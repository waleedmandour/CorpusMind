"""
SQLAlchemy models for the CorpusMind storage layer (§7.3).

A project contains text corpora (and, in Phase 4, image sets). A corpus
contains documents. A document is parsed into tokens with lemma/POS/morph/
dependency annotations (CoNLL-U-compatible). Every corpus is versioned —
re-running the pipeline with an upgraded tagger creates a new annotation
version rather than silently overwriting the old one (§4.8).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _uuid() -> str:
    return uuid.uuid4().hex[:16]


class Base(DeclarativeBase):
    """Declarative base for all CorpusMind models."""


# --------------------------------------------------------------------------- #
# Projects & corpora
# --------------------------------------------------------------------------- #


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(8), default="en")  # ISO 639-1
    visibility: Mapped[str] = mapped_column(String(16), default="private")  # private | public
    metadata_schema: Mapped[dict] = mapped_column(JSON, default=dict)  # user-definable
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    corpora: Mapped[list[Corpus]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Corpus(Base):
    __tablename__ = "corpora"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    language: Mapped[str] = mapped_column(String(8), default="en")
    # Register/genre metadata (academic, news, spoken, fiction, blog, legal, medical, etc.)
    # Used for subcorpus filtering in analysis views + register-aware keyness.
    genre: Mapped[str] = mapped_column(String(64), default="mixed")
    # v1.2.0 Learner Research: optional learner-corpus facets (ALC-style).
    # l1 = the learners' first language (e.g. "Arabic", "L1:ar"),
    # proficiency = CEFR level (A1–C2) when known. Optional, free-form;
    # per-document overrides live in Document.meta under the same keys.
    l1: Mapped[str] = mapped_column(String(64), default="")
    proficiency: Mapped[str] = mapped_column(String(16), default="")
    # The pipeline recipe: tokenizer/tagger/parser + versions (§8.1)
    pipeline_recipe: Mapped[dict] = mapped_column(JSON, default=dict)
    # Aggregate stats cache (token count, type count, etc.) — recomputed on ingestion
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    project: Mapped[Project] = relationship(back_populates="corpora")
    documents: Mapped[list[Document]] = relationship(back_populates="corpus", cascade="all, delete-orphan")
    annotation_versions: Mapped[list[AnnotationVersion]] = relationship(back_populates="corpus", cascade="all, delete-orphan")


class Document(Base):
    """A source file ingested into a corpus. Stores the cleaned text;
    token-level annotations live in the AnnotationVersion / Token tables."""
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    format: Mapped[str] = mapped_column(String(16), default="txt")  # txt|docx|pdf|html|xml|csv
    encoding: Mapped[str] = mapped_column(String(16), default="utf-8")
    detected_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    raw_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    cleaned_text: Mapped[str] = mapped_column(Text, default="")
    # User-definable metadata (genre, year, author, register, discipline, etc.)
    # NB: 'metadata' is reserved by SQLAlchemy's Declarative API, so we use 'meta'.
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    corpus: Mapped[Corpus] = relationship(back_populates="documents")


class AnnotationVersion(Base):
    """A versioned annotation pass over a corpus (§4.8 reproducibility).

    Re-running the pipeline with an upgraded tagger creates a new row here
    rather than overwriting the old one. The active version is the one with
    the highest `created_at` for a given corpus.
    """
    __tablename__ = "annotation_versions"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    version_label: Mapped[str] = mapped_column(String(64), default="v1")
    # The exact spaCy/Stanza/etc. model name + version used
    model_name: Mapped[str] = mapped_column(String(128), default="spacy:en_core_web_sm")
    model_version: Mapped[str] = mapped_column(String(64), default="")
    tokenizer: Mapped[str] = mapped_column(String(64), default="spacy-default")
    tagger: Mapped[str] = mapped_column(String(64), default="spacy-default")
    parser: Mapped[str] = mapped_column(String(64), default="spacy-default")
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    type_count: Mapped[int] = mapped_column(Integer, default=0)
    sentence_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    corpus: Mapped[Corpus] = relationship(back_populates="annotation_versions")
    tokens: Mapped[list[Token]] = relationship(back_populates="version", cascade="all, delete-orphan")


class Token(Base):
    """A single token with its annotations. CoNLL-U-compatible schema."""
    __tablename__ = "tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("annotation_versions.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    sentence_idx: Mapped[int] = mapped_column(Integer, default=0, index=True)  # sentence number within document
    token_idx: Mapped[int] = mapped_column(Integer, default=0)  # token number within sentence
    text: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    lemma: Mapped[str] = mapped_column(String(255), default="", index=True)
    pos: Mapped[str] = mapped_column(String(32), default="", index=True)        # UPOS
    pos_fine: Mapped[str] = mapped_column(String(32), default="")               # XPOS
    morph: Mapped[str] = mapped_column(String(255), default="")                 # Feats
    dep_head: Mapped[int] = mapped_column(Integer, default=0)                   # 0 = root
    dep_rel: Mapped[str] = mapped_column(String(32), default="")                # UD relation
    is_punct: Mapped[bool] = mapped_column(default=False)
    is_stop: Mapped[bool] = mapped_column(default=False)

    version: Mapped[AnnotationVersion] = relationship(back_populates="tokens")

    __table_args__ = (
        Index("ix_tokens_version_text", "version_id", "text"),
        Index("ix_tokens_version_lemma", "version_id", "lemma"),
        Index("ix_tokens_version_pos", "version_id", "pos"),
        Index("ix_tokens_version_doc_sent", "version_id", "document_id", "sentence_idx", "token_idx"),
        # Fix #14: Add partial index for is_punct to speed up queries that
        # filter out punctuation (the most common query pattern).
        Index("ix_tokens_version_real", "version_id", "is_punct"),
    )


# --------------------------------------------------------------------------- #
# Conversations (AI Assistant audit trail — §11)
# --------------------------------------------------------------------------- #


class Conversation(Base):
    """Persisted conversation. Phase 0 had these in-memory; Phase 1 persists."""
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), default="ollama")
    model: Mapped[str] = mapped_column(String(128), default="")
    framework: Mapped[str | None] = mapped_column(String(64), nullable=True)  # active framework lens
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    turns: Mapped[list[ConversationTurn]] = relationship(back_populates="conversation", cascade="all, delete-orphan", order_by="ConversationTurn.idx")


class ConversationTurn(Base):
    """One turn in a conversation. Carries the load-bearing `grounded` flag
    plus the evidence IDs the assistant cited (§11.1)."""
    __tablename__ = "conversation_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | system | tool
    content: Mapped[str] = mapped_column(Text, default="")
    grounded: Mapped[bool] = mapped_column(default=False)
    tool_calls: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[list] = mapped_column(JSON, default=list)  # [{kind, ref, snippet}]
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0)
    # Human-in-the-loop verification: the linguist can accept, reject, or
    # edit the AI's interpretation. This is the load-bearing implementation
    # of "AI assists, human decides" (§4 Principle 2 extension).
    verified: Mapped[str | None] = mapped_column(String(16), nullable=True)  # accepted | rejected | edited | None
    verification_notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="turns")


# --------------------------------------------------------------------------- #
# Images (Phase 4 — Suite B Vision)
# --------------------------------------------------------------------------- #


class ImageSet(Base):
    """A set of images within a corpus (Phase 4).

    v1.0.9 Lens round: ``description`` documents the set's provenance the way
    corpus-construction norms require (sampling frame, source, period covered).
    """
    __tablename__ = "image_sets"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # v1.0.9: sampling/provenance notes (where the images came from, period,
    # selection criteria) — the image-corpus analogue of corpus documentation.
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    images: Mapped[list[Image]] = relationship(back_populates="image_set", cascade="all, delete-orphan")


class Image(Base):
    """An ingested image with its analysis results."""
    __tablename__ = "images"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    image_set_id: Mapped[str] = mapped_column(ForeignKey("image_sets.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    format: Mapped[str] = mapped_column(String(16), default="jpg")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    # The raw image bytes are stored on disk (data_dir/images/{id}.{ext}),
    # not in the DB — keeps the DB lean.
    storage_path: Mapped[str] = mapped_column(String(1024), default="")
    # Cached analysis results (colour, composition, OCR, visual grammar)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    # Optional co-occurring text (caption, alt-text, article body)
    caption: Mapped[str] = mapped_column(Text, default="")
    # v1.0.9: metadata JSON — {"user": {source, date, license, genre,
    # language, notes}, "exif": {...}, "xmp": {...}}. EXIF/XMP are extracted
    # on ingest (privacy-safe: GPS deliberately NOT extracted); "user" keys
    # are researcher-editable (IPTC-Core-aligned descriptive fields).
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    image_set: Mapped[ImageSet] = relationship(back_populates="images")


# --------------------------------------------------------------------------- #
# Phase 6 — Research workflow (§8.23) + Collaboration (§10.2)
# --------------------------------------------------------------------------- #


class SavedSearch(Base):
    """A saved search query (§8.23). Persists query + parameters for re-use."""
    __tablename__ = "saved_searches"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    corpus_id: Mapped[str | None] = mapped_column(ForeignKey("corpora.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    search_type: Mapped[str] = mapped_column(String(32), default="concordance")  # concordance|collocation|keyness|...
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)  # window, level, min_freq, etc.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Bookmark(Base):
    """A bookmarked concordance line or analysis result (§8.23)."""
    __tablename__ = "bookmarks"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(255), default="")
    reference_type: Mapped[str] = mapped_column(String(32), default="concordance_line")  # concordance_line|stat|image_region|...
    reference_id: Mapped[str] = mapped_column(String(255), default="")  # e.g. "doc:sent:tok" or "stat:ll:..."
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Favorite(Base):
    """A favorited item — quick-access pin (§8.23)."""
    __tablename__ = "favorites"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    item_type: Mapped[str] = mapped_column(String(32), default="corpus")  # corpus|search|bookmark|conversation
    item_id: Mapped[str] = mapped_column(String(16), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SharedProject(Base):
    """A project shared with other users (§10.2 collaboration).

    Phase 6 implements save-and-sync (not real-time CRDT co-editing, per
    the §7.4 decision). A shared project can be marked public (anyone can
    access) or private (invite-only).
    """
    __tablename__ = "shared_projects"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, unique=True)
    share_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # for public sharing
    visibility: Mapped[str] = mapped_column(String(16), default="private")  # private|public
    sync_enabled: Mapped[bool] = mapped_column(default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SyncEvent(Base):
    """Audit log for project sync events (§7.4 save-and-sync)."""
    __tablename__ = "sync_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(32))  # push|pull|conflict|resolve
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Subcorpus(Base):
    """A named saved filter over a corpus's documents.

    v0.1.19: Enables register-matched keyness and subcorpus comparison.
    A subcorpus is NOT a separate set of documents — it's a saved filter
    (e.g., "News only", "Pre-2020", "Academic writing") that restricts
    which documents are included in an analysis.

    The filter_criteria JSON stores key-value pairs that are matched
    against Document.meta fields. For example:
        {"genre": "news", "year_min": 2010, "year_max": 2020}

    Analysis endpoints accept an optional subcorpus_id parameter that
    applies the filter before computing results.
    """
    __tablename__ = "subcorpora"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    corpus_id: Mapped[str] = mapped_column(ForeignKey("corpora.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # JSON filter criteria — matched against Document.meta
    # e.g. {"genre": "news"} or {"register": "academic", "year_min": 2015}
    filter_criteria: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MetadataAudit(Base):
    """v2.0.13-rc1 — provenance trail for every metadata mutation (D4).

    One row per mutating action (single update, bulk tag, sidecar import,
    TEI-header harvest), recording what/when/whence so corpus-construction
    provenance is auditable. Created automatically via ``Base.metadata
    create_all`` — no manual migration (the repo relies on create_all).
    NB: 'metadata' is SQLAlchemy-reserved; the JSON payload column is named
    ``changed`` and the JSON column discipline is reassign-not-mutate.
    """

    __tablename__ = "metadata_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(16))  # document | image | corpus
    entity_id: Mapped[str] = mapped_column(String(16), index=True)
    action: Mapped[str] = mapped_column(String(16))  # update | bulk_update | import | tei_harvest
    changed: Mapped[dict] = mapped_column(JSON, default=dict)  # {key: {"old": …, "new": …}}
    origin: Mapped[str] = mapped_column(String(16))  # ui | api | import | assistant | ingest
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StopwordList(Base):
    """A named stopword list (v1.0.1).

    User-editable word lists applied as an optional filter in frequency,
    collocation and keyness analysis. Built-in lists (English, Arabic) are
    resolved virtually via the reserved ids 'builtin:en' / 'builtin:ar' and
    are not stored in the table.
    """
    __tablename__ = "stopword_lists"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    language: Mapped[str] = mapped_column(String(8), default="en")
    words: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SavedQuery(Base):
    """A saved analysis query, per project (v1.2.13-2).

    Stores CQL (and simple) queries so researchers and teachers can reuse
    and share them within a project. Teacher-only CRUD (deliberately OFF the
    student allowlist: saves are shared through the teacher token and would
    clutter the class space under the shared student token).
    """
    __tablename__ = "saved_queries"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    corpus_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="cql")  # cql | simple
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class KwicVectorCache(Base):
    """Sentence-embedding cache for Vector KWIC (v1.2.0).

    Embedding every KWIC context window is expensive (one Ollama call per
    line), so vectors are cached per (corpus, line key, model). The cache is
    keyed by the embedding model name as well — switching models (e.g.
    bge-m3 → nomic-embed-text) invalidates rows naturally because the
    lookup filters on the exact model. `line_key` embeds the context window
    size (`{line_id}|w{window}`) so widening the window recomputes rather
    than reusing mismatched-context vectors.
    """
    __tablename__ = "kwic_vector_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    corpus_id: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    line_key: Mapped[str] = mapped_column(String(256), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    # JSON-serialized list of floats (bge-m3 = 1024 dims). TEXT under SQLite.
    vector: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


Index(
    "ix_kwic_vector_cache_lookup",
    KwicVectorCache.corpus_id,
    KwicVectorCache.model,
    KwicVectorCache.line_key,
)
