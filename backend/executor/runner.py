"""Deterministic test execution: cases -> resolved suite -> pytest subprocess -> results."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.executor.fixtures import FixtureError, build_placeholder_map
from backend.executor.request_builder import RequestBuildError
from backend.executor.suite_builder import build_suite
from backend.schemas.result import ExecutionResult
from backend.security.redaction import is_sensitive_key, redact_payload, redact_secrets

HARNESS_SOURCE = Path(__file__).resolve().parent / "pytest_harness.py"


def _error_results(cases: list[dict[str, Any]], message: str) -> list[ExecutionResult]:
    safe_message = redact_secrets(str(message))
    return [
        ExecutionResult(
            case_key=case["case_key"],
            status="error",
            assertion_message=safe_message,
        )
        for case in cases
    ]


def _sanitize_text(text: str) -> str:
    return redact_secrets(str(text or ""))


def _sanitize_file(path: Path) -> None:
    """Best-effort redaction for subprocess artifacts such as pytest.log / junit.xml."""
    try:
        if not path.exists():
            return
        raw = path.read_text(encoding="utf-8", errors="replace")
        safe = redact_secrets(raw)
        if safe != raw:
            path.write_text(safe, encoding="utf-8")
    except OSError:
        return


def _sanitize_observation(record: dict[str, Any]) -> dict[str, Any]:
    """Defense-in-depth redaction before observations reach DB/report/API layers."""
    cleaned: dict[str, Any] = {}
    for key, value in dict(record or {}).items():
        if key == "request_excerpt" or key == "response_excerpt":
            cleaned[key] = redact_secrets(str(value or ""))
        elif key == "assertion_message":
            cleaned[key] = redact_secrets(str(value)) if value is not None else None
        elif key == "steps" and isinstance(value, list):
            cleaned[key] = [_sanitize_observation(item) for item in value if isinstance(item, dict)]
        else:
            cleaned[key] = redact_payload(value)
    return cleaned


def _harness_env(extra: dict[str, str]) -> dict[str, str]:
    """Keep subprocess env minimal; never forward provider/admin/database credentials."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not is_sensitive_key(key) and key.upper() not in {"DATABASE_URL", "ADMIN_TOKEN_FILE"}
    }
    env.update(extra)
    return env


def _terminate_process(proc: subprocess.Popen[Any], *, grace_s: float = 2.0) -> None:
    """Terminate the pytest subprocess (and its group when supported)."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            if proc.poll() is None:
                proc.kill()
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()
            try:
                proc.wait(timeout=grace_s)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
    except Exception:  # noqa: BLE001 - best-effort process cleanup
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        pass


def _request_summary(case: dict[str, Any]) -> str:
    request = case.get("request") or {}
    if case.get("steps"):
        return json.dumps(
            {
                "steps": [
                    {
                        "step_id": step.get("step_id"),
                        "method": (step.get("request") or {}).get("method"),
                        "path": (step.get("request") or {}).get("path"),
                    }
                    for step in (case.get("steps") or [])
                ]
            },
            ensure_ascii=False,
            default=str,
        )[:1200]
    return json.dumps(
        {
            "method": request.get("method"),
            "path": request.get("path"),
            "path_params": request.get("path_params"),
            "json": request.get("json"),
        },
        ensure_ascii=False,
        default=str,
    )[:1200]


def _parse_junit(path: Path) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return results
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return results
    for testcase in root.iter("testcase"):
        name = testcase.attrib.get("name", "")
        if "[" in name and name.endswith("]"):
            case_key = name[name.index("[") + 1:-1]
        else:
            case_key = name
        status = "passed"
        message = None
        failure = testcase.find("failure")
        error = testcase.find("error")
        if failure is not None:
            status = "failed"
            message = redact_secrets(failure.attrib.get("message") or (failure.text or "").strip()[:500])
        elif error is not None:
            status = "error"
            message = redact_secrets(error.attrib.get("message") or (error.text or "").strip()[:500])
        results[case_key] = {"status": status, "message": message}
    return results


def _parse_observations(path: Path) -> dict[str, dict[str, Any]]:
    observations: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return observations
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "case_key" in record:
            observations[record["case_key"]] = _sanitize_observation(record)
    return observations


def _host_allowed(target_base_url: str, settings: Settings, target_key: str | None = None) -> bool:
    """Compatibility helper: allowlisted host or authorized configured target scope."""
    from backend.services.target_access import is_target_allowed

    return is_target_allowed(target_base_url, settings, target_key)


def _resolve_execution_adapter(target_key: str, target_base_url: str, settings: Settings):
    """Re-check authorization/scope immediately before any outbound request."""
    from backend.services.target_access import TargetAccessError, resolve_execution_adapter

    try:
        return resolve_execution_adapter(target_key, target_base_url, settings), None
    except (TargetAccessError, ValueError) as exc:
        return None, f"ENV_TARGET_NOT_ALLOWED: {exc}"


def run_suite(
    task_id: str,
    cases: list[dict[str, Any]],
    target_base_url: str,
    settings: Settings | None = None,
    target_key: str = "mock_shop",
    cancel_check: Callable[[], bool] | None = None,
) -> list[ExecutionResult]:
    settings = settings or get_settings()
    if not cases:
        return []
    original_cases = list(cases)
    resolved, access_error = _resolve_execution_adapter(target_key, target_base_url, settings)
    if resolved is None:
        return _error_results(cases, access_error or "ENV_TARGET_NOT_ALLOWED")

    settings.ensure_dirs()
    run_dir = Path(settings.runs_dir) / task_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for name in ("suite.json", "observations.jsonl", "junit.xml", "pytest.log", "test_generated_suite.py"):
        target = run_dir / name
        if target.exists():
            target.unlink()

    adapter, target_base_url = resolved
    try:
        placeholder_map = adapter.prepare_fixtures(target_base_url, settings)
    except Exception as exc:  # noqa: BLE001
        return _error_results(cases, f"ENV_PREPARE: {exc}")

    # Execution-side safety and deterministic request construction. Cases that fail
    # here are never sent over the network; other valid cases still execute.
    blocked_results: list[ExecutionResult] = []
    runnable_cases: list[dict[str, Any]] = []
    for case in cases:
        step_requests = [step.get("request") or {} for step in (case.get("steps") or [])]
        requests_to_check = step_requests or [case.get("request") or {}]
        allowed_fn = getattr(adapter, "allows_request", None)
        blocked: tuple[str, str] | None = None
        if callable(allowed_fn):
            for request in requests_to_check:
                method = str(request.get("method") or "GET").upper()
                path = str(request.get("path") or "")
                if not allowed_fn(method, path, settings):
                    blocked = (method, path)
                    break
        if blocked:
            blocked_results.append(
                ExecutionResult(
                    case_key=case["case_key"],
                    status="error",
                    request_excerpt=_request_summary(case),
                    assertion_message=f"EXECUTOR_WRITE_BLOCKED: {blocked[0]} {blocked[1]} 被目标只读策略拒绝",
                )
            )
            continue
        runnable_cases.append(case)

    build_errors: list[dict[str, Any]] = []
    idempotency_header_fn = getattr(adapter, "idempotency_header", None)
    idempotency_header = idempotency_header_fn(settings) if callable(idempotency_header_fn) else None
    suite = build_suite(
        cases=runnable_cases,
        placeholder_map=placeholder_map,
        default_headers=adapter.default_headers(settings),
        errors=build_errors,
        idempotency_header=idempotency_header,
        idempotency_scope=task_id,
    )
    if build_errors:
        error_by_key = {item["case_key"]: item["error"] for item in build_errors}
        for case in runnable_cases:
            if case["case_key"] in error_by_key:
                blocked_results.append(
                    ExecutionResult(
                        case_key=case["case_key"],
                        status="error",
                        request_excerpt=_request_summary(case),
                        assertion_message=f"EXECUTOR_REQUEST_BUILD: {error_by_key[case['case_key']]}",
                    )
                )
        runnable_cases = [case for case in runnable_cases if case["case_key"] not in error_by_key]
    if not runnable_cases:
        return blocked_results
    cases = runnable_cases

    results_path = run_dir / "observations.jsonl"
    junit_path = run_dir / "junit.xml"
    harness_path = run_dir / "test_generated_suite.py"
    shutil.copyfile(HARNESS_SOURCE, harness_path)

    # Resolved suites contain live credentials. Keep them in a private temp dir
    # (never under runs/{task_id}) and remove them immediately after the run.
    suite_dir = Path(tempfile.mkdtemp(prefix="testpilot-suite-"))
    suite_path = suite_dir / "suite.json"
    timed_out = False
    cancelled = False
    try:
        suite_path.write_text(json.dumps(suite, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(suite_path, 0o600)
            os.chmod(suite_dir, 0o700)
        except OSError:
            pass
        env = _harness_env(
            {
                "TESTPILOT_SUITE": str(suite_path),
                "TESTPILOT_BASE_URL": target_base_url.rstrip("/"),
                "TESTPILOT_RESULTS": str(results_path),
                "TESTPILOT_REQUEST_TIMEOUT": str(settings.request_timeout_s),
                "TESTPILOT_PROJECT_ROOT": str(PROJECT_ROOT),
                "TESTPILOT_RESET_URL": adapter.reset_before_case_url(settings) or "",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        command = [
            sys.executable,
            "-m",
            "pytest",
            str(harness_path),
            "-q",
            "--tb=short",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit_path}",
        ]
        log_path = run_dir / "pytest.log"
        if cancel_check and cancel_check():
            cancelled = True
            log_path.write_text("[runner] suite cancelled before execution\n", encoding="utf-8")
        else:
            with log_path.open("w", encoding="utf-8") as log_handle:
                popen_kwargs: dict[str, Any] = {
                    "cwd": str(run_dir),
                    "env": env,
                    "stdout": log_handle,
                    "stderr": subprocess.STDOUT,
                }
                if os.name == "nt":
                    popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                else:
                    popen_kwargs["start_new_session"] = True
                proc = subprocess.Popen(command, **popen_kwargs)
                deadline = time.monotonic() + float(settings.suite_timeout_s)
                while proc.poll() is None:
                    # Cancellation/timeout is polled here so an in-flight suite is
                    # actually stopped instead of continuing until all cases finish.
                    if cancel_check and cancel_check():
                        cancelled = True
                        _terminate_process(proc)
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        _terminate_process(proc)
                        break
                    time.sleep(0.1)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _terminate_process(proc)
                if cancelled:
                    log_handle.write("\n[runner] suite cancelled by user/timeout; subprocess terminated\n")
                elif timed_out:
                    log_handle.write(f"\n[runner] suite timed out after {settings.suite_timeout_s}s; subprocess terminated\n")
        _sanitize_file(log_path)
        _sanitize_file(junit_path)
    except OSError as exc:
        return _error_results(cases, f"ENV_EXECUTOR: failed to start suite: {exc}")
    finally:
        shutil.rmtree(suite_dir, ignore_errors=True)

    observations = _parse_observations(results_path)
    junit = _parse_junit(junit_path)

    results: list[ExecutionResult] = []
    for case in cases:
        key = case["case_key"]
        obs = observations.get(key)
        jun = junit.get(key)
        if obs:
            results.append(
                ExecutionResult(
                    case_key=key,
                    status=obs.get("status", "error"),
                    http_status=obs.get("http_status"),
                    duration_ms=float(obs.get("duration_ms") or 0.0),
                    attempt=int(obs.get("attempt") or 1),
                    request_state=obs.get("request_state") or "not_sent",
                    result_unknown=bool(obs.get("result_unknown")),
                    idempotency_key=str(obs.get("idempotency_key") or ""),
                    request_excerpt=obs.get("request_excerpt") or "",
                    response_excerpt=obs.get("response_excerpt") or "",
                    assertion_message=obs.get("assertion_message"),
                    steps=obs.get("steps") or [],
                )
            )
        elif jun:
            results.append(
                ExecutionResult(
                    case_key=key,
                    status=jun["status"],
                    assertion_message=jun.get("message"),
                )
            )
        else:
            if cancelled:
                message = "EXECUTOR_CANCELLED: suite interrupted before completion"
            elif timed_out:
                message = f"ENV_TIMEOUT: suite exceeded {settings.suite_timeout_s}s"
            else:
                message = "ENV_ERROR: no execution result recorded for this case"
            method = str((case.get("request") or {}).get("method") or "GET").upper()
            unknown = bool((timed_out or cancelled) and method in {"POST", "PUT", "PATCH", "DELETE"})
            if unknown and cancelled:
                message += "; write request state unknown, reconcile target state manually before rerun"
            results.append(
                ExecutionResult(
                    case_key=key,
                    status="error",
                    request_state="unknown" if unknown else "not_sent",
                    result_unknown=unknown,
                    assertion_message=message,
                )
            )
    combined = blocked_results + results
    order = {case["case_key"]: index for index, case in enumerate(original_cases)}
    return sorted(combined, key=lambda item: order.get(item.case_key, 10**6))