from __future__ import annotations

from pathlib import Path

from backend.agents import offline
from backend.agents.validation import validate_cases
from backend.executor.fixtures import allowed_placeholder_keys
from backend.executor.runner import run_suite
from backend.schemas.test_case import TestCase as CaseSchema


def _acceptance_analysis():
    text = Path("sample_docs/acceptance_mock_shop.md").read_text(encoding="utf-8")
    return offline._acceptance_requirement_response(text)


def _acceptance_cases():
    return offline.test_design_response({"requirements": _acceptance_analysis(), "knowledge_chunks": []})["test_cases"]


def test_validator_rejects_success_case_without_json_assertions():
    base = _acceptance_cases()[5]
    invalid = dict(base)
    invalid["case_key"] = "TC-INVALID-NO-ASSERT"
    invalid["expected"] = {"status_code": 200, "json_assertions": []}
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(invalid)],
        allowed_placeholder_keys(),
        knowledge_keys=set(),
        requirement_ids={"REQ-004"},
    )
    assert valid == []
    assert len(rejected) == 1
    assert any("deterministic json_assertion" in reason for reason in rejected[0]["reasons"])


def test_acceptance_fixture_expanded_suite_is_valid_and_covers_seven_rules():
    analysis = _acceptance_analysis()
    requirement_ids = {item["id"] for item in analysis["requirements"]}
    assert len(requirement_ids) == 10
    cases = _acceptance_cases()
    assert len(cases) == 18
    valid, rejected = validate_cases(
        [CaseSchema.model_validate(c) for c in cases],
        allowed_placeholder_keys(),
        knowledge_keys=set(),
        requirement_ids=requirement_ids,
    )
    assert not rejected, rejected
    assert len(valid) == 18
    covered = {rid for c in valid for rid in c["requirement_ids"]}
    assert {"REQ-001", "REQ-002", "REQ-003", "REQ-004", "REQ-005", "REQ-006", "REQ-007"} <= covered
    assert {"NFR-001", "NFR-002", "NFR-003"} <= covered
    assert all(c["preconditions"] for c in valid)


def test_acceptance_fixture_normal_mode_has_zero_false_positives(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    cases = _acceptance_cases()
    results = run_suite("acceptance-normal", cases, mock_server, settings=isolated_env)
    assert len(results) == 18
    failures = [(r.case_key, r.status, r.http_status, r.assertion_message) for r in results if r.status != "passed"]
    assert not failures, failures
    assert all(r.request_state == "response_received" for r in results)
    assert all(not r.result_unknown for r in results)
    by_key = {r.case_key: r for r in results}
    for key in ("TC-A02", "TC-A04", "TC-A10"):
        assert by_key[key].idempotency_key.startswith("tp-")


def test_acceptance_fixture_bug_mode_exposes_all_five_seeded_defects(isolated_env, mock_server, monkeypatch):
    monkeypatch.setenv("MOCK_BUG_MODE", "1")
    cases = _acceptance_cases()
    results = run_suite("acceptance-bug", cases, mock_server, settings=isolated_env)
    failed = {r.case_key for r in results if r.status != "passed"}
    assert failed == {"TC-A05", "TC-A07", "TC-A08", "TC-A09", "TC-A11", "TC-A16"}, [
        (r.case_key, r.status, r.http_status, r.assertion_message) for r in results
    ]
    by_key = {r.case_key: r for r in results}
    assert by_key["TC-A07"].http_status == 200  # BUG-01
    assert by_key["TC-A11"].http_status == 200  # BUG-02
    assert by_key["TC-A08"].http_status == 200  # BUG-03
    assert by_key["TC-A05"].http_status == 201  # BUG-04
    assert by_key["TC-A16"].http_status == 200  # BUG-05