"""Stage 3 tests: Alembic fresh install, legacy upgrade, data preservation and failure reporting."""
from __future__ import annotations

import sqlite3

import pytest

from backend.database.session import (
    DatabaseMigrationError,
    current_migration_revision,
    init_db,
    migrate_database,
    reset_engine,
)


@pytest.mark.parametrize("expected_rev", ["0006_reliability_metadata"])
def test_fresh_database_is_initialized_and_reports_revision(isolated_env, expected_rev):
    assert current_migration_revision() == expected_rev
    engine = sqlite3.connect(isolated_env.sqlite_path)
    try:
        tables = {row[0] for row in engine.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"tasks", "test_targets", "background_jobs", "alembic_version", "test_cases", "business_analyses"} <= tables
        indexes = {row[0] for row in engine.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "ux_background_jobs_active_key" in indexes
        case_cols = {row[1] for row in engine.execute("PRAGMA table_info(test_cases)")}
        assert "business_scenario_ids_json" in case_cols
        assert "steps_json" in case_cols
    finally:
        engine.close()


def test_legacy_pre_alembic_database_upgrades_without_data_loss(tmp_path):
    db_path = tmp_path / "legacy.db"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE tasks (
            id VARCHAR(36) PRIMARY KEY,
            title VARCHAR(200) NOT NULL,
            requirement_text TEXT NOT NULL,
            target_base_url VARCHAR(500) NOT NULL,
            auto_approve BOOLEAN NOT NULL,
            status VARCHAR(30) NOT NULL,
            token_in INTEGER NOT NULL,
            token_out INTEGER NOT NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        INSERT INTO tasks VALUES (
            'legacy-task-1', '旧任务', '旧需求：只能查看自己的订单', 'http://127.0.0.1:9999',
            0, 'running', 12, 34, '2026-01-01 00:00:00', '2026-01-01 00:00:00'
        );
        CREATE TABLE test_targets (
            id VARCHAR(36) PRIMARY KEY,
            name VARCHAR(160) NOT NULL,
            base_url VARCHAR(500) NOT NULL,
            authorized BOOLEAN NOT NULL
        );
        INSERT INTO test_targets VALUES ('legacy-target-1', '旧目标', 'http://127.0.0.1:9999', 1);
        CREATE TABLE background_jobs (
            id VARCHAR(36) PRIMARY KEY,
            task_id VARCHAR(36) NOT NULL,
            kind VARCHAR(40) NOT NULL,
            status VARCHAR(20) NOT NULL,
            payload_json JSON,
            result_json JSON,
            error TEXT,
            worker_pid INTEGER,
            cancel_requested BOOLEAN,
            cancel_reason VARCHAR(40),
            timeout_s INTEGER,
            attempt INTEGER,
            created_at DATETIME NOT NULL,
            started_at DATETIME,
            finished_at DATETIME,
            heartbeat_at DATETIME,
            updated_at DATETIME NOT NULL
        );
        INSERT INTO background_jobs VALUES (
            'legacy-job-1', 'legacy-task-1', 'design', 'running', '{}', '{}', '', 123,
            0, '', 1800, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00', NULL,
            '2026-01-01 00:00:00', '2026-01-01 00:00:00'
        );
        """
    )
    con.commit()
    con.close()

    url = "sqlite:///" + db_path.as_posix()
    try:
        reset_engine(url)
        init_db()
        assert current_migration_revision() == "0006_reliability_metadata"
        check = sqlite3.connect(db_path)
        try:
            task = check.execute(
                "SELECT title, requirement_text, status, token_in, target_key, trace_id FROM tasks WHERE id='legacy-task-1'"
            ).fetchone()
            assert task[:4] == ("旧任务", "旧需求：只能查看自己的订单", "running", 12)
            assert task[4] == "mock_shop"  # legacy default, preserved only for upgraded rows
            assert task[5] is None
            target = check.execute("SELECT name, adapter_type, authorized_scope_json FROM test_targets WHERE id='legacy-target-1'").fetchone()
            assert target[0] == "旧目标" and target[2] is None
            job = check.execute(
                "SELECT active_key, lease_owner, lease_expires_at FROM background_jobs WHERE id='legacy-job-1'"
            ).fetchone()
            assert job == ("legacy-task-1", None, None)
            assert check.execute("SELECT COUNT(*) FROM alembic_version WHERE version_num='0006_reliability_metadata'").fetchone()[0] == 1
            case_cols = {row[1] for row in check.execute("PRAGMA table_info(test_cases)")}
            exec_cols = {row[1] for row in check.execute("PRAGMA table_info(executions)")}
            biz_tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert "business_analyses" in biz_tables
            assert "preconditions_json" in case_cols
            assert "business_scenario_ids_json" in case_cols
            assert "steps_json" in case_cols
            defect_cols = {row[1] for row in check.execute("PRAGMA table_info(defects)")}
            task_cols = {row[1] for row in check.execute("PRAGMA table_info(tasks)")}
            assert {"fingerprint", "related_case_keys_json", "occurrence_count"} <= defect_cols
            assert {"approval_status", "approved_at"} <= task_cols
            assert {"attempt", "request_state", "result_unknown", "idempotency_key", "steps_json"} <= exec_cols
            task_cols = {row[1] for row in check.execute("PRAGMA table_info(tasks)")}
            defect_cols = {row[1] for row in check.execute("PRAGMA table_info(defects)")}
            assert {"approval_status", "approved_at"} <= task_cols
            assert {"fingerprint", "related_case_keys_json", "occurrence_count"} <= defect_cols
        finally:
            check.close()
        # Idempotent second startup must not re-adopt, fail or lose the legacy row.
        init_db()
        assert current_migration_revision() == "0006_reliability_metadata"
        check = sqlite3.connect(db_path)
        try:
            assert check.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
        finally:
            check.close()
    finally:
        reset_engine()


def test_migration_failure_is_reported_clearly(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")
    bad_url = "sqlite:///" + (blocker / "testpilot.db").as_posix()
    with pytest.raises(DatabaseMigrationError) as exc:
        migrate_database(bad_url)
    message = str(exc.value)
    assert "database migration failed" in message
    assert bad_url in message