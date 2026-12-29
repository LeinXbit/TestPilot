from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.llm import ModelRegistry, resolve_model
from backend.database.models import (
    DefectRecord,
    Document,
    Execution,
    Requirement,
    Task,
    TaskEvent,
    TestCaseRecord,
)
from backend.database.session import session_scope
from backend.schemas.task import TaskCreate
from backend.services.business import business_stats_for_task
from backend.services.events import serialize_event
from backend.services.target_access import resolve_task_target
from backend.targets import get_adapter


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def create_task(payload: TaskCreate, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        requirement_text = (payload.requirement_text or "").strip()
        if payload.document_id is not None:
            document = session.get(Document, payload.document_id)
            if document is None:
                raise ValueError(f"document {payload.document_id} not found")
            requirement_text = document.text.strip()
        if not requirement_text:
            raise ValueError("需求文本不能为空")

        # Single authorization gate shared by REST, MCP, CLI and internal callers.
        resolved = resolve_task_target(
            target_key=payload.target_key,
            target_id=payload.target_id,
            target_base_url=payload.target_base_url,
            settings=settings,
        )
        adapter = resolved.adapter
        explicit_base = resolved.base_url
        target_key = resolved.adapter_key
        target_id = resolved.target_id

        model_override = (payload.model_override or "").strip() or None
        if model_override:
            # Validate provider/profile syntax early; never persist a broken override.
            resolve_model("test_design", settings, model_override)
        task = Task(
            id=str(uuid.uuid4()),
            title=payload.title.strip(),
            document_id=payload.document_id,
            requirement_text=requirement_text,
            target_key=adapter.key,
            target_id=target_id,
            target_base_url=explicit_base.rstrip("/"),
            model_name=ModelRegistry(settings).resolve("default").model,
            model_override=model_override,
            auto_approve=payload.auto_approve,
            status="created",
        )
        session.add(task)
        session.flush()
        return serialize_task(task)


def serialize_task(task: Task, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    target_key = getattr(task, "target_key", None) or ""
    try:
        adapter = get_adapter(target_key, settings)
        target_name = adapter.name
    except Exception:  # noqa: BLE001
        target_name = target_key
    return {
        "id": task.id,
        "title": task.title,
        "status": task.status,
        "current_node": task.current_node,
        "requirement_text": task.requirement_text,
        "target_key": target_key,
        "target_id": getattr(task, "target_id", None),
        "target_name": target_name,
        "target_base_url": task.target_base_url,
        "model_name": getattr(task, "model_name", None) or settings.model_name,
        "model_override": getattr(task, "model_override", None),
        "auto_approve": task.auto_approve,
        "approval_status": getattr(task, "approval_status", "") or "",
        "approved_at": _iso(getattr(task, "approved_at", None)),
        "error": task.error,
        "report_path": task.report_path,
        "token_in": task.token_in or 0,
        "token_out": task.token_out or 0,
        "trace_id": getattr(task, "trace_id", None),
        "trace_url": getattr(task, "trace_url", None),
        "trace_provider": getattr(task, "trace_backend", None)
        or ("langfuse" if getattr(task, "trace_id", None) else "none"),
        "document_id": task.document_id,
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
        "finished_at": _iso(task.finished_at),
    }


def get_task(task_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            return None
        data = serialize_task(task)
        data["stats"] = _stats(session, task_id)
        events = session.scalars(
            select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.seq.desc()).limit(12)
        ).all()
        data["recent_events"] = [serialize_event(e) for e in reversed(events)]
        return data


def _stats(session: Session, task_id: str) -> dict[str, Any]:
    cases_total = session.scalar(select(func.count()).select_from(TestCaseRecord).where(TestCaseRecord.task_id == task_id)) or 0
    cases_approved = session.scalar(
        select(func.count()).select_from(TestCaseRecord).where(
            TestCaseRecord.task_id == task_id, TestCaseRecord.status == "approved"
        )
    ) or 0
    rows = session.execute(
        select(Execution.status, func.count()).where(Execution.task_id == task_id).group_by(Execution.status)
    ).all()
    execution_counts = {status: int(count) for status, count in rows}
    total = sum(execution_counts.values())
    passed = execution_counts.get("passed", 0)
    execution_records = session.scalars(select(Execution).where(Execution.task_id == task_id)).all()
    multi_step_cases = 0
    steps_total = 0
    steps_skipped = 0
    for execution in execution_records:
        steps = getattr(execution, "steps_json", None) or []
        if steps:
            multi_step_cases += 1
            steps_total += len(steps)
            steps_skipped += sum(1 for step in steps if str((step or {}).get("status")) == "skipped")
    defects = session.scalar(select(func.count()).select_from(DefectRecord).where(DefectRecord.task_id == task_id)) or 0
    requirements_total = session.scalar(select(func.count()).select_from(Requirement).where(Requirement.task_id == task_id)) or 0
    req_rows = session.execute(
        select(Requirement.req_key, Requirement.kind).where(Requirement.task_id == task_id)
    ).all()
    case_records = session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task_id)).all()
    covered_req_ids: set[str] = set()
    for case in case_records:
        covered_req_ids.update(case.requirement_ids_json or [])
    covered = sum(1 for key, _kind in req_rows if key in covered_req_ids)
    functional_keys = [key for key, kind in req_rows if (kind or "functional") != "non_functional"]
    nfr_keys = [key for key, kind in req_rows if kind == "non_functional"]
    functional_covered = sum(1 for key in functional_keys if key in covered_req_ids)
    nfr_covered = sum(1 for key in nfr_keys if key in covered_req_ids)
    severity_rows = session.execute(
        select(DefectRecord.severity, func.count()).where(DefectRecord.task_id == task_id).group_by(DefectRecord.severity)
    ).all()
    severities = {sev: int(count) for sev, count in severity_rows}
    return {
        "cases_total": int(cases_total),
        "cases_approved": int(cases_approved),
        "executed": int(total),
        "passed": int(passed),
        "failed": int(execution_counts.get("failed", 0)),
        "error": int(execution_counts.get("error", 0)),
        "pass_rate": round(passed / total, 4) if total else None,
        "defects": int(defects),
        "defect_severity": severities,
        "requirements_total": int(requirements_total),
        "requirements_covered": int(covered),
        "requirement_coverage": round(covered / int(requirements_total), 4) if requirements_total else 0.0,
        "functional_requirements_total": len(functional_keys),
        "functional_requirements_covered": functional_covered,
        "nfr_requirements_total": len(nfr_keys),
        "nfr_requirements_covered": nfr_covered,
        "nfr_coverage": round(nfr_covered / len(nfr_keys), 4) if nfr_keys else 0.0,
        "multi_step_cases": int(multi_step_cases),
        "steps_total": int(steps_total),
        "steps_skipped": int(steps_skipped),
        **business_stats_for_task(session, task_id),
    }


def list_tasks(limit: int = 20, offset: int = 0, with_stats: bool = False) -> dict[str, Any]:
    with session_scope() as session:
        total = session.scalar(select(func.count()).select_from(Task)) or 0
        tasks = session.scalars(
            select(Task).order_by(Task.created_at.desc()).limit(limit).offset(offset)
        ).all()
        items = []
        for t in tasks:
            item = {
                "id": t.id,
                "title": t.title,
                "status": t.status,
                "current_node": t.current_node,
                "target_key": getattr(t, "target_key", None) or "",
                "model_name": getattr(t, "model_name", None) or get_settings().model_name,
                "trace_id": getattr(t, "trace_id", None),
                "created_at": _iso(t.created_at),
                "updated_at": _iso(t.updated_at),
            }
            try:
                item["target_name"] = get_adapter(item["target_key"]).name
            except Exception:  # noqa: BLE001
                item["target_name"] = item["target_key"]
            if with_stats:
                item["stats"] = _stats(session, t.id)
            items.append(item)
        return {"items": items, "total": int(total)}


def list_events(task_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
    with session_scope() as session:
        events = session.scalars(
            select(TaskEvent).where(TaskEvent.task_id == task_id, TaskEvent.seq > after_seq).order_by(TaskEvent.seq)
        ).all()
        return [serialize_event(e) for e in events]


def latest_event(task_id: str, event_type: str, *, node: str | None = None) -> dict[str, Any] | None:
    with session_scope() as session:
        stmt = select(TaskEvent).where(TaskEvent.task_id == task_id, TaskEvent.event_type == event_type)
        if node:
            stmt = stmt.where(TaskEvent.node == node)
        event = session.scalars(stmt.order_by(TaskEvent.seq.desc()).limit(1)).first()
        return serialize_event(event) if event else None


def replace_requirements(task_id: str, analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Persist RequirementAnalysis rows idempotently (delete previous rows for the task)."""
    with session_scope() as session:
        session.execute(delete(Requirement).where(Requirement.task_id == task_id))
        for req in analysis.get("requirements", []) or []:
            session.add(
                Requirement(
                    task_id=task_id,
                    req_key=str(req.get("id") or req.get("req_key") or ""),
                    title=str(req.get("title") or ""),
                    description=str(req.get("description") or ""),
                    kind=str(req.get("kind") or "functional"),
                    priority=str(req.get("priority") or "P1"),
                    rules_json=list(req.get("rules") or []),
                    acceptance_json=list(req.get("acceptance_criteria") or []),
                    ambiguities_json=list(req.get("ambiguities") or []),
                )
            )
    return list_requirements(task_id)


def list_requirements(task_id: str) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(select(Requirement).where(Requirement.task_id == task_id).order_by(Requirement.id)).all()
        return [
            {
                "req_key": r.req_key,
                "title": r.title,
                "description": r.description,
                "kind": getattr(r, "kind", None) or "functional",
                "priority": r.priority,
                "rules": r.rules_json or [],
                "acceptance_criteria": r.acceptance_json or [],
                "ambiguities": r.ambiguities_json or [],
            }
            for r in rows
        ]


def list_cases(task_id: str) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(
            select(TestCaseRecord).where(TestCaseRecord.task_id == task_id).order_by(TestCaseRecord.id)
        ).all()
        return [
            {
                "id": c.id,
                "case_key": c.case_key,
                "task_id": c.task_id,
                "title": c.title,
                "requirement_ids": c.requirement_ids_json or [],
                "category": c.category,
                "priority": c.priority,
                "request": c.request_json or {},
                "expected": c.expected_json or {},
                "steps": getattr(c, "steps_json", None) or [],
                "rationale": c.rationale,
                "preconditions": getattr(c, "preconditions_json", None) or [],
                "business_scenario_ids": getattr(c, "business_scenario_ids_json", None) or [],
                "knowledge_refs": c.knowledge_refs_json or [],
                "review": getattr(c, "review_json", None) or {},
                "status": c.status,
            }
            for c in rows
        ]


def list_results(task_id: str) -> dict[str, Any]:
    with session_scope() as session:
        executions = session.scalars(
            select(Execution).where(Execution.task_id == task_id).order_by(Execution.id)
        ).all()
        defects = session.scalars(
            select(DefectRecord).where(DefectRecord.task_id == task_id).order_by(DefectRecord.id)
        ).all()
        return {
            "executions": [
                {
                    "id": e.id,
                    "case_key": e.case_key,
                    "status": e.status,
                    "http_status": e.http_status,
                    "duration_ms": e.duration_ms,
                    "attempt": getattr(e, "attempt", 1) or 1,
                    "request_state": getattr(e, "request_state", None) or "not_sent",
                    "result_unknown": bool(getattr(e, "result_unknown", False)),
                    "idempotency_key": getattr(e, "idempotency_key", "") or "",
                    "request_excerpt": e.request_excerpt,
                    "response_excerpt": e.response_excerpt,
                    "assertion_message": e.assertion_message,
                    "steps": getattr(e, "steps_json", None) or [],
                }
                for e in executions
            ],
            "defects": [
                {
                    "id": d.id,
                    "case_key": d.case_key,
                    "category": d.category,
                    "severity": d.severity,
                    "title": d.title,
                    "evidence": d.evidence_json or {},
                    "root_cause": d.root_cause,
                    "suggestion": d.suggestion,
                    "confidence": d.confidence,
                    "fingerprint": getattr(d, "fingerprint", "") or "",
                    "related_case_keys": getattr(d, "related_case_keys_json", None) or [d.case_key],
                    "occurrence_count": int(getattr(d, "occurrence_count", 1) or 1),
                }
                for d in defects
            ],
        }