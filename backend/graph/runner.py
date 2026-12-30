"""Start / resume the workflow. Called from FastAPI background tasks and the CLI."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select, update

from backend.config import Settings, get_settings
from backend.database.models import Task, TestCaseRecord, utcnow
from backend.database.session import session_scope
from backend.graph.workflow import build_graph
from backend.observability import tracing
from backend.services.events import log_event, update_task
from backend.services.jobs import (
    bind_current_job,
    cancel_reason,
    is_cancel_requested,
    reset_current_job,
)
from backend.services.project_artifacts import save_approval

logger = logging.getLogger(__name__)


class ApprovalConflictError(ValueError):
    """Raised when a concurrent approval request loses the atomic claim."""


def thread_config(task_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": task_id}}


def run_task(
    task_id: str,
    resume: bool = False,
    settings: Settings | None = None,
    *,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Run workflow from scratch, or resume from a checkpoint.

    When ``job_id`` is supplied, the graph is consumed as a stream so cancellation
    or timeout is observed between nodes.  The checkpoint keeps progress made so
    far, allowing a later retry to resume cleanly.
    """
    settings = settings or get_settings()
    settings.ensure_dirs()

    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        if resume and task.status not in {"waiting_review", "running", "failed", "cancelled"}:
            raise ValueError(f"task {task_id} is not resumable (status={task.status})")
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
            "business_analysis": {},
            "business_source": "",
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
    job_token = bind_current_job(job_id)
    try:
        with tracer.task_context(
            task_id,
            name="task.resume" if resume else "task.run",
            input=trace_input,
            metadata={"task_id": task_id, "title": task.title[:160], "resume": bool(resume)},
        ) as task_trace:
            if task_trace.url:
                try:
                    update_task(task_id, trace_url=task_trace.url)
                except Exception:  # noqa: BLE001 - trace URL persistence is best-effort
                    logger.debug("failed to persist trace_url for task %s", task_id, exc_info=True)
            cancelled = False
            if job_id and is_cancel_requested(job_id):
                cancelled = True
            elif job_id:
                graph_input: Any = None if resume else initial
                for _chunk in graph.stream(graph_input, config, stream_mode="updates"):
                    if is_cancel_requested(job_id):
                        cancelled = True
                        break
            else:
                graph.invoke(None if resume else initial, config)
            snapshot = graph.get_state(config)
            if cancelled:
                reason = cancel_reason(job_id or "") or "user"
                if reason == "timeout":
                    task_status = "failed"
                    message = "任务执行超时，后台 worker 已停止；可从检查点重试"
                else:
                    task_status = "cancelled"
                    message = "任务已取消"
                update_task(task_id, status=task_status, error=message, finished_at=utcnow())
                log_event(task_id, "runner", "cancelled", {"status": task_status, "reason": reason})
                task_trace.update(
                    level="WARNING",
                    status_message=message,
                    output={"status": task_status, "reason": reason, "trace_id": trace_id},
                )
                return {
                    "status": task_status,
                    "task_id": task_id,
                    "error": message,
                    "reason": reason,
                    "cancelled": True,
                }
            next_nodes = set(snapshot.next or ())
            state_values = getattr(snapshot, "values", None) or {}
            result: dict[str, Any] = dict(state_values) if isinstance(state_values, dict) else {}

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

            if next_nodes:
                # Cancellation/interruption occurred mid-graph: keep checkpoint resumable.
                update_task(task_id, status="failed", error="任务执行中断，可从检查点重试", finished_at=utcnow())
                log_event(task_id, "runner", "status", {"status": "failed", "next_nodes": sorted(next_nodes)})
                return {"status": "failed", "task_id": task_id, "error": "任务执行中断，可从检查点重试"}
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
        reset_current_job(job_token)
        tracer.flush_async()


def approve_task(
    task_id: str,
    approved_case_ids: list[str] | None = None,
    approve_all: bool = False,
    settings: Settings | None = None,
    *,
    source: str = "web",
    note: str = "",
) -> list[str]:
    """Persist review decision, update the paused graph state and return approved case keys."""
    settings = settings or get_settings()
    now = utcnow()
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        if task.status != "waiting_review":
            raise ValueError(f"task {task_id} is not waiting for review (status={task.status})")
        if getattr(task, "approval_status", "") == "approved":
            raise ApprovalConflictError(f"task {task_id} has already been approved")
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
        # Atomic claim: only one concurrent request can move the task from
        # waiting_review/unclaimed to approved.  This is enforced in the database
        # so multi-process workers and MCP/REST/Web callers cannot overwrite each
        # other's approval decision.
        claim = session.execute(
            update(Task)
            .where(Task.id == task_id, Task.status == "waiting_review", Task.approval_status == "")
            .values(approval_status="approved", approved_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if claim.rowcount == 0:
            session.expire_all()
            current = session.get(Task, task_id)
            raise ApprovalConflictError(
                f"task {task_id} approval conflict: status={getattr(current, 'status', 'missing')}, "
                f"approval_status={getattr(current, 'approval_status', '') or 'unknown'}"
            )
        approved_set = set(approved)
        rejected = [record.case_key for record in records if record.case_key not in approved_set]
        for record in records:
            record.status = "approved" if record.case_key in approved_set else "rejected"

    config = thread_config(task_id)
    try:
        graph = build_graph(settings)
        graph.update_state(
            config,
            {"approved_case_ids": approved, "supervisor_action": "human_review"},
            as_node="supervisor_gate",
        )
    except Exception:
        # Never leave a DB approval claim without the matching checkpoint state.
        try:
            with session_scope() as session:
                session.execute(
                    update(Task)
                    .where(Task.id == task_id, Task.status == "waiting_review", Task.approval_status == "approved")
                    .values(approval_status="", approved_at=None, updated_at=utcnow())
                    .execution_options(synchronize_session=False)
                )
                session.execute(
                    update(TestCaseRecord)
                    .where(TestCaseRecord.task_id == task_id)
                    .values(status="proposed")
                    .execution_options(synchronize_session=False)
                )
        except Exception:  # noqa: BLE001
            logger.warning("failed to roll back approval claim for task %s", task_id, exc_info=True)
        raise
    # Persist the unified approval audit record after DB + checkpoint both succeed.
    # Core/views also falls back to DB approval state if this best-effort write fails.
    try:
        save_approval(
            settings,
            task_id,
            approved_case_ids=approved,
            rejected_case_ids=rejected,
            source=source,
            note=note,
        )
    except Exception:  # noqa: BLE001
        logger.warning("failed to persist approval sidecar for task %s", task_id, exc_info=True)
    return approved