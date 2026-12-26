"""Forward-compatible schema adoption for databases created before Alembic.

The first Alembic baseline revision creates the schema from scratch.  Existing
installations already have tables (and user data) but no ``alembic_version``
table; this helper adds any columns/indexes introduced by newer models, keeps
the existing rows, and then env.py stamps the database at the baseline/head.
Future schema changes must be written as explicit Alembic revisions.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

from backend.database.models import Base

# Older releases used these defaults when adding columns with ALTER TABLE.
_LEGACY_DEFAULTS: dict[str, dict[str, str]] = {
    "tasks": {"target_key": "'mock_shop'"},
    "executions": {"request_excerpt": "''"},
    "test_cases": {"review_json": "'{}'"},
}


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _column_ddl(connection: Connection, table_name: str, column: Any) -> str:
    type_sql = column.type.compile(dialect=connection.dialect)
    parts = [_quote(column.name), type_sql]
    if not column.nullable:
        parts.append("NOT NULL")
    default = _LEGACY_DEFAULTS.get(table_name, {}).get(column.name)
    if default is None and not column.nullable:
        type_name = type(column.type).__name__.upper()
        if "BOOL" in type_name:
            default = "0"
        elif any(token in type_name for token in ("INT", "FLOAT", "NUMERIC", "DECIMAL")):
            default = "0"
        elif any(token in type_name for token in ("DATE", "TIME")):
            # SQLite forbids non-constant defaults (CURRENT_TIMESTAMP) in ALTER TABLE ADD COLUMN.
            default = "'1970-01-01 00:00:00'"
        elif "JSON" in type_name:
            default = "'{}'"
        else:
            default = "''"
    if default is not None:
        parts.append(f"DEFAULT {default}")
    return " ".join(parts)


def adopt_legacy_schema(connection: Connection) -> list[str]:
    """Bring a pre-Alembic database to the latest model shape (idempotent).

    Returns the list of alterations applied for diagnostics/tests.
    """
    applied: list[str] = []
    existing_tables = set(inspect(connection).get_table_names())
    # 1. Create tables that did not exist in the old installation at all.
    Base.metadata.create_all(bind=connection, checkfirst=True)

    # 2. Add columns introduced after the old schema was created.
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        current = {col["name"] for col in inspect(connection).get_columns(table.name)}
        for column in table.columns:
            if column.name in current:
                continue
            ddl = _column_ddl(connection, table.name, column)
            connection.execute(text(f"ALTER TABLE {_quote(table.name)} ADD COLUMN {ddl}"))
            applied.append(f"{table.name}.{column.name}")

    # 3. Backfill the active-job unique key while keeping the newest active row.
    if "background_jobs" in existing_tables:
        rows = connection.execute(
            text(
                "SELECT id, task_id FROM background_jobs "
                "WHERE status IN ('queued','running') ORDER BY task_id, created_at DESC, attempt DESC"
            )
        ).fetchall()
        seen: set[str] = set()
        for job_id, task_id in rows:
            if task_id in seen:
                connection.execute(
                    text(
                        "UPDATE background_jobs SET active_key = NULL, status = 'interrupted', "
                        "error = '旧的重复活动任务在升级时被标记为中断', finished_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {"id": job_id},
                )
                applied.append(f"background_jobs.duplicate_interrupted:{job_id}")
            else:
                seen.add(task_id)
                connection.execute(
                    text("UPDATE background_jobs SET active_key = :task_id WHERE id = :id"),
                    {"task_id": task_id, "id": job_id},
                )

    # 4. Create any missing indexes (including the partial unique active_key index).
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            try:
                index.create(bind=connection, checkfirst=True)
            except Exception:  # noqa: BLE001 - index may already exist with a different name
                applied.append(f"index_skipped:{index.name}")
    return applied


def legacy_backup_hint(table_names: set[str]) -> str:
    """Human-readable diagnostics for operators upgrading old databases."""
    if not table_names:
        return "empty database; Alembic will create the baseline schema"
    if "tasks" in table_names:
        return "pre-Alembic TestPilot database detected; adopting legacy schema before stamping Alembic head"
    return f"existing database with tables={sorted(table_names)}; running Alembic migrations"