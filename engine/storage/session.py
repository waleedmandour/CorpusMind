"""Async SQLAlchemy session management."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.settings import get_settings
from storage.models import Base

# Module-level engine — created lazily on first use.
_engine = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _get_engine():
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.sqlite_url,
            echo=False,
            future=True,
            # SQLite needs this for foreign keys + concurrent writes from one process.
            connect_args={"check_same_thread": False, "timeout": 30.0},
        )
        # v1.0.1: register a REGEXP function on every raw SQLite connection so
        # concordance queries can use `col REGEXP pattern` (Python re syntax).
        # The function itself is case-sensitive; callers prepend (?i) for
        # case-insensitive matching.
        from sqlalchemy import event

        @event.listens_for(_engine.sync_engine, "connect")
        def _register_regexp(dbapi_connection, _record):
            import re as _re

            def _regexp(pattern, value):
                if pattern is None or value is None:
                    return None
                try:
                    return _re.search(pattern, str(value)) is not None
                except _re.error:
                    return None

            dbapi_connection.create_function("REGEXP", 2, _regexp)

            # v1.2.0 (item 6): Arabic normalization as a SQL scalar function so
            # frequency/collocation/keyness/n-gram aggregations can GROUP BY a
            # normalized key without streaming every token into Python. Mirrors
            # the ingestion-time cleaning: strip harakat, unify
            # أ إ آ → ا, ة → ه, ى → ي (+ lowercase for Latin safety).
            def _arnorm(value):
                if value is None:
                    return None
                s = str(value).lower()
                s = _re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)  # harakat + tatweel
                s = _re.sub(r"[\u0623\u0625\u0622]", "\u0627", s)  # أ إ آ → ا
                s = s.replace("\u0629", "\u0647")                 # ة → ه
                s = s.replace("\u0649", "\u064A")                 # ى → ي
                return s

            dbapi_connection.create_function("arnorm", 1, _arnorm)

            # v2.0.10 (Part 1 item 2): diacritic-only strip as a SQL scalar —
            # the exact SQL mirror of stats.service._fold (lowercase + NFD
            # combining-mark removal). Lemma-level matching for an UNVOCALIZED
            # query compares ar_strip(lower(lemma)) with the Python-folded
            # query so حُكُومَة matches حكومة WITHOUT the arnorm orthographic
            # unification (أإآ→ا, ة→ه, ى→ي), which is an opt-in choice, not a
            # matching prerequisite.
            def _ar_strip(value):
                if value is None:
                    return None
                import unicodedata as _ud

                s = str(value).lower()
                return "".join(
                    c for c in _ud.normalize("NFD", s) if not _ud.combining(c)
                )

            dbapi_connection.create_function("ar_strip", 1, _ar_strip)

            # v1.2.11: language-appropriate normalizers for Persian, Urdu and
            # Hindi. Python mirrors live in nlp/normalizers.py and parity is
            # pinned by tests (tests/test_language_parity.py) over the same
            # fixtures. Arabic's arnorm is deliberately NOT applied to these
            # languages: they share the script, not the orthographic rules.
            from nlp import normalizers as _norms

            def _fanorm(value, mode="keep"):
                if value is None:
                    return None
                return _norms.fa_norm(str(value), mode if mode else "keep")

            def _urnorm(value, mode="keep"):
                if value is None:
                    return None
                return _norms.ur_norm(str(value), mode if mode else "keep")

            def _hinorm(value):
                if value is None:
                    return None
                return _norms.hi_norm(str(value))

            dbapi_connection.create_function("fanorm", 1, _fanorm)
            dbapi_connection.create_function("fanorm", 2, _fanorm)
            dbapi_connection.create_function("urnorm", 1, _urnorm)
            dbapi_connection.create_function("urnorm", 2, _urnorm)
            dbapi_connection.create_function("hinorm", 1, _hinorm)

            # v1.2.13-2: Unicode-aware case-insensitive key for the CQL %c
            # prefilter. SQLite's lower()/LIKE are ASCII-only, which silently
            # dropped non-ASCII candidates ('"école" %c' found 1 of 3).
            # NFC(str.casefold(x)) — MUST stay exactly in sync with
            # stats/cql.py::_casefold_u (the prefilter/matcher superset
            # property depends on both layers folding identically).
            import unicodedata as _unicodedata

            def _unicase(value):
                if value is None:
                    return None
                s = str(value)
                return _unicodedata.normalize("NFC", s.casefold())

            dbapi_connection.create_function("unicase", 1, _unicase, deterministic=True)

        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    return _engine


async def _migrate_sqlite(conn) -> None:
    """Lightweight column migrations for databases created before v1.0.9.

    create_all() only creates missing TABLES — it never alters existing ones.
    The v1.0.9 Lens round added ImageSet.description and Image.meta, so
    engines upgrading an existing data directory would crash on first SELECT
    (or silently drop the new fields) without these ALTERs. Each migration
    checks PRAGMA table_info first, so it is idempotent.
    """
    from sqlalchemy import text

    async def _columns(table: str) -> set[str]:
        rows = await conn.execute(text(f"PRAGMA table_info({table})"))
        return {row[1] for row in rows.fetchall()}

    image_set_cols = await _columns("image_sets")
    if image_set_cols and "description" not in image_set_cols:
        await conn.execute(text("ALTER TABLE image_sets ADD COLUMN description TEXT NOT NULL DEFAULT ''"))

    image_cols = await _columns("images")
    if image_cols and "meta" not in image_cols:
        # JSON columns are TEXT underneath in SQLite; '{}' deserializes to {}.
        await conn.execute(text("ALTER TABLE images ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'"))

    # v1.2.0 (item 5): Learner Research corpus facets (optional L1 + CEFR level).
    corpus_cols = await _columns("corpora")
    if corpus_cols and "l1" not in corpus_cols:
        await conn.execute(text("ALTER TABLE corpora ADD COLUMN l1 VARCHAR(64) NOT NULL DEFAULT ''"))
    if corpus_cols and "proficiency" not in corpus_cols:
        await conn.execute(text("ALTER TABLE corpora ADD COLUMN proficiency VARCHAR(16) NOT NULL DEFAULT ''"))


async def init_db() -> None:
    """Create all tables + run idempotent column migrations. Safe on every startup."""
    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _migrate_sqlite(conn)
    await _enable_wal_mode(engine)


async def _enable_wal_mode(engine: AsyncEngine) -> None:
    """r5: convert the data-directory DB to WAL journal mode (best-effort).

    In the default DELETE journal mode a reader blocks behind any in-flight
    write commit — on slow/antivirus-scanned Windows disks a large ingestion
    commit could hold the corpus-mode bulk start (and every other reader) up
    to the 30s busy timeout, surfacing as an opaque error. WAL lets readers
    proceed while a write commits. The mode is stored in the DB file header:
    this is a one-time conversion per data directory; :memory: test DBs
    report "memory" and are untouched. Best-effort by design — a filesystem
    that refuses WAL (some network shares) keeps DELETE mode instead of
    failing engine boot.
    """
    from app.logging import get_logger

    _log = get_logger(__name__)
    try:
        async with engine.connect() as conn:
            row = await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            mode = row.scalar()
        if mode and str(mode).lower() == "wal":
            _log.info("sqlite_journal_mode", mode="wal")
        else:
            _log.debug("sqlite_journal_mode", mode=str(mode))
    except Exception as e:
        _log.warning("sqlite_wal_unavailable", error=str(e))


async def dispose_db() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _sessionmaker = None


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Context manager that yields a session and commits/rolls back automatically."""
    _get_engine()
    assert _sessionmaker is not None
    async with _sessionmaker() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency — yields a session per request, commits on success."""
    _get_engine()
    assert _sessionmaker is not None
    async with _sessionmaker() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise
        finally:
            await s.close()
