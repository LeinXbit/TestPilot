"""Generic pytest harness executed in a subprocess for each test suite.

It is copied to ``runs/{task_id}/test_generated_suite.py`` by the runner and configured via env:
  TESTPILOT_SUITE          path to resolved suite JSON
  TESTPILOT_BASE_URL       target base URL
  TESTPILOT_RESULTS        path to JSONL observations written by this harness
  TESTPILOT_REQUEST_TIMEOUT per-request timeout seconds
  TESTPILOT_PROJECT_ROOT   project root (to import the shared assertion evaluator)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = os.environ.get("TESTPILOT_PROJECT_ROOT")
if PROJECT_ROOT and PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.executor.assertions import evaluate_assertions  # noqa: E402

SUITE_PATH = Path(os.environ["TESTPILOT_SUITE"])
RESULTS_PATH = Path(os.environ["TESTPILOT_RESULTS"])
BASE_URL = os.environ["TESTPILOT_BASE_URL"]
REQUEST_TIMEOUT = float(os.environ.get("TESTPILOT_REQUEST_TIMEOUT", "5"))
EXCERPT_LIMIT = 1000

CASES = json.loads(SUITE_PATH.read_text(encoding="utf-8")) if SUITE_PATH.exists() else []


def _record(record: dict) -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _fail(record: dict, message: str) -> None:
    record["status"] = "failed" if record["status"] != "error" else "error"
    record["assertion_message"] = message
    _record(record)
    pytest.fail(message, pytrace=False)


def _run_case(case: dict) -> None:
    key = case["case_key"]
    request = case["request"]
    expected = case["expected"]
    record = {
        "case_key": key,
        "status": "error",
        "http_status": None,
        "duration_ms": 0.0,
        "response_excerpt": "",
        "assertion_message": None,
    }
    started = time.perf_counter()
    try:
        with httpx.Client(base_url=BASE_URL, timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
            response = client.request(
                request["method"],
                request["path"],
                headers=request.get("headers") or {},
                params=request.get("params"),
                json=request.get("json"),
            )
    except httpx.TimeoutException as exc:
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        _fail(record, f"ENV_NETWORK: request timed out: {exc}")
        return
    except httpx.HTTPError as exc:
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        _fail(record, f"ENV_NETWORK: {exc}")
        return

    record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
    record["http_status"] = response.status_code
    record["response_excerpt"] = response.text[:EXCERPT_LIMIT]
    record["status"] = "failed"

    expected_status = expected["status_code"]
    if response.status_code != expected_status:
        _fail(record, f"Expected status {expected_status}, got {response.status_code}. Body: {response.text[:300]}")
        return

    assertions = expected.get("json_assertions") or []
    if assertions:
        try:
            payload = response.json()
        except ValueError:
            _fail(record, f"Response is not valid JSON: {response.text[:300]}")
            return
        message = evaluate_assertions(payload, assertions)
        if message:
            _fail(record, message)
            return

    record["status"] = "passed"
    _record(record)


@pytest.mark.parametrize("case", CASES, ids=[c["case_key"] for c in CASES])
def test_api_case(case: dict) -> None:
    _run_case(case)