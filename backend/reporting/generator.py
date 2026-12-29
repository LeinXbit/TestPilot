"""Deterministic Markdown/HTML report generation (no LLM involved)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select

from backend.config import Settings, get_settings
from backend.database.models import (
    BusinessAnalysisRecord,
    DefectRecord,
    Execution,
    KbChunk,
    Requirement,
    Task,
    TaskEvent,
    TestCaseRecord,
)
from backend.database.session import session_scope
from backend.services.business import compute_coverage
from backend.services.events import update_task

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _build_context(session, task: Task, settings: Settings) -> dict[str, Any]:
    requirements = session.scalars(select(Requirement).where(Requirement.task_id == task.id).order_by(Requirement.id)).all()
    cases = session.scalars(select(TestCaseRecord).where(TestCaseRecord.task_id == task.id).order_by(TestCaseRecord.id)).all()
    executions = session.scalars(select(Execution).where(Execution.task_id == task.id).order_by(Execution.id)).all()
    defects = session.scalars(select(DefectRecord).where(DefectRecord.task_id == task.id).order_by(DefectRecord.id)).all()
    events = session.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.seq)).all()

    case_by_key = {c.case_key: c for c in cases}
    exec_by_key = {e.case_key: e for e in executions}
    passed = sum(1 for e in executions if e.status == "passed")
    failed = sum(1 for e in executions if e.status == "failed")
    errors = sum(1 for e in executions if e.status == "error")
    executed = len(executions)

    requirement_rows = []
    covered = 0
    for req in requirements:
        related = [c for c in cases if req.req_key in (c.requirement_ids_json or [])]
        req_passed = sum(1 for c in related if exec_by_key.get(c.case_key) and exec_by_key[c.case_key].status == "passed")
        req_failed = sum(1 for c in related if exec_by_key.get(c.case_key) and exec_by_key[c.case_key].status in {"failed", "error"})
        is_covered = len(related) > 0
        covered += 1 if is_covered else 0
        requirement_rows.append(
            {
                "req_key": req.req_key,
                "title": req.title,
                "priority": req.priority,
                "rules": req.rules_json or [],
                "cases_total": len(related),
                "passed": req_passed,
                "failed": req_failed,
                "covered": is_covered,
            }
        )

    execution_rows = []
    multi_step_cases = 0
    steps_total = 0
    steps_skipped = 0
    for e in executions:
        case = case_by_key.get(e.case_key)
        steps = getattr(e, "steps_json", None) or []
        effective_expected = case.expected_json if case else {}
        effective_request = case.request_json if case else {}
        case_steps = getattr(case, "steps_json", None) or [] if case else []
        if steps and case_steps:
            failed_step = next((s for s in steps if s.get("status") in {"failed", "error"}), None)
            if failed_step:
                step_def = next(
                    (s for s in case_steps if s.get("step_id") == failed_step.get("step_id")),
                    None,
                )
                if step_def:
                    effective_expected = step_def.get("expected") or {}
                    effective_request = step_def.get("request") or {}
            else:
                effective_expected = {}
                effective_request = {}
        elif steps and case and isinstance(case.request_json, dict):
            failed_step = next((s for s in steps if s.get("status") in {"failed", "error"}), None)
            if failed_step:
                step_def = next(
                    (s for s in case.request_json.get("steps", []) if s.get("step_id") == failed_step.get("step_id")),
                    None,
                )
                if step_def:
                    effective_expected = step_def.get("expected") or {}
                    effective_request = step_def.get("request") or {}
        if steps:
            multi_step_cases += 1
            steps_total += len(steps)
            steps_skipped += sum(1 for step in steps if str((step or {}).get("status")) == "skipped")
        execution_rows.append(
            {
                "case_key": e.case_key,
                "title": case.title if case else "",
                "category": case.category if case else "",
                "status": e.status,
                "http_status": e.http_status,
                "duration_ms": round(e.duration_ms, 1),
                "expected": effective_expected,
                "request": effective_request,
                "request_excerpt": e.request_excerpt or "",
                "response_excerpt": e.response_excerpt,
                "assertion_message": e.assertion_message,
                "steps": steps,
            }
        )

    defect_rows = []
    for d in defects:
        case = case_by_key.get(d.case_key)
        defect_rows.append(
            {
                "case_key": d.case_key,
                "case_title": case.title if case else "",
                "category": d.category,
                "severity": d.severity,
                "title": d.title,
                "evidence": d.evidence_json or {},
                "root_cause": d.root_cause,
                "suggestion": d.suggestion,
                "confidence": d.confidence,
                "related_case_keys": getattr(d, "related_case_keys_json", None) or [d.case_key],
                "occurrence_count": int(getattr(d, "occurrence_count", 1) or 1),
                "fingerprint": getattr(d, "fingerprint", "") or "",
            }
        )

    referenced_keys: list[str] = []
    for case in cases:
        for ref in case.knowledge_refs_json or []:
            if ref not in referenced_keys:
                referenced_keys.append(ref)
    knowledge_rows = []
    if referenced_keys:
        chunk_map = {
            c.chunk_key: c for c in session.scalars(select(KbChunk).where(KbChunk.chunk_key.in_(referenced_keys))).all()
        }
        for key in referenced_keys:
            chunk = chunk_map.get(key)
            if chunk:
                knowledge_rows.append({"chunk_key": key, "heading": chunk.heading, "excerpt": chunk.content[:220]})

    timeline_rows = [
        {
            "seq": e.seq,
            "node": e.node,
            "event_type": e.event_type,
            "duration_ms": e.duration_ms,
            "payload": _summarize_event(e),
        }
        for e in events
    ]

    stats = {
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "error": errors,
        "pass_rate": round(passed / executed * 100, 1) if executed else 0.0,
        "cases_total": len(cases),
        "cases_approved": sum(1 for c in cases if c.status == "approved"),
        "defects": len(defects),
        "multi_step_cases": multi_step_cases,
        "steps_total": steps_total,
        "steps_skipped": steps_skipped,
        "requirement_total": len(requirements),
        "requirement_covered": covered,
        "requirement_coverage": round(covered / len(requirements) * 100, 1) if requirements else 0.0,
    }

    business_context: dict[str, Any] = {"available": False}
    business_record = session.get(BusinessAnalysisRecord, task.id)
    if business_record is not None:
        business_payload = business_record.payload_json or {}
        business_coverage = compute_coverage(
            business_payload,
            [
                {"id": r.req_key, "req_key": r.req_key, "title": r.title, "kind": getattr(r, "kind", None) or "functional"}
                for r in requirements
            ],
            [
                {
                    "case_key": c.case_key,
                    "title": c.title,
                    "category": c.category,
                    "requirement_ids": c.requirement_ids_json or [],
                    "business_scenario_ids": getattr(c, "business_scenario_ids_json", None) or [],
                    "status": c.status,
                    "request": c.request_json or {},
                    "expected": c.expected_json or {},
                }
                for c in cases
            ],
            [{"case_key": e.case_key, "status": e.status} for e in executions],
        )
        business_context = {
            "available": True,
            "summary": business_payload.get("summary") or business_record.summary,
            "source": business_record.source,
            "rules": business_payload.get("rules") or [],
            "transitions": business_payload.get("transitions") or [],
            "scenarios": business_payload.get("scenarios") or [],
            "entities": business_payload.get("entities") or [],
            "unmapped_requirements": business_payload.get("unmapped_requirements") or [],
            "coverage": business_coverage["dimensions"],
            "confirmation": {
                "rules": (
                    sum(1 for x in (business_payload.get("rules") or []) if isinstance(x, dict) and x.get("confirmed")),
                    len(business_payload.get("rules") or []),
                ),
                "transitions": (
                    sum(1 for x in (business_payload.get("transitions") or []) if isinstance(x, dict) and x.get("confirmed")),
                    len(business_payload.get("transitions") or []),
                ),
                "scenarios": (
                    sum(1 for x in (business_payload.get("scenarios") or []) if isinstance(x, dict) and x.get("confirmed")),
                    len(business_payload.get("scenarios") or []),
                ),
            },
        }

    target_key = getattr(task, "target_key", None) or "mock_shop"
    try:
        from backend.targets import get_adapter

        target_name = get_adapter(target_key, settings).name
    except Exception:  # noqa: BLE001
        target_name = target_key
    return {
        "task": {
            "id": task.id,
            "title": task.title,
            "status": task.status,
            "target_key": target_key,
            "target_name": target_name,
            "target_base_url": task.target_base_url,
            "model_name": getattr(task, "model_name", None) or settings.model_name,
            "created_at": _iso(task.created_at),
            # The report node runs before the runner flips the task row to completed,
            # so a still-empty finished_at is reported as the report generation time.
            "finished_at": _iso(task.finished_at or datetime.now(timezone.utc).replace(tzinfo=None)),
            "token_in": task.token_in or 0,
            "token_out": task.token_out or 0,
        },
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "stats": stats,
        "requirements": requirement_rows,
        "business": business_context,
        "cases": [
            {
                "case_key": c.case_key,
                "title": c.title,
                "category": c.category,
                "priority": c.priority,
                "requirement_ids": c.requirement_ids_json or [],
                "request": c.request_json or {},
                "expected": c.expected_json or {},
                "rationale": c.rationale,
                "status": c.status,
                "knowledge_refs": c.knowledge_refs_json or [],
            }
            for c in cases
        ],
        "executions": execution_rows,
        "defects": defect_rows,
        "knowledge_refs": knowledge_rows,
        "timeline": timeline_rows,
    }


def _summarize_event(event: TaskEvent) -> str:
    payload = event.payload_json or {}
    if event.event_type == "llm_call":
        return f"mode={payload.get('mode')} attempt={payload.get('attempt')} ok={payload.get('ok')} tokens_in={payload.get('tokens_in', 0)} tokens_out={payload.get('tokens_out', 0)}"
    if event.event_type == "node_end":
        return f"result={payload.get('summary', 'done')}"
    if event.event_type == "error":
        return str(payload.get("error", ""))[:300]
    return str(payload)[:200]


def generate_report(task_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        context = _build_context(session, task, settings)

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    markdown = env.get_template("report.md.j2").render(**context)
    html = env.get_template("report.html.j2").render(**context)

    report_dir = Path(settings.reports_dir) / task_id
    report_dir.mkdir(parents=True, exist_ok=True)
    md_path = report_dir / "report.md"
    html_path = report_dir / "report.html"
    md_path.write_text(markdown, encoding="utf-8")
    html_path.write_text(html, encoding="utf-8")
    update_task(task_id, report_path=str(md_path))
    return {"md_path": str(md_path), "html_path": str(html_path), "markdown": markdown, "html": html, "context": context}