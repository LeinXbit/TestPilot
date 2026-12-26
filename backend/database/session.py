from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.config import PROJECT_ROOT, get_settings

_engine: Engine | None = None
_session_factory: sessionmaker | None = None
_override_url: str | None = None
_migrated_engine_identity: int | None = None
_migration_lock = threading.Lock()


class DatabaseMigrationError(RuntimeError):
    """Raised when Alembic cannot bring the configured database to head."""


def _make_engine(url: str) -> Engine:
    settings = get_settings()
    if url.startswith("sqlite:///"):
        settings.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 20},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    return engine


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        url = _override_url or get_settings().database_url
        _engine = _make_engine(url)
        _session_factory = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False, future=True)
    return _engine


def get_session_factory() -> sessionmaker:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def _alembic_config(url: str):
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def migrate_database(url: str | None = None) -> None:
    """Run ``alembic upgrade head`` programmatically with a clear failure message."""
    from alembic import command

    target = url or _override_url or get_settings().database_url
    try:
        command.upgrade(_alembic_config(target), "head")
    except Exception as exc:  # noqa: BLE001 - wrap with actionable migration context
        raise DatabaseMigrationError(
            f"database migration failed for {target}: {type(exc).__name__}: {exc}"
        ) from exc


def current_migration_revision(url: str | None = None) -> str | None:
    """Return the database's current Alembic revision (or None on an empty DB)."""
    from alembic.runtime.migration import MigrationContext

    if url:
        engine = _make_engine(url)
        dispose = True
    else:
        engine = get_engine()
        dispose = False
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        if dispose:
            engine.dispose()


def init_db() -> None:
    """Ensure the configured database is migrated to Alembic head (cached per engine)."""
    global _migrated_engine_identity
    engine = get_engine()
    if _migrated_engine_identity == id(engine):
        return
    with _migration_lock:
        if _migrated_engine_identity == id(engine):
            return
        migrate_database(_override_url or get_settings().database_url)
        _migrated_engine_identity = id(engine)


def reset_engine(url: str | None = None) -> None:
    """Dispose current engine. Used by tests and maintenance scripts."""
    global _engine, _session_factory, _override_url, _migrated_engine_identity
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _override_url = url
    _migrated_engine_identity = None


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def new_session() -> Session:
    return get_session_factory()()