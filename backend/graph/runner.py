"""Start / resume the workflow. Called from FastAPI background tasks and the CLI."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from backend.config import Settings, get_settings
from backend.database.models import Task, TestCaseRecord, utcnow
from backend.database.session import session_scope
from backend.graph.workflow import build_graph
from backend.services.events import log_event, update_task

logger = logging.getLogger(__name__)


def thread_config(task_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": task_id}}


def run_task(task_id: str, resume: bool = False, settings: Settings | None = None) -> dict[str, Any]:
    """Run workflow from scratch, or resume from the human_review checkpoint."""
    settings = settings or get_settings()
    settings.ensure_dirs()

    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        if resume and task.status not in {"waiting_review", "running"}:
            raise ValueError(f"task {task_id} is not waiting for review (status={task.status})")
        initial: dict[str, Any] = {
            "task_id": task.id,
            "title": task.title,
            "requirement_text": task.requirement_text,
            "target_key": getattr(task, "target_key", None) or "mock_shop",
            "target_base_url": task.target_base_url,
            "model_name": getattr(task, "model_name", None) or settings.model_name,
            "model_override": getattr(task, "model_override", None) or None,
            "auto_approve": bool(task.auto_approve),
            "target_profile": {},
            "discovery_summary": {},
            "requirement_analysis": {},
            "retrieval_plan": {},
            "retrieval_rounds": [],
            "evidence_by_requirement": {},
            "retrieved_chunks": [],
            "test_cases": [],
            "accepted_cases": [],
            "validation_report": {},
            "design_feedback": "",
            "repair_count": 0,
            "review": {},
            "review_repair_count": 0,
            "design_requirements_subset": [],
            "supervisor_action": "",
            "approved_case_ids": None,
            "execution_results": [],
            "defects": [],
            "report_path": "",
            "error": None,
        }

    update_task(task_id, status="running", error=None, finished_at=None)
    config = thread_config(task_id)
    graph = build_graph(settings)
    try:
        if resume:
            result = graph.invoke(None, config)
        else:
            result = graph.invoke(initial, config)
        snapshot = graph.get_state(config)
        next_nodes = set(snapshot.next or ())

        if "human_review" in next_nodes:
            update_task(task_id, status="waiting_review", current_node="human_review", error=None)
            log_event(task_id, "runner", "status", {"status": "waiting_review"})
            return {"status": "waiting_review", "task_id": task_id}

        error = result.get("error") if isinstance(result, dict) else None
        if error:
            update_task(task_id, status="failed", error=str(error)[:2000], finished_at=utcnow())
            log_event(task_id, "runner", "status", {"status": "failed", "error": str(error)[:600]})
            return {"status": "failed", "task_id": task_id, "error": str(error)}

        with session_scope() as session:
            task = session.get(Task, task_id)
            report_path = task.report_path if task else None
        update_task(task_id, status="completed", current_node="done", error=None, finished_at=utcnow())
        log_event(task_id, "runner", "status", {"status": "completed", "report_path": report_path or ""})
        return {"status": "completed", "task_id": task_id, "report_path": report_path}
    except Exception as exc:  # noqa: BLE001
        logger.exception("workflow failed for task %s", task_id)
        message = f"{type(exc).__name__}: {exc}"
        update_task(task_id, status="failed", error=message[:2000], finished_at=utcnow())
        try:
            log_event(task_id, "runner", "error", {"error": message[:1200]})
        except Exception:  # noqa: BLE001
            logger.warning("failed to log workflow error", exc_info=True)
        return {"status": "failed", "task_id": task_id, "error": message}


def approve_task(
    task_id: str,
    approved_case_ids: list[str] | None = None,
    approve_all: bool = False,
    settings: Settings | None = None,
) -> list[str]:
    """Persist review decision, update the paused graph state and return approved case keys."""
    settings = settings or get_settings()
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        if task.status != "waiting_review":
            raise ValueError(f"task {task_id} is not waiting for review (status={task.status})")
        records = session.scalars(
            select(TestCaseRecord).where(TestCaseRecord.task_id == task_id).order_by(TestCaseRecord.id)
        ).all()
        all_keys = [r.case_key for r in records]
        if not all_keys:
            raise ValueError("task has no generated test cases")
        if approve_all:
            approved = list(all_keys)
        else:
            requested = list(dict.fromkeys(approved_case_ids or []))
            unknown = [key for key in requested if key not in set(all_keys)]
            if unknown:
                raise ValueError(f"unknown case keys: {', '.join(unknown)}")
            requested_set = set(requested)
            approved = [key for key in all_keys if key in requested_set]
        approved_set = set(approved)
        for record in records:
            record.status = "approved" if record.case_key in approved_set else "rejected"

    graph = build_graph(settings)
    config = thread_config(task_id)
    graph.update_state(
        config,
        {"approved_case_ids": approved, "supervisor_action": "human_review"},
        as_node="supervisor_gate",
    )
    return approved