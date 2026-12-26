from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.config import get_settings
from backend.database.models import Base

_engine: Engine | None = None
_session_factory: sessionmaker | None = None
_override_url: str | None = None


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


def _ensure_sqlite_columns(engine: Engine) -> None:
    """Tiny forward-only migration for existing local SQLite databases."""
    if engine.dialect.name != "sqlite":
        return
    additions = {
        "tasks": {
            "target_key": "VARCHAR(60) DEFAULT 'mock_shop'",
            "model_name": "VARCHAR(120)",
            "target_id": "VARCHAR(36)",
            "model_override": "VARCHAR(160)",
            "trace_id": "VARCHAR(64)",
            "trace_url": "VARCHAR(1000)",
            "trace_backend": "VARCHAR(32)",
        },
        "test_cases": {
            "review_json": "JSON DEFAULT '{}'",
        },
        "test_targets": {
            "authorized_scope_json": "JSON",
        },
        "executions": {
            "request_excerpt": "TEXT DEFAULT ''",
        },
        "background_jobs": {
            "active_key": "VARCHAR(36)",
            "lease_owner": "VARCHAR(200)",
            "lease_expires_at": "DATETIME",
        },
    }
    with engine.begin() as conn:
        for table, columns in additions.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}
            if not existing:
                continue
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        if conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table' AND name='background_jobs'").fetchone():
            # Backfill the active-key of jobs created by older versions. Keeping only
            # the newest active job per task mirrors the previous UI/service behaviour
            # and lets the unique active-job index be created safely.
            active = conn.exec_driver_sql(
                "SELECT id, task_id FROM background_jobs WHERE status IN ('queued','running') "
                "ORDER BY task_id, created_at DESC, attempt DESC"
            ).fetchall()
            seen: set[str] = set()
            for job_id, task_id in active:
                if task_id in seen:
                    conn.exec_driver_sql(
                        "UPDATE background_jobs SET active_key = NULL, status = 'interrupted', "
                        "error = '旧的重复活动任务在升级时被标记为中断', finished_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (job_id,),
                    )
                else:
                    seen.add(task_id)
                    conn.exec_driver_sql(
                        "UPDATE background_jobs SET active_key = ? WHERE id = ?",
                        (task_id, job_id),
                    )
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_background_jobs_active_key "
                "ON background_jobs(active_key) WHERE active_key IS NOT NULL"
            )


def init_db() -> None:
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns(engine)


def reset_engine(url: str | None = None) -> None:
    """Dispose current engine. Used by tests and maintenance scripts."""
    global _engine, _session_factory, _override_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _override_url = url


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