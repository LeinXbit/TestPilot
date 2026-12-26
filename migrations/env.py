"""Alembic environment for TestPilot.

Configuration precedence:
1. ``sqlalchemy.url`` explicitly set on the Alembic Config (used by tests/embedding)
2. ``DATABASE_URL`` / Settings (``.env``)
"""
from __future__ import annotations

import logging
from pathlib import Path

from alembic import context
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, pool, text
from sqlalchemy.engine import Connection

from backend.config import PROJECT_ROOT, get_settings
from backend.database.legacy import adopt_legacy_schema, legacy_backup_hint
from backend.database.models import Base

logger = logging.getLogger("alembic.env")
config = context.config
target_metadata = Base.metadata
_PLACEHOLDER_URL = ""


def _database_url() -> str:
    configured = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured:
        return configured
    return str(get_settings().database_url or "").strip() or "sqlite:///./data/testpilot.db"


def _ensure_sqlite_parent(url: str) -> None:
    if not url.startswith("sqlite:///") or url.endswith(":memory:"):
        return
    raw_path = url[len("sqlite:///"):].split("?", 1)[0]
    path = Path(raw_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)


def _bootstrap_legacy(connection: Connection, url: str) -> None:
    tables = set(inspect(connection).get_table_names())
    if "alembic_version" in tables:
        versions = connection.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        if not versions and "tasks" in tables:
            raise RuntimeError(
                "database migration state is inconsistent: tasks table exists but alembic_version is empty; "
                "restore from backup or inspect with `alembic current` before retrying"
            )
        return
    if "tasks" not in tables:
        return
    logger.info(legacy_backup_hint(tables))
    if connection.in_transaction():
        connection.commit()
    with connection.begin():
        applied = adopt_legacy_schema(connection)
        head = ScriptDirectory.from_config(config).get_current_head()
        if not head:
            raise RuntimeError("no Alembic head revision found; cannot stamp legacy database")
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS alembic_version "
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )
        connection.execute(text("DELETE FROM alembic_version"))
        connection.execute(text("INSERT INTO alembic_version (version_num) VALUES (:head)"), {"head": head})
    logger.info("legacy database adopted and stamped at revision %s; alterations=%s", head, applied)
    _ = url


def run_migrations_offline() -> None:
    url = _database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _database_url()
    _ensure_sqlite_parent(url)
    connectable = create_engine(url, poolclass=pool.NullPool, future=True)
    try:
        with connectable.connect() as connection:
            _bootstrap_legacy(connection, url)
            # Discovery SELECTs autobegin a SQLAlchemy transaction; close it so
            # Alembic owns (and commits) the migration transaction/version row.
            if connection.in_transaction():
                connection.commit()
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                render_as_batch=url.startswith("sqlite"),
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()