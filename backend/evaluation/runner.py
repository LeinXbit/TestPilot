"""Golden-dataset evaluation runner.

Each scenario runs the real TestPilot workflow end-to-end against a configured target,
then computes deterministic quality/cost metrics from persisted artifacts.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import PROJECT_ROOT, Settings, get_settings
from backend.evaluation.dataset import DatasetError, get_scenario, load_dataset, load_requirement_text
from backend.evaluation.metrics import aggregate_metrics, compute_scenario_metrics, evaluate_thresholds
from backend.database.session import init_db
from backend.evaluation.store import EvaluationStore
from backend.graph.runner import run_task
from backend.llm import resolve_model
from backend.schemas.task import TaskCreate
from backend.services.business import get_business_analysis
from backend.services.tasks import (
    create_task,
    get_task,
    list_cases,
    list_requirements,
    list_results,
)


class EvaluationError(RuntimeError):
    """Raised when an evaluation cannot be prepared (bad dataset or configuration)."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _duration_ms(task: dict[str, Any]) -> float:
    start = _parse_iso(task.get("created_at"))
    end = _parse_iso(task.get("finished_at") or task.get("updated_at"))
    if start is None or end is None:
        return 0.0
    return max(0.0, (end - start).total_seconds() * 1000.0)


def prompt_bundle_metadata(prompt_dir: str | Path | None = None) -> dict[str, Any]:
    """Hash every prompt template so evaluation results are comparable across prompt changes."""
    root = Path(prompt_dir) if prompt_dir else PROJECT_ROOT / "backend" / "agents" / "prompts"
    hasher = hashlib.sha256()
    prompts: list[dict[str, Any]] = []
    if root.exists():
        for path in sorted(root.glob("*.md")):
            raw = path.read_bytes()
            hasher.update(path.name.encode("utf-8") + b"\0" + raw + b"\0")
            match = re.match(r"^(?P<name>.+)_v(?P<version>\d+)$", path.stem)
            prompts.append(
                {
                    "name": match.group("name") if match else path.stem,
                    "version": int(match.group("version")) if match else None,
                    "file": path.name,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
    return {"prompt_bundle_hash": hasher.hexdigest(), "prompts": prompts}


def _model_metadata(settings: Settings, model_override: str | None) -> dict[str, Any]:
    try:
        resolved = resolve_model("test_design", settings, model_override).public()
        return {
            "name": resolved.get("model") or settings.model_name,
            "provider": resolved.get("provider") or settings.effective_llm_mode,
            "profile": resolved.get("profile") or "",
            "source": resolved.get("source") or "global",
            "mode": settings.effective_llm_mode,
            "model_override": model_override or None,
            "configured": bool(resolved.get("configured")),
        }
    except Exception as exc:  # noqa: BLE001 - metadata must never break evaluation
        return {
            "name": settings.model_name,
            "provider": settings.effective_llm_mode,
            "profile": "",
            "source": "global",
            "mode": settings.effective_llm_mode,
            "model_override": model_override or None,
            "configured": False,
            "error": str(exc)[:200],
        }


def _read_design_audit(settings: Settings, task_id: str) -> dict[str, Any] | None:
    path = Path(settings.runs_dir) / task_id / "design_audit.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _defect_summary(defects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for defect in defects:
        evidence = defect.get("evidence") or {}
        summary.append(
            {
                "case_key": defect.get("case_key"),
                "category": defect.get("category"),
                "severity": defect.get("severity"),
                "title": defect.get("title"),
                "confidence": defect.get("confidence"),
                "expected": evidence.get("expected"),
                "actual": evidence.get("actual"),
                "request": evidence.get("request"),
                "response": evidence.get("response"),
                "expected_status": evidence.get("expected_status"),
                "response_status": evidence.get("response_status"),
            }
        )
    return summary


def run_scenario(
    dataset: dict[str, Any],
    scenario: dict[str, Any],
    requirement_text: str,
    *,
    base_url: str,
    model_override: str | None,
    evaluation_id: str,
    settings: Settings,
    input_cost_per_1k: float,
    output_cost_per_1k: float,
    currency: str,
) -> dict[str, Any]:
    """Execute the real workflow for one scenario and score its artifacts."""
    sid = str(scenario["id"])
    title = f"[eval:{evaluation_id}] {dataset['id']}/{sid}"[:200]
    task = create_task(
        TaskCreate(
            title=title,
            requirement_text=requirement_text,
            target_key=str(dataset["target_key"]),
            target_base_url=base_url,
            auto_approve=True,
            model_override=model_override,
        ),
        settings,
    )
    task_id = str(task["id"])
    run_task(task_id, settings=settings)
    task_detail = get_task(task_id) or {}
    cases = list_cases(task_id)
    results = list_results(task_id)
    requirements = list_requirements(task_id)
    audit = _read_design_audit(settings, task_id)
    business: dict[str, Any] | None = None
    try:
        loaded_business = get_business_analysis(task_id, settings)
        if loaded_business.get("available"):
            business = loaded_business
    except Exception:  # noqa: BLE001 - missing business analysis must not abort scoring
        business = None
    metrics = compute_scenario_metrics(
        cases=cases,
        executions=results.get("executions") or [],
        defects=results.get("defects") or [],
        requirements=requirements,
        audit=audit,
        expected_defects=scenario.get("expected_defects") or [],
        business=business,
        expected_business=dataset.get("expected_business") or {},
        expected_requirement_specs=dataset.get("expected_requirement_specs") or [],
        token_in=int(task_detail.get("token_in") or 0),
        token_out=int(task_detail.get("token_out") or 0),
        duration_ms=_duration_ms(task_detail),
        input_cost_per_1k=input_cost_per_1k,
        output_cost_per_1k=output_cost_per_1k,
        currency=currency,
    )
    thresholds = {**(dataset.get("thresholds") or {}), **(scenario.get("thresholds") or {})}
    checks = evaluate_thresholds(metrics, thresholds, scope=f"scenario:{sid}")
    return {
        "id": sid,
        "name": str(scenario.get("name") or sid),
        "base_url": base_url,
        "bug_mode": bool(scenario.get("bug_mode")),
        "task_id": task_id,
        "task_status": task_detail.get("status"),
        "task_error": task_detail.get("error"),
        "audit": {
            "raw_count": metrics["raw_cases"],
            "valid_count": metrics["valid_cases"],
            "rejected_count": metrics["rejected_cases"],
            "audit_file_available": audit is not None,
        },
        "trace": {
            "trace_id": task_detail.get("trace_id"),
            "trace_provider": task_detail.get("trace_provider"),
        },
        "thresholds": thresholds,
        "checks": checks,
        "passed": all(c["passed"] for c in checks) and task_detail.get("status") == "completed",
        "metrics": metrics,
        "reported_defects": _defect_summary(results.get("defects") or []),
        "cases_summary": [
            {
                "case_key": c.get("case_key"),
                "title": c.get("title"),
                "requirement_ids": c.get("requirement_ids"),
                "method": (c.get("request") or {}).get("method"),
                "path": (c.get("request") or {}).get("path"),
                "expected_status": (c.get("expected") or {}).get("status_code"),
            }
            for c in cases
        ],
    }


def _failed_scenario(
    scenario: dict[str, Any],
    dataset: dict[str, Any],
    base_url: str,
    exc: Exception,
) -> dict[str, Any]:
    sid = str(scenario.get("id"))
    metrics = compute_scenario_metrics(
        cases=[],
        executions=[],
        defects=[],
        requirements=[],
        audit=None,
        expected_defects=scenario.get("expected_defects") or [],
        business=None,
        expected_business=dataset.get("expected_business") or {},
        expected_requirement_specs=dataset.get("expected_requirement_specs") or [],
    )
    thresholds = {**(dataset.get("thresholds") or {}), **(scenario.get("thresholds") or {})}
    checks = evaluate_thresholds(metrics, thresholds, scope=f"scenario:{sid}")
    return {
        "id": sid,
        "name": str(scenario.get("name") or sid),
        "base_url": base_url,
        "bug_mode": bool(scenario.get("bug_mode")),
        "task_id": None,
        "task_status": "failed",
        "task_error": f"{type(exc).__name__}: {exc}"[:500],
        "audit": {"raw_count": 0, "valid_count": 0, "rejected_count": 0, "audit_file_available": False},
        "trace": {"trace_id": None, "trace_provider": None},
        "thresholds": thresholds,
        "checks": checks,
        "passed": False,
        "metrics": metrics,
        "reported_defects": [],
        "cases_summary": [],
    }


def run_evaluation(
    dataset_id: str,
    *,
    settings: Settings | None = None,
    scenario_ids: list[str] | None = None,
    base_url_overrides: dict[str, str] | None = None,
    model_override: str | None = None,
    label: str = "",
    input_cost_per_1k: float = 0.0,
    output_cost_per_1k: float = 0.0,
    currency: str = "USD",
    save: bool = True,
    dataset_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run a full golden-dataset evaluation and optionally persist it under runs/evaluations."""
    settings = settings or get_settings()
    # CLI/standalone callers do not go through FastAPI lifespan; make sure schema + dirs exist.
    settings.ensure_dirs()
    init_db()
    dataset = load_dataset(dataset_id, dataset_dir=dataset_dir)
    requirement_text, requirement_sha = load_requirement_text(dataset, verify_hash=True)
    if dataset.get("requirement_sha256") and requirement_sha != str(dataset.get("requirement_sha256")):
        raise EvaluationError("requirement snapshot hash mismatch")

    scenario_specs = dataset.get("scenarios") or []
    if scenario_ids:
        wanted = [str(s).strip() for s in scenario_ids if str(s).strip()]
        scenario_specs = [get_scenario(dataset, sid) for sid in wanted]
    if not scenario_specs:
        raise EvaluationError("no scenarios selected")

    overrides = {str(k): str(v).rstrip("/") for k, v in (base_url_overrides or {}).items() if v}
    generated = datetime.now(timezone.utc)
    evaluation_id = f"eval-{generated.strftime('%Y%m%d-%H%M%S')}-{dataset['id']}-{uuid.uuid4().hex[:6]}"
    generated_at = generated.isoformat(timespec="seconds").replace("+00:00", "Z")

    scenarios_out: list[dict[str, Any]] = []
    for scenario in scenario_specs:
        sid = str(scenario["id"])
        base_url = (overrides.get(sid) or str(scenario.get("base_url") or "")).rstrip("/")
        if not base_url:
            scenarios_out.append(
                _failed_scenario(scenario, dataset, "", EvaluationError(f"scenario '{sid}' has no base_url"))
            )
            continue
        try:
            scenarios_out.append(
                run_scenario(
                    dataset,
                    scenario,
                    requirement_text,
                    base_url=base_url,
                    model_override=model_override,
                    evaluation_id=evaluation_id,
                    settings=settings,
                    input_cost_per_1k=input_cost_per_1k,
                    output_cost_per_1k=output_cost_per_1k,
                    currency=currency,
                )
            )
        except Exception as exc:  # noqa: BLE001 - record scenario failure instead of losing the run
            scenarios_out.append(_failed_scenario(scenario, dataset, base_url, exc))

    aggregate = aggregate_metrics([s["metrics"] for s in scenarios_out])
    global_thresholds = dict(dataset.get("thresholds") or {})
    aggregate_checks = evaluate_thresholds(aggregate, global_thresholds, scope="aggregate")
    scenario_checks = [check for s in scenarios_out for check in s["checks"]]
    all_checks = [*scenario_checks, *aggregate_checks]
    passed = all(bool(c.get("passed")) for c in all_checks) and all(bool(s.get("passed")) for s in scenarios_out)

    result: dict[str, Any] = {
        "evaluation_id": evaluation_id,
        "label": (label or "").strip(),
        "generated_at": generated_at,
        "system_version": settings.app_version,
        "dataset": {
            "id": dataset["id"],
            "version": str(dataset.get("version") or ""),
            "name": str(dataset.get("name") or dataset["id"]),
            "target_key": str(dataset["target_key"]),
            "requirement_file": str(dataset["requirement_file"]),
            "requirement_sha256": requirement_sha,
            "expected_requirements": list(dataset.get("expected_requirements") or []),
        },
        "model": _model_metadata(settings, model_override),
        "prompts": prompt_bundle_metadata(),
        "cost_pricing": {
            "input_cost_per_1k": float(input_cost_per_1k or 0.0),
            "output_cost_per_1k": float(output_cost_per_1k or 0.0),
            "currency": currency.upper(),
        },
        "thresholds": global_thresholds,
        "aggregate_checks": aggregate_checks,
        "checks": all_checks,
        "failed_checks": [c for c in all_checks if not c.get("passed")],
        "passed": passed,
        "metrics": aggregate,
        "scenarios": scenarios_out,
    }
    if save:
        EvaluationStore(settings).save(result)
    return result


def load_evaluation_result(identifier: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """Load a saved evaluation by id or path."""
    settings = settings or get_settings()
    return EvaluationStore(settings).load(identifier)


def compare_evaluations(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Compare two evaluation results; test-case counts are allowed to differ."""
    from backend.evaluation.metrics import compare_metrics

    comparison = compare_metrics(old.get("metrics") or {}, new.get("metrics") or {})
    old_scenarios = {str(s.get("id")): s for s in old.get("scenarios") or []}
    new_scenarios = {str(s.get("id")): s for s in new.get("scenarios") or []}
    scenario_comparison: dict[str, Any] = {}
    for sid in sorted(set(old_scenarios) | set(new_scenarios)):
        old_s = old_scenarios.get(sid)
        new_s = new_scenarios.get(sid)
        if old_s and new_s:
            item = compare_metrics(old_s.get("metrics") or {}, new_s.get("metrics") or {})
            item["old_task_id"] = old_s.get("task_id")
            item["new_task_id"] = new_s.get("task_id")
            item["old_passed"] = old_s.get("passed")
            item["new_passed"] = new_s.get("passed")
            scenario_comparison[sid] = item
        else:
            scenario_comparison[sid] = {
                "only_in": "old" if old_s else "new",
                "old_passed": old_s.get("passed") if old_s else None,
                "new_passed": new_s.get("passed") if new_s else None,
            }
    return {
        "old": {
            "evaluation_id": old.get("evaluation_id"),
            "generated_at": old.get("generated_at"),
            "label": old.get("label"),
            "passed": old.get("passed"),
            "model": old.get("model"),
            "dataset": old.get("dataset"),
        },
        "new": {
            "evaluation_id": new.get("evaluation_id"),
            "generated_at": new.get("generated_at"),
            "label": new.get("label"),
            "passed": new.get("passed"),
            "model": new.get("model"),
            "dataset": new.get("dataset"),
        },
        "cases_total": {
            "old": (old.get("metrics") or {}).get("cases_total"),
            "new": (new.get("metrics") or {}).get("cases_total"),
            "note": "Test case counts may differ between runs; compare rates, recall, false positives and cost.",
        },
        "metrics": comparison["metrics"],
        "improved": comparison["improved"],
        "regressions": comparison["regressions"],
        "scenarios": scenario_comparison,
    }