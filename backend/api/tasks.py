from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

from backend.config import get_settings
from backend.core import (
    CoreError,
    cancel_task as core_cancel_task,
    create_task as core_create_task,
    get_task_jobs,
    retry_task as core_retry_task,
    start_workflow_job,
)
from backend.graph.runner import ApprovalConflictError, approve_task
from backend.observability import get_tracer, trace_id_for_task
from backend.schemas.task import ApproveRequest, BusinessConfirmRequest, TaskCreate
from backend.services.analytics import get_task_graph
from backend.services.business import confirm_business_items, get_business_analysis
from backend.services.events import log_event, update_task
from backend.services.tasks import (
    get_task,
    list_cases,
    list_events,
    list_results,
    list_tasks,
)

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


def _ensure_task_exists(task_id: str) -> dict:
    task = get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"task {task_id} not found")
    return task


@router.post("", status_code=201)
def create_task_endpoint(payload: TaskCreate) -> dict:
    try:
        return core_create_task(payload, source="web")
    except CoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
def list_tasks_endpoint(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    with_stats: bool = Query(default=False),
) -> dict:
    return list_tasks(limit=limit, offset=offset, with_stats=with_stats)


@router.get("/{task_id}")
def get_task_endpoint(task_id: str) -> dict:
    return _ensure_task_exists(task_id)


@router.post("/{task_id}/run", status_code=202)
def run_task_endpoint(task_id: str) -> dict:
    task = _ensure_task_exists(task_id)
    if task["status"] not in {"created", "failed", "cancelled", "interrupted"}:
        raise HTTPException(status_code=409, detail=f"task status is {task['status']}, cannot start")
    try:
        result = start_workflow_job(task_id, resume=False, source="web")
    except CoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"task_id": task_id, "status": "running", "job_id": result.get("job_id")}


@router.post("/{task_id}/cancel", status_code=200)
def cancel_task_endpoint(task_id: str) -> dict:
    _ensure_task_exists(task_id)
    try:
        result = core_cancel_task(task_id, reason="user")
    except CoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    task = get_task(task_id)
    return {
        "task_id": task_id,
        "status": result.get("status"),
        "task_status": task.get("status") if task else None,
        "job": result.get("job"),
    }


@router.post("/{task_id}/retry", status_code=202)
def retry_task_endpoint(task_id: str) -> dict:
    _ensure_task_exists(task_id)
    try:
        result = core_retry_task(task_id)
    except CoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"task_id": task_id, **result}


@router.get("/{task_id}/jobs")
def task_jobs_endpoint(task_id: str, limit: int = Query(default=30, ge=1, le=100)) -> dict:
    _ensure_task_exists(task_id)
    return get_task_jobs(task_id, limit=limit)


@router.get("/{task_id}/events")
def list_events_endpoint(task_id: str, after_seq: int = Query(default=0, ge=0)) -> dict:
    _ensure_task_exists(task_id)
    return {"events": list_events(task_id, after_seq=after_seq)}


@router.get("/{task_id}/events/stream")
async def stream_events_endpoint(task_id: str, after_seq: int = Query(default=0, ge=0), max_seconds: int = Query(default=180, ge=5, le=600)) -> StreamingResponse:
    _ensure_task_exists(task_id)

    async def generator():
        cursor = after_seq
        started = time.time()
        while True:
            events = list_events(task_id, after_seq=cursor)
            for event in events:
                cursor = max(cursor, int(event.get("seq") or 0))
                yield f"event: task_event\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            task = get_task(task_id)
            status = task["status"] if task else "missing"
            yield f"event: task_status\ndata: {json.dumps({'id': task_id, 'status': status, 'current_node': task.get('current_node') if task else None}, ensure_ascii=False)}\n\n"
            if status in {"completed", "failed", "cancelled", "interrupted"}:
                break
            if time.time() - started > max_seconds:
                break
            await asyncio.sleep(0.8)

    return StreamingResponse(generator(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{task_id}/graph")
def task_graph_endpoint(task_id: str) -> dict:
    _ensure_task_exists(task_id)
    try:
        return get_task_graph(task_id, get_settings())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{task_id}/trace")
def task_trace_endpoint(task_id: str) -> dict:
    """Resolve the observability trace for a task (Langfuse URL or local JSONL fallback)."""
    task = _ensure_task_exists(task_id)
    settings = get_settings()
    tracer = get_tracer(settings)
    try:
        info = tracer.describe()
    except Exception:  # noqa: BLE001
        info = {}
    provider = str(info.get("provider") or ("langfuse" if tracer.enabled else "none"))
    trace_id = task.get("trace_id")
    if not trace_id and tracer.enabled:
        trace_id = tracer.trace_id_for(task_id)
        update_task(task_id, trace_id=trace_id, trace_backend=provider)
    trace_url = task.get("trace_url")
    if provider == "langfuse" and tracer.enabled and trace_id and not trace_url:
        try:
            trace_url = tracer.trace_url(trace_id)
        except Exception:  # noqa: BLE001 - URL lookup is best-effort
            trace_url = None
        if trace_url:
            update_task(task_id, trace_url=trace_url)
    local_path = Path(settings.runs_dir) / task_id / "trace.jsonl"
    local_available = local_path.exists()
    # get_task() exposes trace_backend as trace_provider; never overwrite a recorded Langfuse backend.
    if local_available and str(task.get("trace_provider") or "none") == "none":
        update_task(task_id, trace_backend="local")
    return {
        "task_id": task_id,
        "provider": provider,
        "enabled": bool(tracer.enabled),
        "mode": info.get("mode"),
        "effective_mode": info.get("effective_mode"),
        "degraded": bool(info.get("degraded")),
        "degraded_reason": info.get("degraded_reason"),
        "trace_id": trace_id,
        "trace_url": trace_url,
        "local_trace_available": local_available,
        "local_trace_url": f"/api/tasks/{task_id}/trace/local" if local_available else None,
    }


@router.get("/{task_id}/trace/local")
def task_local_trace_endpoint(task_id: str) -> dict:
    """Return the local JSONL trace (always available in local/auto/degraded modes)."""
    _ensure_task_exists(task_id)
    settings = get_settings()
    tracer = get_tracer(settings)
    events: list[dict] = []
    if hasattr(tracer, "local_trace_events"):
        events = tracer.local_trace_events(task_id)
    if not events:
        path = Path(settings.runs_dir) / task_id / "trace.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    if not events:
        raise HTTPException(status_code=404, detail="local trace not available for this task")
    return {
        "task_id": task_id,
        "trace_id": trace_id_for_task(task_id),
        "provider": "local",
        "events": events,
    }


@router.get("/{task_id}/cases")
def list_cases_endpoint(task_id: str) -> dict:
    _ensure_task_exists(task_id)
    return {"cases": list_cases(task_id)}


@router.get("/{task_id}/business-analysis")
def business_analysis_endpoint(task_id: str) -> dict:
    """Persisted business entities/rules/state machine/scenarios plus traceability coverage."""
    _ensure_task_exists(task_id)
    return get_business_analysis(task_id, get_settings())


@router.post("/{task_id}/business-analysis/confirm")
def confirm_business_analysis_endpoint(task_id: str, payload: BusinessConfirmRequest) -> dict:
    """Record human confirmation for selected (or all) rules/scenarios/transitions."""
    _ensure_task_exists(task_id)
    try:
        return confirm_business_items(
            task_id,
            rule_ids=payload.rule_ids,
            transition_ids=payload.transition_ids,
            scenario_ids=payload.scenario_ids,
            confirm_all=payload.confirm_all,
            confirmed=payload.confirmed,
            note=payload.note,
            confirmed_by="web",
            settings=get_settings(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{task_id}/approve", status_code=202)
def approve_task_endpoint(task_id: str, payload: ApproveRequest) -> dict:
    task = _ensure_task_exists(task_id)
    if task["status"] != "waiting_review":
        raise HTTPException(status_code=409, detail=f"task status is {task['status']}, not waiting for review")
    if not payload.approve_all and not payload.approved_case_ids:
        raise HTTPException(status_code=400, detail="provide a non-empty approved_case_ids list or set approve_all=true")
    try:
        approved = approve_task(
            task_id,
            approved_case_ids=payload.approved_case_ids,
            approve_all=payload.approve_all,
            source="web",
        )
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_event(task_id, "api", "approved", {"approved_case_ids": approved})
    try:
        started = start_workflow_job(task_id, resume=True, source="api")
    except CoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"task_id": task_id, "status": "running", "approved_case_ids": approved, "job_id": started.get("job_id")}


@router.get("/{task_id}/results")
def results_endpoint(task_id: str) -> dict:
    _ensure_task_exists(task_id)
    return list_results(task_id)


@router.get("/{task_id}/report")
def report_endpoint(task_id: str, format: str = Query(default="json", pattern="^(json|md|html)$")):
    task = _ensure_task_exists(task_id)
    report_path = task.get("report_path")
    if not report_path or not Path(report_path).exists():
        raise HTTPException(status_code=404, detail="report not generated yet")
    md_path = Path(report_path)
    html_path = md_path.with_suffix(".html")
    if format == "md":
        return PlainTextResponse(md_path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")
    if format == "html":
        content = html_path.read_text(encoding="utf-8") if html_path.exists() else "<p>HTML report missing</p>"
        return HTMLResponse(content)
    return {
        "task_id": task_id,
        "md_path": str(md_path),
        "html_path": str(html_path) if html_path.exists() else None,
        "markdown": md_path.read_text(encoding="utf-8"),
        "html": html_path.read_text(encoding="utf-8") if html_path.exists() else None,
    }