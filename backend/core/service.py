"""Application core service facade shared by MCP tools (and available to REST/UI adapters).

The existing FastAPI routes remain thin adapters over the same services, LangGraph
workflow, database and executor.  This module adds the higher-level orchestration
needed by the plugin/MCP product surface without changing workflow semantics:
projects are task-backed test workspaces, generation and execution run in bounded
background workers, human approval is persisted and required before execution.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.agent_runtime import get_agent_client
from backend.agents.requirement import analyze_requirements as run_requirement_agent
from backend.config import Settings, get_settings
from backend.core.errors import (
    ApprovalRequired,
    ConfirmationRequired,
    CoreError,
    CoreValidationError,
    InvalidOperation,
    ProjectNotFound,
)
from backend.database.session import init_db
from backend.graph.runner import approve_task, run_task
from backend.graph.workflow import build_graph
from backend.rag.ingest import ensure_kb_indexed
from backend.schemas.requirement import RequirementAnalysis
from backend.schemas.task import TaskCreate
from backend.services import tasks as task_service
from backend.services.events import log_event, update_task
from backend.services.project_artifacts import (
    load_analysis_job,
    load_approval,
    load_cached_requirement_analysis,
    requirement_analysis_info,
    save_analysis_job,
    save_approval,
    save_requirement_analysis,
    utc_iso,
)
from backend.services.targets import inspect_target, is_host_allowed
from backend.targets import get_adapter

logger = logging.getLogger(__name__)

# In-process workers; their liveness lets status calls detect orphaned "running" jobs
# after a server restart without adding a separate job queue for the local MVP.
_LOCK = threading.RLock()
_ANALYSIS_THREADS: dict[str, threading.Thread] = {}
_DESIGN_THREADS: dict[str, threading.Thread] = {}
_RUN_THREADS: dict[str, threading.Thread] = {}


class ProjectCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, description="Short project/test-plan name")
    requirement_text: str = Field(min_length=1, max_length=200_000, description="Requirement document content inline (not a local file path)")
    target_key: str | None = Field(default=None, max_length=120, description="mock_shop, gin_vue_admin or configured tgt:<id>")
    target_id: str | None = Field(default=None, max_length=64, description="Authorized configured target id")
    base_url: str | None = Field(default=None, max_length=500, description="Base URL override on an allowed host")
    model_override: str | None = Field(default=None, max_length=160, description="Optional built-in LLM override, e.g. cloud:deepseek-chat")


# ------------------------------------------------------------------ helpers
def _require_project(project_id: str, settings: Settings) -> dict[str, Any]:
    if not project_id or not str(project_id).strip():
        raise CoreValidationError("project_id is required")
    task = task_service.get_task(str(project_id).strip())
    if task is None:
        raise ProjectNotFound(f"project {project_id} not found")
    return task


def _analysis_job_view(project_id: str, settings: Settings) -> dict[str, Any] | None:
    job = load_analysis_job(settings, project_id)
    if not job:
        return None
    if job.get("status") == "running":
        thread = _ANALYSIS_THREADS.get(project_id)
        if thread is None or not thread.is_alive():
            job = dict(job)
            job.update(
                status="failed",
                finished_at=utc_iso(),
                error="requirement analysis worker is no longer running (process restarted or crashed)",
            )
            save_analysis_job(settings, project_id, job)
    return job


def _analysis_running(project_id: str, settings: Settings) -> bool:
    job = _analysis_job_view(project_id, settings)
    return bool(job and job.get("status") == "running")


def _compact_task(task: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "title",
        "status",
        "current_node",
        "target_key",
        "target_id",
        "target_name",
        "target_base_url",
        "model_name",
        "model_override",
        "error",
        "report_path",
        "token_in",
        "token_out",
        "trace_id",
        "trace_provider",
        "created_at",
        "updated_at",
        "finished_at",
    )
    return {key: task.get(key) for key in keys}


def _approval_view(approval: dict[str, Any] | None) -> dict[str, Any]:
    if not approval:
        return {"recorded": False, "approved_count": 0, "approved_case_ids": [], "rejected_case_ids": []}
    return {
        "recorded": True,
        "approved_count": len(approval.get("approved_case_ids") or []),
        "approved_case_ids": approval.get("approved_case_ids") or [],
        "rejected_case_ids": approval.get("rejected_case_ids") or [],
        "source": approval.get("source"),
        "note": approval.get("note") or "",
        "approved_at": approval.get("approved_at"),
    }


def _phase(task: dict[str, Any], analysis_job: dict[str, Any] | None, analysis_info: dict[str, Any] | None, approval: dict[str, Any] | None) -> str:
    status = str(task.get("status") or "created")
    if status == "created":
        if analysis_job and analysis_job.get("status") == "running":
            return "analyzing_requirements"
        if analysis_job and analysis_job.get("status") == "failed" and not analysis_info:
            return "requirement_analysis_failed"
        if analysis_info:
            return "requirements_ready"
        return "draft"
    if status == "waiting_review":
        if approval and approval.get("approved_case_ids"):
            return "approved_awaiting_run"
        return "awaiting_approval"
    return status


def _next_actions(phase: str, task: dict[str, Any]) -> list[str]:
    if phase == "draft":
        return [
            "Call analyze_requirements(project_id) to extract requirements first, or call generate_test_cases(project_id) to run the full design workflow.",
            "Optional: call analyze_api_contract(project_id=...) to inspect target operations and readiness.",
        ]
    if phase == "analyzing_requirements":
        return ["Poll get_project_status(project_id) until requirement_analysis.job.status is completed or failed."]
    if phase == "requirement_analysis_failed":
        return ["Inspect requirement_analysis.job.error and retry analyze_requirements(project_id, refresh=true)."]
    if phase == "requirements_ready":
        return ["Call generate_test_cases(project_id)."]
    if phase == "running":
        return ["Poll get_project_status(project_id) until phase becomes awaiting_approval, completed or failed."]
    if phase == "awaiting_approval":
        return [
            "Call get_generated_cases(project_id), show the cases to the user and explain coverage/review findings.",
            "Only after explicit user approval call approve_test_cases(project_id, confirmed=true, case_keys=[...]) or approve_all=true.",
        ]
    if phase == "approved_awaiting_run":
        return ["Call run_api_tests(project_id)."]
    if phase == "completed":
        return ["Call get_test_report(project_id) to retrieve execution results, defects and the report."]
    if phase == "failed":
        return [
            f"Inspect task error: {str(task.get('error') or 'unknown error')[:300]}",
            "Fix requirement/target/environment and create a new project, or retry generate_test_cases(project_id) if design failed transiently.",
        ]
    return []


# -------------------------------------------------------------- project CRUD
def create_task(payload: TaskCreate, settings: Settings | None = None, *, source: str = "core") -> dict[str, Any]:
    """Shared project/task creation used by the MCP and REST entrypoints."""
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    supplied_base = (payload.target_base_url or "").strip().rstrip("/")
    if supplied_base:
        effective_key = payload.target_key or (f"tgt:{payload.target_id}" if payload.target_id else None)
        if not is_host_allowed(supplied_base, settings, target_key=effective_key):
            raise CoreValidationError(
                f"base_url host is not allowed for this integration: {supplied_base}. "
                "Use a configured built-in target, an authorized target_id, or an allowed local host."
            )
    try:
        task = task_service.create_task(payload, settings)
    except ValueError as exc:
        raise CoreValidationError(str(exc)) from exc
    try:
        log_event(
            task["id"],
            "core",
            "task_created",
            {"source": source, "target_key": task.get("target_key"), "auto_approve": bool(payload.auto_approve)},
        )
    except Exception:  # noqa: BLE001 - event logging is best-effort
        logger.debug("task_created event failed", exc_info=True)
    return {**task, "source": source}


def create_project(payload: ProjectCreateInput, settings: Settings | None = None, *, source: str = "mcp") -> dict[str, Any]:
    settings = settings or get_settings()
    task_payload = TaskCreate(
        title=payload.name.strip(),
        requirement_text=payload.requirement_text,
        target_key=(payload.target_key or "").strip() or None,
        target_id=(payload.target_id or "").strip() or None,
        target_base_url=(payload.base_url or "").strip() or None,
        model_override=(payload.model_override or "").strip() or None,
        auto_approve=False,
    )
    task = create_task(task_payload, settings, source=source)
    return {
        "status": "ok",
        "project_id": task["id"],
        "task_id": task["id"],
        "project": _compact_task(task),
        "approval_policy": "human approval is required before any execution; MCP tools never auto-approve",
        "next_actions": [
            "Optional: call analyze_api_contract(project_id=...) to inspect the target contract.",
            "Call analyze_requirements(project_id) or generate_test_cases(project_id).",
        ],
    }


def get_project_status(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = _require_project(project_id, settings)
    analysis_job = _analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    approval = load_approval(settings, project_id)
    phase = _phase(task, analysis_job, analysis_info, approval)
    requirements = task_service.list_requirements(project_id)
    report_path = task.get("report_path")
    return {
        "status": "ok",
        "project_id": project_id,
        "phase": phase,
        "task": _compact_task(task),
        "stats": task.get("stats") or {},
        "requirement_analysis": {
            "available": bool(analysis_info),
            **(analysis_info or {}),
            "job": analysis_job,
        },
        "requirements": requirements,
        "approval": _approval_view(approval),
        "cases_count": int((task.get("stats") or {}).get("cases_total") or 0),
        "report_ready": bool(report_path and Path(report_path).exists()),
        "next_actions": _next_actions(phase, task),
    }


# ---------------------------------------------------------- contract analysis
def analyze_contract(
    project_id: str | None = None,
    target_key: str | None = None,
    *,
    include_readiness: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    task: dict[str, Any] | None = None
    base_url = ""
    if project_id:
        task = _require_project(project_id, settings)
        target_key = str(task.get("target_key") or "mock_shop")
        base_url = str(task.get("target_base_url") or "")
    elif not target_key:
        raise CoreValidationError("provide project_id or target_key")
    key = str(target_key)
    try:
        adapter = get_adapter(key, settings)
        profile = adapter.profile(settings)
    except ValueError as exc:
        raise CoreValidationError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise CoreError(f"failed to analyze API contract for {key}: {exc}") from exc

    raw_endpoints = list(profile.get("endpoints") or [])
    operations = [
        {
            "method": str(ep.get("method") or "GET").upper(),
            "path": str(ep.get("path") or ""),
            "description": str(ep.get("description") or "")[:240],
            "auth": str(ep.get("auth") or "none"),
            "safe_mutating": bool(ep.get("safe_mutating")),
            "request_body": ep.get("request_body"),
            "success": str(ep.get("success") or "")[:240],
            "errors": list(ep.get("errors") or [])[:6],
        }
        for ep in raw_endpoints[:200]
    ]
    response: dict[str, Any] = {
        "status": "ok",
        "project_id": project_id,
        "target_key": key,
        "name": profile.get("name") or key,
        "description": str(profile.get("description") or "")[:500],
        "base_url": base_url or profile.get("default_base_url") or adapter.default_base_url,
        "auth": {"scheme": profile.get("auth_scheme"), "header": profile.get("auth_header")},
        "operation_count": len(raw_endpoints),
        "operations": operations,
        "fixtures": [
            {"placeholder": f.get("placeholder"), "meaning": f.get("meaning")}
            for f in (profile.get("fixtures") or [])[:80]
        ],
        "error_codes": list(profile.get("error_codes") or [])[:80],
        "discovery": profile.get("discovery") or {},
    }
    if include_readiness:
        try:
            readiness = inspect_target(key, settings)
            response["readiness"] = {
                "ready": readiness.get("ready"),
                "blocking_reasons": readiness.get("blocking_reasons") or [],
                "checks": [
                    {"id": c.get("id"), "status": c.get("status"), "detail": str(c.get("detail") or "")[:240], "blocking": c.get("blocking")}
                    for c in (readiness.get("checks") or [])
                ],
            }
        except Exception as exc:  # noqa: BLE001
            response["readiness"] = {"ready": False, "blocking_reasons": [f"readiness check failed: {exc}"], "checks": []}
    return response


# ------------------------------------------------------- requirement analysis
def _analysis_response(project_id: str, job: dict[str, Any], settings: Settings, *, cached: bool = False) -> dict[str, Any]:
    status = str(job.get("status") or "unknown")
    payload: dict[str, Any] = {
        "status": status,
        "project_id": project_id,
        "operation": "analyze_requirements",
        "cached": cached,
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "error": job.get("error"),
        "requirements_count": job.get("requirements_count"),
        "runtime": job.get("runtime"),
        "model": job.get("model"),
    }
    if status == "completed":
        payload["requirements"] = task_service.list_requirements(project_id)
        payload["summary"] = job.get("summary") or ""
        payload["next_actions"] = ["Call generate_test_cases(project_id)."]
    elif status == "running":
        payload["next_actions"] = ["Poll get_project_status(project_id) until requirement_analysis.job.status is completed or failed."]
    else:
        payload["next_actions"] = ["Inspect error, fix the requirement text or runtime configuration, then call analyze_requirements(project_id, refresh=true)."]
    return payload


def _run_requirement_analysis_worker(project_id: str, settings: Settings) -> None:
    started = time.perf_counter()
    llm = None
    try:
        settings.ensure_dirs()
        init_db()
        task = _require_project(project_id, settings)
        llm = get_agent_client("requirement", settings, task_id=project_id, model_override=task.get("model_override"))
        result = run_requirement_agent(llm, task["requirement_text"])
        analysis: RequirementAnalysis = result.data
        if not analysis.requirements:
            raise RuntimeError("Requirement Agent 未能从需求文档中抽取到可测需求")
        payload = analysis.model_dump()
        save_requirement_analysis(settings, project_id, task["requirement_text"], payload)
        task_service.replace_requirements(project_id, payload)
        runtime_info = llm.describe() if hasattr(llm, "describe") else {}
        job = load_analysis_job(settings, project_id) or {}
        job.update(
            status="completed",
            finished_at=utc_iso(),
            error=None,
            requirements_count=len(analysis.requirements),
            summary=analysis.summary[:500],
            runtime=runtime_info.get("type") or runtime_info.get("kind") or "",
            model=result.model,
            mode=result.mode,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        save_analysis_job(settings, project_id, job)
        try:
            log_event(
                project_id,
                "mcp",
                "analysis_completed",
                {"requirements": len(analysis.requirements), "runtime": job.get("runtime"), "model": result.model},
                round((time.perf_counter() - started) * 1000, 1),
            )
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        job = load_analysis_job(settings, project_id) or {}
        job.update(
            status="failed",
            finished_at=utc_iso(),
            error=f"{type(exc).__name__}: {exc}"[:1200],
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        save_analysis_job(settings, project_id, job)
        try:
            log_event(project_id, "mcp", "analysis_failed", {"error": str(exc)[:600]})
        except Exception:  # noqa: BLE001
            pass
    finally:
        if llm is not None and hasattr(llm, "close"):
            try:
                llm.close()
            except Exception:  # noqa: BLE001
                pass
        _ANALYSIS_THREADS.pop(project_id, None)


def analyze_requirements(project_id: str, *, refresh: bool = False, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        status = str(task.get("status") or "created")
        requirement_text = str(task.get("requirement_text") or "")
        if not requirement_text.strip():
            raise CoreValidationError("project requirement_text is empty")
        if status in {"waiting_review", "completed"}:
            raise InvalidOperation(
                f"project is already {status}; requirement analysis cannot be changed after test design. Create a new project for different requirements."
            )
        if status == "running":
            raise InvalidOperation("project workflow is running; wait until it finishes before running standalone requirement analysis")
        existing = load_cached_requirement_analysis(settings, project_id, requirement_text)
        job = _analysis_job_view(project_id, settings)
        if job and job.get("status") == "running":
            return _analysis_response(project_id, job, settings)
        if existing and not refresh:
            requirements = task_service.list_requirements(project_id)
            if not requirements:
                requirements = task_service.replace_requirements(project_id, existing)
            cached_job = {
                "status": "completed",
                "cached": True,
                "finished_at": (job or {}).get("finished_at"),
                "started_at": (job or {}).get("started_at"),
                "requirements_count": len(requirements),
                "summary": str(existing.get("summary") or "")[:500],
                "runtime": (job or {}).get("runtime"),
                "model": (job or {}).get("model"),
            }
            return _analysis_response(project_id, cached_job, settings, cached=True)
        job = {
            "status": "running",
            "started_at": utc_iso(),
            "finished_at": None,
            "error": None,
            "requirements_count": None,
            "runtime": None,
            "model": None,
        }
        save_analysis_job(settings, project_id, job)
        try:
            log_event(project_id, "mcp", "analysis_requested", {"refresh": bool(refresh), "source": "mcp"})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_run_requirement_analysis_worker,
            args=(project_id, settings),
            daemon=True,
            name=f"testpilot-analysis-{project_id[:8]}",
        )
        _ANALYSIS_THREADS[project_id] = thread
        thread.start()
        return _analysis_response(project_id, job, settings)


# ----------------------------------------------------------- test case design
def _design_worker(project_id: str, settings: Settings) -> None:
    try:
        result = run_task(project_id, resume=False, settings=settings)
        try:
            log_event(
                project_id,
                "mcp",
                "generation_finished",
                {"status": result.get("status"), "error": str(result.get("error") or "")[:500]},
            )
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        try:
            update_task(project_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:2000])
        except Exception:  # noqa: BLE001
            pass
    finally:
        _DESIGN_THREADS.pop(project_id, None)


def generate_test_cases(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        status = str(task.get("status") or "created")
        if _analysis_running(project_id, settings):
            raise InvalidOperation("requirement analysis is still running; poll get_project_status before generate_test_cases")
        if status == "running":
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "generate_test_cases",
                "message": "generation is already running",
                "next_actions": ["Poll get_project_status(project_id) until waiting_review, completed or failed."],
            }
        if status in {"waiting_review", "completed"}:
            return {
                "status": status,
                "project_id": project_id,
                "operation": "generate_test_cases",
                "message": "test cases are already generated for this project",
                "next_actions": _next_actions(_phase(task, load_analysis_job(settings, project_id), requirement_analysis_info(settings, project_id), load_approval(settings, project_id)), task),
            }
        try:
            ensure_kb_indexed(settings)
        except Exception:  # noqa: BLE001 - knowledge indexing failure should not block generation
            logger.debug("KB indexing warning", exc_info=True)
        update_task(project_id, status="running", error=None, current_node="load_context", finished_at=None)
        try:
            log_event(project_id, "mcp", "generation_requested", {"source": "mcp"})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_design_worker,
            args=(project_id, settings),
            daemon=True,
            name=f"testpilot-design-{project_id[:8]}",
        )
        _DESIGN_THREADS[project_id] = thread
        thread.start()
        return {
            "status": "running",
            "project_id": project_id,
            "operation": "generate_test_cases",
            "message": "design workflow started; it will pause at the human approval gate",
            "next_actions": [
                "Poll get_project_status(project_id) until phase=awaiting_approval (or failed).",
                "Then call get_generated_cases(project_id) and ask the user to approve before execution.",
            ],
        }


def get_generated_cases(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = _require_project(project_id, settings)
    cases = task_service.list_cases(project_id)
    review_event = task_service.latest_event(project_id, "review_result")
    review: dict[str, Any] = {}
    if review_event and isinstance(review_event.get("payload"), dict):
        payload = review_event["payload"]
        issues = payload.get("issues") or []
        review = {
            "verdict": payload.get("verdict"),
            "score": payload.get("score"),
            "summary": str(payload.get("summary") or "")[:600],
            "source": payload.get("source"),
            "missing_requirement_ids": payload.get("missing_requirement_ids") or [],
            "blocking_issues": [
                {"case_key": i.get("case_key"), "severity": i.get("severity"), "issue": str(i.get("issue") or "")[:240]}
                for i in issues
                if isinstance(i, dict) and not i.get("advisory")
            ][:10],
            "advisory_issue_count": sum(1 for i in issues if isinstance(i, dict) and i.get("advisory")),
            "coverage": payload.get("coverage") or {},
            "validation": payload.get("validation") or {},
        }
    approval = load_approval(settings, project_id)
    analysis_job = _analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    phase = _phase(task, analysis_job, analysis_info, approval)
    return {
        "status": "ok",
        "project_id": project_id,
        "phase": phase,
        "task_status": task.get("status"),
        "current_node": task.get("current_node"),
        "error": task.get("error"),
        "cases_count": len(cases),
        "cases": cases,
        "stats": task.get("stats") or {},
        "review": review,
        "approval": _approval_view(approval),
        "next_actions": _next_actions(phase, task),
    }


# --------------------------------------------------------------- human approval
def approve_cases(
    project_id: str,
    *,
    case_keys: list[str] | None = None,
    approve_all: bool = False,
    confirmed: bool = False,
    note: str = "",
    source: str = "mcp",
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    if not confirmed:
        raise ConfirmationRequired(
            "confirmed=true is required. Present the generated cases to the user and only approve after the user explicitly confirms."
        )
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        if task.get("status") != "waiting_review":
            raise InvalidOperation(
                f"project status is {task.get('status')}; only a project waiting_review can be approved"
            )
        existing = load_approval(settings, project_id)
        if existing and existing.get("approved_case_ids"):
            return {
                "status": "already_approved",
                "project_id": project_id,
                "phase": "approved_awaiting_run",
                "approved_case_ids": existing.get("approved_case_ids") or [],
                "rejected_case_ids": existing.get("rejected_case_ids") or [],
                "approval": _approval_view(existing),
                "next_actions": ["Call run_api_tests(project_id)."],
            }
        all_keys = [c["case_key"] for c in task_service.list_cases(project_id)]
        if not all_keys:
            raise InvalidOperation("project has no generated cases to approve")
        if approve_all:
            selected = list(all_keys)
        else:
            requested = list(dict.fromkeys(case_keys or []))
            if not requested:
                raise CoreValidationError("provide case_keys to approve, or set approve_all=true")
            unknown = [key for key in requested if key not in set(all_keys)]
            if unknown:
                raise CoreValidationError(f"unknown case keys: {', '.join(unknown)}")
            selected = requested
        try:
            approved = approve_task(
                project_id,
                approved_case_ids=selected,
                approve_all=bool(approve_all),
                settings=settings,
            )
        except ValueError as exc:
            raise CoreValidationError(str(exc)) from exc
        if not approved:
            raise CoreValidationError("at least one case must be approved")
        approved_set = set(approved)
        rejected = [key for key in all_keys if key not in approved_set]
        approval = save_approval(
            settings,
            project_id,
            approved_case_ids=approved,
            rejected_case_ids=rejected,
            source=source,
            note=note,
        )
        try:
            log_event(
                project_id,
                "mcp",
                "approval_recorded",
                {
                    "approved_count": len(approved),
                    "rejected_count": len(rejected),
                    "source": source,
                    "note": (note or "")[:200],
                },
            )
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "approved",
            "project_id": project_id,
            "phase": "approved_awaiting_run",
            "task_status": task.get("status"),
            "approved_case_ids": approved,
            "rejected_case_ids": rejected,
            "approval": _approval_view(approval),
            "next_actions": ["Call run_api_tests(project_id) to execute the approved cases."],
        }


# -------------------------------------------------------------------- execution
def _run_worker(project_id: str, settings: Settings) -> None:
    try:
        result = run_task(project_id, resume=True, settings=settings)
        try:
            log_event(
                project_id,
                "mcp",
                "execution_finished",
                {"status": result.get("status"), "error": str(result.get("error") or "")[:500]},
            )
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        try:
            update_task(project_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:2000])
        except Exception:  # noqa: BLE001
            pass
    finally:
        _RUN_THREADS.pop(project_id, None)


def run_api_tests(project_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    init_db()
    with _LOCK:
        task = _require_project(project_id, settings)
        status = str(task.get("status") or "")
        if status == "completed":
            return {
                "status": "completed",
                "project_id": project_id,
                "already_completed": True,
                "next_actions": ["Call get_test_report(project_id)."],
            }
        if status == "running":
            return {
                "status": "running",
                "project_id": project_id,
                "operation": "run_api_tests",
                "message": "execution is already running",
                "next_actions": ["Poll get_project_status(project_id) until completed or failed."],
            }
        if status != "waiting_review":
            raise InvalidOperation(
                f"project status is {status}; generate_test_cases and wait for waiting_review before execution"
            )
        approval = load_approval(settings, project_id)
        if not approval or not approval.get("approved_case_ids"):
            raise ApprovalRequired(
                "no approved cases recorded for this project. Call get_generated_cases, obtain explicit user confirmation, then call approve_test_cases(confirmed=true)."
            )
        # Ensure approval is bound to the LangGraph checkpoint (prevents sidecar-only bypass).
        try:
            graph = build_graph(settings)
            snapshot = graph.get_state({"configurable": {"thread_id": project_id}})
            state_values = getattr(snapshot, "values", None) or {}
            state_approved = state_values.get("approved_case_ids")
        except Exception as exc:  # noqa: BLE001
            raise InvalidOperation(f"cannot read workflow approval checkpoint: {exc}") from exc
        if not state_approved:
            raise ApprovalRequired(
                "workflow checkpoint has no approved cases; re-run approve_test_cases(confirmed=true) after human confirmation."
            )
        update_task(project_id, status="running", error=None, current_node="execute_tests", finished_at=None)
        try:
            log_event(project_id, "mcp", "run_requested", {"approved_count": len(approval.get("approved_case_ids") or [])})
        except Exception:  # noqa: BLE001
            pass
        thread = threading.Thread(
            target=_run_worker,
            args=(project_id, settings),
            daemon=True,
            name=f"testpilot-run-{project_id[:8]}",
        )
        _RUN_THREADS[project_id] = thread
        thread.start()
        return {
            "status": "running",
            "project_id": project_id,
            "operation": "run_api_tests",
            "message": "execution started for approved cases",
            "next_actions": ["Poll get_project_status(project_id) until completed or failed, then call get_test_report(project_id)."],
        }


# ----------------------------------------------------------------------- report
def get_test_report(project_id: str, *, include_html: bool = False, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = _require_project(project_id, settings)
    analysis_job = _analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    approval = load_approval(settings, project_id)
    phase = _phase(task, analysis_job, analysis_info, approval)
    results = task_service.list_results(project_id)
    report_path = task.get("report_path")
    md_path = Path(report_path) if report_path else None
    report_ready = bool(md_path and md_path.exists())
    markdown = ""
    html = None
    if report_ready and md_path is not None:
        try:
            markdown = md_path.read_text(encoding="utf-8")
        except OSError:
            markdown = ""
        if include_html:
            html_path = md_path.with_suffix(".html")
            if html_path.exists():
                try:
                    html = html_path.read_text(encoding="utf-8")
                except OSError:
                    html = None
    local_trace_path = Path(settings.runs_dir) / project_id / "trace.jsonl"
    report: dict[str, Any] = {
        "status": "ok",
        "project_id": project_id,
        "phase": phase,
        "task_status": task.get("status"),
        "report_ready": report_ready,
        "summary": task.get("stats") or {},
        "error": task.get("error"),
        "executions": results.get("executions") or [],
        "defects": results.get("defects") or [],
        "report": {"markdown": markdown, "html": html},
        "approval": _approval_view(approval),
        "trace": {
            "trace_id": task.get("trace_id"),
            "provider": task.get("trace_provider"),
            "local_trace_available": local_trace_path.exists(),
            "local_trace_url": f"/api/tasks/{project_id}/trace/local" if local_trace_path.exists() else None,
        },
        "next_actions": [],
    }
    if report_ready:
        report["next_actions"] = ["Report complete. Share the defect summary and evidence with the user; no further MCP call is required."]
    else:
        report["next_actions"] = _next_actions(phase, task) or ["Poll get_project_status(project_id) until completed or failed."]
    return report


__all__ = [
    "ProjectCreateInput",
    "CoreError",
    "ProjectNotFound",
    "InvalidOperation",
    "CoreValidationError",
    "ApprovalRequired",
    "ConfirmationRequired",
    "create_task",
    "create_project",
    "get_project_status",
    "analyze_contract",
    "analyze_requirements",
    "generate_test_cases",
    "get_generated_cases",
    "approve_cases",
    "run_api_tests",
    "get_test_report",
]