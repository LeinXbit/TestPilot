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
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

PROJECT_ROOT = os.environ.get("TESTPILOT_PROJECT_ROOT")
if PROJECT_ROOT and PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.executor.assertions import evaluate_assertions, get_json_path  # noqa: E402
from backend.executor.request_builder import render_path  # noqa: E402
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
_STEP_REF_RE = re.compile(r"\{\{steps\.([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_]*)\}\}")
_STEP_REF_FULL_RE = re.compile(r"^\{\{steps\.([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_]*)\}\}$")

CASES = json.loads(SUITE_PATH.read_text(encoding="utf-8")) if SUITE_PATH.exists() else []


def _record(record: dict) -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _fail(record: dict, message: str) -> None:
    record["status"] = "failed" if record["status"] != "error" else "error"
    safe_message = redact_secrets(str(message))
    record["assertion_message"] = safe_message
    _record(record)
    pytest.fail(safe_message, pytrace=False)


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
    safe_form = redact_payload(request.get("form"))
    # Embedded raw JSON strings (rare) also pass through pattern redaction.
    if isinstance(safe_params, str):
        safe_params = redact_secrets(safe_params)
    if isinstance(safe_json, str):
        safe_json = redact_secrets(safe_json)
    if isinstance(safe_form, str):
        safe_form = redact_secrets(safe_form)
    payload = {
        "method": request.get("method"),
        "path": redact_secrets(str(request.get("path") or "")),
        "headers": _redact_headers(request.get("headers") or {}),
        "cookies": _redact_headers(request.get("cookies") or {}),
        "params": safe_params,
        "json": safe_json,
        "form": safe_form,
    }
    return redact_secrets(json.dumps(payload, ensure_ascii=False, default=str))[:REQUEST_EXCERPT_LIMIT]


def _send_request(
    client: httpx.Client,
    method: str,
    path: str,
    headers: dict,
    params: Any,
    json_body: Any,
    record: dict,
    reset_url: str = "",
    form_body: dict | None = None,
    cookies: dict | None = None,
) -> tuple[httpx.Response | None, str | None]:
    """Send one HTTP request with bounded retry only when it was definitively not sent."""
    try:
        if reset_url:
            reset_response = client.post(reset_url)
            if reset_response.status_code >= 400:
                elapsed_start = record.get("_case_elapsed_started")
                record["duration_ms"] = round((time.perf_counter() - float(elapsed_start)) * 1000, 2) if elapsed_start else 0.0
                return None, f"ENV_RESET: target reset {reset_url} returned HTTP {reset_response.status_code}"
        request_started = time.perf_counter()
        for attempt in range(1, MAX_NOT_SENT_ATTEMPTS + 1):
            record["attempt"] = attempt
            try:
                content_type = next(
                    (str(v).lower() for k, v in (headers or {}).items() if str(k).lower() == "content-type"),
                    "",
                )
                extra: dict[str, Any] = {"cookies": cookies or None}
                if form_body is not None:
                    if "multipart/form-data" in content_type:
                        # Text fields only; binary file uploads are outside the deterministic MVP scope.
                        extra["files"] = {str(k): (None, "" if v is None else str(v)) for k, v in form_body.items()}
                    else:
                        extra["data"] = form_body
                else:
                    extra["json"] = json_body
                response = client.request(
                    method,
                    path,
                    headers=headers,
                    params=params,
                    **extra,
                )
                record["request_state"] = "response_received"
                record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                record["http_status"] = response.status_code
                record["response_excerpt"] = _redact_response(response.text)
                return response, None
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
                # Connection was never established: the server definitively did not receive
                # this request, so one bounded retry is safe even for write methods.
                record["request_state"] = "not_sent"
                record["result_unknown"] = False
                if attempt < MAX_NOT_SENT_ATTEMPTS:
                    time.sleep(0.1)
                    continue
                record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                return None, f"ENV_NETWORK: request not sent after {attempt} attempts: {exc}"
            except httpx.TimeoutException as exc:
                # The request may already have reached the target. Never replay a write
                # automatically when its outcome is unknown.
                record["request_state"] = "unknown"
                is_write = method in WRITE_METHODS
                record["result_unknown"] = is_write
                record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                prefix = "REQUEST_STATE_UNKNOWN" if is_write else "ENV_NETWORK"
                suffix = "; write request was sent but response was not received; automatic replay disabled, reconcile target state manually" if is_write else ""
                return None, f"{prefix}: request timed out after send: {exc}{suffix}"
            except httpx.HTTPError as exc:
                record["request_state"] = "unknown"
                is_write = method in WRITE_METHODS
                record["result_unknown"] = is_write
                record["duration_ms"] = round((time.perf_counter() - request_started) * 1000, 2)
                prefix = "REQUEST_STATE_UNKNOWN" if is_write else "ENV_NETWORK"
                suffix = "; write request may have been sent; automatic replay disabled, reconcile target state manually" if is_write else ""
                return None, f"{prefix}: {exc}{suffix}"
    except httpx.HTTPError as exc:
        record["request_state"] = "not_sent"
        return None, f"ENV_NETWORK: request setup failed before send: {exc}"
    return None, "ENV_NETWORK: unknown request failure"


def _new_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        timeout=REQUEST_TIMEOUT,
        follow_redirects=False,
        transport=httpx.HTTPTransport(retries=0),
    )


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
    try:
        with _new_client() as client:
            record["_case_elapsed_started"] = started
            response, error = _send_request(
                client,
                method,
                request["path"],
                headers,
                request.get("params"),
                request.get("json"),
                record,
                reset_url=RESET_URL,
                form_body=request.get("form"),
                cookies=request.get("cookies"),
            )
            record.pop("_case_elapsed_started", None)
            if response is None:
                _fail(record, error or "ENV_NETWORK: request failed")
                return
    except httpx.HTTPError as exc:
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        record["request_state"] = "not_sent"
        _fail(record, f"ENV_NETWORK: request setup failed before send: {exc}")
        return

    record["status"] = "failed"

    expected_status = expected["status_code"]
    if response.status_code != expected_status:
        _fail(record, f"Expected status {expected_status}, got {response.status_code}. Body: {_redact_response(response.text)[:300]}")
        return

    assertions = expected.get("json_assertions") or []
    if assertions:
        try:
            payload = response.json()
        except ValueError:
            _fail(record, f"Response is not valid JSON: {_redact_response(response.text)[:300]}")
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


# --------------------------------------------------------------------------- multi-step execution
def _step_dependencies(steps: list[dict]) -> dict[str, list[str]]:
    deps: dict[str, list[str]] = {}
    for index, step in enumerate(steps):
        sid = str(step.get("step_id") or "")
        raw = step.get("depends_on")
        if raw is None:
            dep_list = [str(steps[index - 1].get("step_id") or "")] if index > 0 else []
        elif isinstance(raw, str):
            dep_list = [raw]
        else:
            dep_list = [str(item) for item in raw]
        deps[sid] = [dep for dep in dep_list if dep]
    return deps


def _topological_steps(steps: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
    deps = _step_dependencies(steps)
    order_index = {str(step.get("step_id") or ""): index for index, step in enumerate(steps)}
    by_id = {str(step.get("step_id") or ""): step for step in steps}
    remaining = {sid: {dep for dep in dep_list if dep in by_id} for sid, dep_list in deps.items()}
    ordered: list[dict] = []
    while remaining:
        ready = sorted((sid for sid, dep_set in remaining.items() if not dep_set), key=lambda sid: order_index[sid])
        if not ready:
            raise ValueError("circular step dependency detected at execution time")
        sid = ready[0]
        ordered.append(by_id[sid])
        remaining.pop(sid)
        for dep_set in remaining.values():
            dep_set.discard(sid)
    return ordered, deps


def _substitute_step_values(value: Any, scope: dict[str, dict[str, Any]]) -> Any:
    if isinstance(value, str):
        full = _STEP_REF_FULL_RE.fullmatch(value.strip())
        if full:
            step_id, var_name = full.group(1), full.group(2)
            if step_id not in scope or var_name not in scope[step_id]:
                raise ValueError(f"undefined step variable {{{{steps.{step_id}.{var_name}}}}}")
            return scope[step_id][var_name]

        def _replace(match: re.Match) -> str:
            step_id, var_name = match.group(1), match.group(2)
            if step_id not in scope or var_name not in scope[step_id]:
                raise ValueError(f"undefined step variable {{{{steps.{step_id}.{var_name}}}}}")
            return str(scope[step_id][var_name])

        return _STEP_REF_RE.sub(_replace, value)
    if isinstance(value, dict):
        return {key: _substitute_step_values(item, scope) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute_step_values(item, scope) for item in value]
    return value


def _aggregate_steps(case_record: dict, ordered_records: list[dict]) -> None:
    case_record["steps"] = ordered_records
    case_record["duration_ms"] = round(sum(float(item.get("duration_ms") or 0.0) for item in ordered_records), 2)
    failed = next((item for item in ordered_records if item.get("status") == "failed"), None)
    errored = next((item for item in ordered_records if item.get("status") == "error"), None)
    if failed is not None or errored is not None:
        primary = failed or errored
        case_record["status"] = "failed" if failed is not None else "error"
        prefix = "STEP"
        message = redact_secrets(str(primary.get("assertion_message") or ""))
        case_record["assertion_message"] = f"{prefix} {primary.get('step_id')}: {message}"
        case_record["http_status"] = primary.get("http_status")
        case_record["attempt"] = primary.get("attempt") or 1
        case_record["request_state"] = primary.get("request_state") or "not_sent"
        case_record["result_unknown"] = bool(primary.get("result_unknown"))
        case_record["idempotency_key"] = primary.get("idempotency_key") or ""
        case_record["request_excerpt"] = primary.get("request_excerpt") or ""
        case_record["response_excerpt"] = primary.get("response_excerpt") or ""
        return
    if any(item.get("status") != "passed" for item in ordered_records):
        case_record["status"] = "error"
        case_record["assertion_message"] = "STEP_DEPENDENCY_FAILED: one or more steps were skipped"
        return
    last = ordered_records[-1] if ordered_records else {}
    case_record["status"] = "passed"
    case_record["assertion_message"] = None
    case_record["http_status"] = last.get("http_status")
    case_record["attempt"] = last.get("attempt") or 1
    case_record["request_state"] = last.get("request_state") or "not_sent"
    case_record["result_unknown"] = bool(last.get("result_unknown"))
    case_record["idempotency_key"] = last.get("idempotency_key") or ""
    case_record["request_excerpt"] = last.get("request_excerpt") or ""
    case_record["response_excerpt"] = last.get("response_excerpt") or ""


def _run_step_case(case: dict) -> None:
    key = case["case_key"]
    steps = case.get("steps") or []
    case_record = {
        "case_key": key,
        "status": "error",
        "http_status": None,
        "duration_ms": 0.0,
        "attempt": 1,
        "request_state": "not_sent",
        "result_unknown": False,
        "idempotency_key": "",
        "request_excerpt": "",
        "response_excerpt": "",
        "assertion_message": None,
        "steps": [],
    }
    try:
        ordered, deps = _topological_steps(steps)
    except ValueError as exc:
        case_record["status"] = "error"
        case_record["assertion_message"] = f"STEP_DEPENDENCY_ERROR: {exc}"
        _record(case_record)
        pytest.fail(case_record["assertion_message"], pytrace=False)
        return

    scope: dict[str, dict[str, Any]] = {}
    step_records: dict[str, dict] = {}
    ordered_records: list[dict] = []
    session_cookies: dict[str, str] = {}
    reset_done = False
    for step in ordered:
        sid = str(step.get("step_id") or "")
        deps_for_step = deps.get(sid, [])
        step_record = {
            "step_id": sid,
            "title": str(step.get("title") or sid),
            "status": "error",
            "depends_on": deps_for_step,
            "http_status": None,
            "duration_ms": 0.0,
            "attempt": 1,
            "request_state": "not_sent",
            "result_unknown": False,
            "idempotency_key": "",
            "request_excerpt": _request_excerpt(step.get("request") or {}),
            "response_excerpt": "",
            "assertion_message": None,
            "extracted_variables": [],
        }
        step_records[sid] = step_record
        ordered_records.append(step_record)

        blocked_dep = next((dep for dep in deps_for_step if step_records.get(dep, {}).get("status") != "passed"), None)
        if blocked_dep is not None:
            dep_status = step_records.get(blocked_dep, {}).get("status", "missing")
            step_record["status"] = "skipped"
            step_record["request_state"] = "not_sent"
            step_record["assertion_message"] = (
                f"STEP_DEPENDENCY_FAILED: dependency {blocked_dep!r} ended with {dep_status}; step not executed"
            )
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        try:
            resolved_request = _substitute_step_values(step.get("request") or {}, scope)
            resolved_expected = _substitute_step_values(step.get("expected") or {}, scope)
            method = str(resolved_request.get("method") or "GET").upper()
            path = render_path(
                str(resolved_request.get("path") or "/"),
                resolved_request.get("path_params") or {},
                case_key=f"{key}/{sid}",
            )
            headers = resolved_request.get("headers") or {}
            step_record["idempotency_key"] = next(
                (str(v) for k, v in headers.items() if str(k).lower() == "idempotency-key"), ""
            )
            planned_request = {**resolved_request, "path": path}
            step_record["request_excerpt"] = _request_excerpt(planned_request)
        except Exception as exc:  # noqa: BLE001
            step_record["status"] = "error"
            step_record["assertion_message"] = f"STEP_VARIABLE_ERROR: {exc}"
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        try:
            merged_cookies = {**(resolved_request.get("cookies") or {}), **session_cookies}
            with _new_client() as client:
                response, error = _send_request(
                    client,
                    method,
                    path,
                    headers,
                    resolved_request.get("params"),
                    resolved_request.get("json"),
                    step_record,
                    reset_url=RESET_URL if not reset_done else "",
                    form_body=resolved_request.get("form"),
                    cookies=merged_cookies or None,
                )
                # Keep Set-Cookie values across steps of the same case so login/session
                # chains work, while each case still gets a fresh isolated client.
                session_cookies.update({str(k): str(v) for k, v in client.cookies.items()})
            reset_done = True
        except httpx.HTTPError as exc:
            response, error = None, f"ENV_NETWORK: request setup failed before send: {exc}"
            step_record["request_state"] = "not_sent"
        if response is None:
            step_record["status"] = "error"
            step_record["assertion_message"] = redact_secrets(error or "ENV_NETWORK: request failed")
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        expected_status = int(resolved_expected.get("status_code") or 0)
        if response.status_code != expected_status:
            step_record["status"] = "failed"
            step_record["assertion_message"] = (
                f"Expected status {expected_status}, got {response.status_code}. Body: {_redact_response(response.text)[:300]}"
            )
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        assertions = resolved_expected.get("json_assertions") or []
        extract_specs = step.get("extract") or []
        payload: Any = None
        payload_parsed = False
        payload_error = ""
        if assertions or extract_specs:
            try:
                payload = response.json()
                payload_parsed = True
            except ValueError:
                payload_error = f"Response is not valid JSON: {_redact_response(response.text)[:300]}"

        if payload_error:
            step_record["status"] = "failed"
            step_record["assertion_message"] = payload_error
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        if assertions:
            message = evaluate_assertions(payload, assertions)
            if message:
                step_record["status"] = "failed"
                step_record["assertion_message"] = redact_secrets(message)
                _aggregate_steps(case_record, ordered_records)
                _record(case_record)
                continue

        max_duration_ms = resolved_expected.get("max_duration_ms")
        if max_duration_ms is not None and float(step_record.get("duration_ms") or 0.0) > float(max_duration_ms):
            step_record["status"] = "failed"
            step_record["assertion_message"] = (
                f"PERFORMANCE_ASSERTION: duration {step_record['duration_ms']}ms exceeded max_duration_ms {max_duration_ms}ms"
            )
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        extracted: dict[str, Any] = {}
        extraction_error = ""
        for spec in extract_specs:
            name = str(spec.get("name") or "")
            extract_path = str(spec.get("path") or "")
            found, value = get_json_path(payload, extract_path) if payload_parsed else (False, None)
            if not found:
                extraction_error = f"step {sid}: extraction path {extract_path!r} not found for variable {name!r}"
                break
            extracted[name] = value
        if extraction_error:
            step_record["status"] = "error"
            step_record["assertion_message"] = f"STEP_EXTRACT_FAILED: {extraction_error}"
            _aggregate_steps(case_record, ordered_records)
            _record(case_record)
            continue

        scope[sid] = extracted
        step_record["extracted_variables"] = sorted(extracted.keys())
        step_record["status"] = "passed"
        _aggregate_steps(case_record, ordered_records)
        _record(case_record)

    _aggregate_steps(case_record, ordered_records)
    _record(case_record)
    if case_record["status"] != "passed":
        pytest.fail(redact_secrets(case_record.get("assertion_message") or "multi-step case failed"), pytrace=False)


@pytest.mark.parametrize("case", CASES, ids=[c["case_key"] for c in CASES])
def test_api_case(case: dict) -> None:
    if case.get("steps"):
        _run_step_case(case)
    else:
        _run_case(case)