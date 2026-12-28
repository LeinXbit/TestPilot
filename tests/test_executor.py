from __future__ import annotations

from backend.agents import offline
from backend.executor.runner import run_suite


def test_run_suite_normal_mode_all_passed(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    cases = offline.test_design_response({})["test_cases"]
    results = run_suite("exec-normal", cases, mock_server, settings=isolated_env)
    assert len(results) == len(cases) == 11
    failures = [(r.case_key, r.status, r.http_status, r.assertion_message) for r in results if r.status != "passed"]
    assert not failures, failures
    assert all(r.http_status is not None for r in results)
    assert all(r.duration_ms >= 0 for r in results)


def test_run_suite_bug_mode_surfaces_seeded_defect_failures(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    cases = offline.test_design_response({})["test_cases"]
    results = run_suite("exec-bug", cases, mock_server, settings=isolated_env)
    by_key = {r.case_key: r for r in results}
    failed = {r.case_key for r in results if r.status == "failed"}
    assert failed == {"TC-004", "TC-006", "TC-009", "TC-011"}, [(r.case_key, r.status, r.http_status, r.assertion_message) for r in results]
    assert by_key["TC-004"].http_status == 200
    assert "Expected status 403" in (by_key["TC-004"].assertion_message or "")
    assert by_key["TC-006"].http_status == 200
    assert "Expected status 409" in (by_key["TC-006"].assertion_message or "")
    assert all(r.status == "passed" for r in results if r.case_key not in failed)


def test_run_suite_disallowed_target_returns_errors(isolated_env):
    cases = offline.test_design_response({})["test_cases"]
    results = run_suite("exec-blocked", cases, "http://evil.example.com", settings=isolated_env)
    assert len(results) == len(cases)
    assert all(r.status == "error" and "ENV_TARGET_NOT_ALLOWED" in (r.assertion_message or "") for r in results)


def test_run_suite_unreachable_target_returns_env_error(isolated_env, monkeypatch):
    monkeypatch.setenv("MOCK_API_BASE_URL", "http://127.0.0.1:9")
    cases = offline.test_design_response({})["test_cases"][:2]
    # build settings from fresh cache so the new mock url is picked up
    from backend.config import get_settings, reset_settings_cache

    reset_settings_cache()
    settings = get_settings()
    results = run_suite("exec-unreachable", cases, "http://127.0.0.1:9", settings=settings)
    assert all(r.status == "error" and "ENV_PREPARE" in (r.assertion_message or "") for r in results)