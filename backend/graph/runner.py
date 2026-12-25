"""Start / resume the workflow. Called from FastAPI background tasks and the CLI."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from backend.config import Settings, get_settings
from backend.database.models import Task, TestCaseRecord, utcnow
from backend.database.session import session_scope
from backend.graph.workflow import build_graph
from backend.observability import tracing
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
    tracer = tracing.get_tracer(settings)
    trace_id = tracer.trace_id_for(task_id) if tracer.enabled else None
    if trace_id:
        provider = "unknown"
        try:
            provider = str(tracer.describe().get("provider") or "unknown")
        except Exception:  # noqa: BLE001
            logger.debug("tracer.describe failed", exc_info=True)
        update_task(task_id, trace_id=trace_id, trace_backend=provider)
    config = thread_config(task_id)
    graph = build_graph(settings)
    trace_input = {
        "task_id": task_id,
        "title": task.title[:120],
        "target_key": initial["target_key"],
        "model_override": initial["model_override"],
        "auto_approve": initial["auto_approve"],
        "requirement_chars": len(initial.get("requirement_text") or ""),
        "resume": bool(resume),
    }
    try:
        with tracer.task_context(
            task_id,
            name="task.resume" if resume else "task.run",
            input=trace_input,
            metadata={"task_id": task_id, "title": task.title[:160], "resume": bool(resume)},
        ) as task_trace:
            if resume:
                result = graph.invoke(None, config)
            else:
                result = graph.invoke(initial, config)
            snapshot = graph.get_state(config)
            next_nodes = set(snapshot.next or ())

            if "human_review" in next_nodes:
                update_task(task_id, status="waiting_review", current_node="human_review", error=None)
                log_event(task_id, "runner", "status", {"status": "waiting_review"})
                task_trace.update(output={"status": "waiting_review", "next_nodes": sorted(next_nodes), "trace_id": trace_id})
                return {"status": "waiting_review", "task_id": task_id}

            error = result.get("error") if isinstance(result, dict) else None
            if error:
                update_task(task_id, status="failed", error=str(error)[:2000], finished_at=utcnow())
                log_event(task_id, "runner", "status", {"status": "failed", "error": str(error)[:600]})
                task_trace.update(
                    level="ERROR",
                    status_message=str(error)[:500],
                    output={"status": "failed", "error": str(error)[:1200], "trace_id": trace_id},
                )
                return {"status": "failed", "task_id": task_id, "error": str(error)}

            with session_scope() as session:
                task = session.get(Task, task_id)
                report_path = task.report_path if task else None
                trace_stats = {
                    "token_in": int(task.token_in or 0) if task else 0,
                    "token_out": int(task.token_out or 0) if task else 0,
                }
            update_task(task_id, status="completed", current_node="done", error=None, finished_at=utcnow())
            log_event(task_id, "runner", "status", {"status": "completed", "report_path": report_path or ""})
            task_trace.update(
                output={
                    "status": "completed",
                    "report_path": report_path or "",
                    "trace_id": trace_id,
                    **trace_stats,
                }
            )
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
    finally:
        tracer.flush_async()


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