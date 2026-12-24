"""Deterministic test execution: cases -> resolved suite -> pytest subprocess -> results."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.executor.fixtures import FixtureError, build_placeholder_map
from backend.executor.suite_builder import build_suite
from backend.schemas.result import ExecutionResult

HARNESS_SOURCE = Path(__file__).resolve().parent / "pytest_harness.py"


def _error_results(cases: list[dict[str, Any]], message: str) -> list[ExecutionResult]:
    return [
        ExecutionResult(case_key=case["case_key"], status="error", assertion_message=message)
        for case in cases
    ]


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
            message = failure.attrib.get("message") or (failure.text or "").strip()[:500]
        elif error is not None:
            status = "error"
            message = error.attrib.get("message") or (error.text or "").strip()[:500]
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
            observations[record["case_key"]] = record
    return observations


def _host_allowed(target_base_url: str, settings: Settings, target_key: str | None = None) -> bool:
    from backend.services.targets import is_host_allowed

    return is_host_allowed(target_base_url, settings, target_key)


def run_suite(
    task_id: str,
    cases: list[dict[str, Any]],
    target_base_url: str,
    settings: Settings | None = None,
    target_key: str = "mock_shop",
) -> list[ExecutionResult]:
    settings = settings or get_settings()
    if not cases:
        return []
    if not _host_allowed(target_base_url, settings, target_key):
        return _error_results(cases, f"ENV_TARGET_NOT_ALLOWED: {target_base_url} 不在允许的主机白名单中")

    settings.ensure_dirs()
    run_dir = Path(settings.runs_dir) / task_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for name in ("suite.json", "observations.jsonl", "junit.xml", "pytest.log", "test_generated_suite.py"):
        target = run_dir / name
        if target.exists():
            target.unlink()

    try:
        from backend.targets import get_adapter

        adapter = get_adapter(target_key, settings)
        placeholder_map = adapter.prepare_fixtures(target_base_url, settings)
        suite = build_suite(cases, placeholder_map, default_headers=adapter.default_headers(settings))
    except Exception as exc:  # noqa: BLE001
        return _error_results(cases, f"ENV_PREPARE: {exc}")

    suite_path = run_dir / "suite.json"
    results_path = run_dir / "observations.jsonl"
    junit_path = run_dir / "junit.xml"
    harness_path = run_dir / "test_generated_suite.py"
    suite_path.write_text(json.dumps(suite, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copyfile(HARNESS_SOURCE, harness_path)

    env = os.environ.copy()
    env.update(
        {
            "TESTPILOT_SUITE": str(suite_path),
            "TESTPILOT_BASE_URL": target_base_url.rstrip("/"),
            "TESTPILOT_RESULTS": str(results_path),
            "TESTPILOT_REQUEST_TIMEOUT": str(settings.request_timeout_s),
            "TESTPILOT_PROJECT_ROOT": str(PROJECT_ROOT),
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
    timed_out = False
    try:
        completed = subprocess.run(
            command,
            cwd=str(run_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.suite_timeout_s,
        )
        (run_dir / "pytest.log").write_text((completed.stdout or "") + "\n" + (completed.stderr or ""), encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        log = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        (run_dir / "pytest.log").write_text(log + f"\n[runner] suite timed out after {settings.suite_timeout_s}s", encoding="utf-8")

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
                    response_excerpt=obs.get("response_excerpt") or "",
                    assertion_message=obs.get("assertion_message"),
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
            message = (
                f"ENV_TIMEOUT: suite exceeded {settings.suite_timeout_s}s"
                if timed_out
                else "ENV_ERROR: no execution result recorded for this case"
            )
            results.append(ExecutionResult(case_key=key, status="error", assertion_message=message))
    return results