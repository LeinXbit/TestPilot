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
from backend.security.redaction import redact_payload, redact_secrets  # noqa: E402

SUITE_PATH = Path(os.environ["TESTPILOT_SUITE"])
RESULTS_PATH = Path(os.environ["TESTPILOT_RESULTS"])
BASE_URL = os.environ["TESTPILOT_BASE_URL"]
REQUEST_TIMEOUT = float(os.environ.get("TESTPILOT_REQUEST_TIMEOUT", "5"))
RESET_URL = os.environ.get("TESTPILOT_RESET_URL", "").strip()
EXCERPT_LIMIT = 2000
REQUEST_EXCERPT_LIMIT = 2400
SENSITIVE_HEADERS = {"authorization", "x-token", "api-key", "x-api-key", "cookie", "set-cookie"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
MAX_NOT_SENT_ATTEMPTS = 2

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


def _redact_headers(headers: dict) -> dict:
    redacted = {}
    for key, value in (headers or {}).items():
        text = str(value)
        if str(key).lower() in SENSITIVE_HEADERS:
            if text.startswith("{{"):
                redacted[key] = text  # unresolved placeholder name is not a secret
            else:
                scheme = text.split(" ", 1)[0] if " " in text and text.split(" ", 1)[0].lower() in {"bearer", "basic"} else ""
                redacted[key] = f"{scheme} ***" if scheme else "***"
        else:
            redacted[key] = redact_secrets(text)
    return redacted


def _redact_response(text: str) -> str:
    """Persist response excerpts without credentials even when JSON fields echo tokens."""
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return redact_secrets(text)[:EXCERPT_LIMIT]
    return json.dumps(redact_payload(parsed), ensure_ascii=False, default=str)[:EXCERPT_LIMIT]


def _request_excerpt(request: dict) -> str:
    safe_params = redact_payload(request.get("params"))
    safe_json = redact_payload(request.get("json"))
    # Embedded raw JSON strings (rare) also pass through pattern redaction.
    if isinstance(safe_params, str):
        safe_params = redact_secrets(safe_params)
    if isinstance(safe_json, str):
        safe_json = redact_secrets(safe_json)
    payload = {
        "method": request.get("method"),
        "path": redact_secrets(str(request.get("path") or "")),
        "headers": _redact_headers(request.get("headers") or {}),
        "params": safe_params,
        "json": safe_json,
    }
    return redact_secrets(json.dumps(payload, ensure_ascii=False, default=str))[:REQUEST_EXCERPT_LIMIT]


def _run_case(case: dict) -> None:
    key = case["case_key"]
    request = case["request"]
    expected = case["expected"]
    method = str(request.get("method") or "GET").upper()
    headers = request.get("headers") or {}
    idempotency_key = next((str(v) for k, v in headers.items() if str(k).lower() == "idempotency-key"), "")
    record = {
        "case_key": key,
        "status": "error",
        "http_status": None,
        "duration_ms": 0.0,
        "attempt": 1,
        "request_state": "not_sent",
        "result_unknown": False,
        "idempotency_key": idempotency_key,
        "request_excerpt": _request_excerpt(request),
        "response_excerpt": "",
        "assertion_message": None,
    }
    started = time.perf_counter()
    response = None
    try:
        with httpx.Client(
            base_url=BASE_URL,
            timeout=REQUEST_TIMEOUT,
            follow_redirects=False,
            transport=httpx.HTTPTransport(retries=0),
        ) as client:
            if RESET_URL:
                reset_response = client.post(RESET_URL)
                if reset_response.status_code >= 400:
                    record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
                    _fail(record, f"ENV_RESET: target reset {RESET_URL} returned HTTP {reset_response.status_code}")
                    return
            request_started = time.perf_counter()
            for attempt in range(1, MAX_NOT_SENT_ATTEMPTS + 1):
                record["attempt"] = attempt
                try:
                    response = client.request(
                        method,
                        request["path"],
                        headers=headers,
                        params=request.get("params"),
                        json=request.get("json"),
                    )
                    record["request_state"] = "response_received"
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
                    # Connection was never established: the server definitively did not receive
                    # this request, so one bounded retry is safe even for write methods.
                    record["request_state"] = "not_sent"
                    record["result_unknown"] = False
                    if attempt < MAX_NOT_SENT_ATTEMPTS:
                        time.sleep(0.1)
                        continue
                    record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                    _fail(record, f"ENV_NETWORK: request not sent after {attempt} attempts: {exc}")
                    return
                except httpx.TimeoutException as exc:
                    # The request may already have reached the target. Never replay a write
                    # automatically when its outcome is unknown.
                    record["request_state"] = "unknown"
                    is_write = method in WRITE_METHODS
                    record["result_unknown"] = is_write
                    record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                    prefix = "REQUEST_STATE_UNKNOWN" if is_write else "ENV_NETWORK"
                    suffix = "; write request was sent but response was not received; automatic replay disabled, reconcile target state manually" if is_write else ""
                    _fail(record, f"{prefix}: request timed out after send: {exc}{suffix}")
                    return
                except httpx.HTTPError as exc:
                    record["request_state"] = "unknown"
                    is_write = method in WRITE_METHODS
                    record["result_unknown"] = is_write
                    record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                    prefix = "REQUEST_STATE_UNKNOWN" if is_write else "ENV_NETWORK"
                    suffix = "; write request may have been sent; automatic replay disabled, reconcile target state manually" if is_write else ""
                    _fail(record, f"{prefix}: {exc}{suffix}")
                    return
    except httpx.HTTPError as exc:
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        record["request_state"] = "not_sent"
        _fail(record, f"ENV_NETWORK: request setup failed before send: {exc}")
        return

    record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
    record["http_status"] = response.status_code
    record["response_excerpt"] = _redact_response(response.text)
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

    max_duration_ms = expected.get("max_duration_ms")
    if max_duration_ms is not None and record["duration_ms"] > float(max_duration_ms):
        _fail(record, f"PERFORMANCE_ASSERTION: duration {record['duration_ms']}ms exceeded max_duration_ms {max_duration_ms}ms")
        return

    record["status"] = "passed"
    _record(record)


@pytest.mark.parametrize("case", CASES, ids=[c["case_key"] for c in CASES])
def test_api_case(case: dict) -> None:
    _run_case(case)