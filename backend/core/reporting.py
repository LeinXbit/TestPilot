"""Read-only test report projection for the core service facade."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.core.business import business_brief
from backend.core.requirements import analysis_job_view
from backend.core.views import approval_view, effective_approval, next_actions, phase, require_project
from backend.services import tasks as task_service
from backend.services.project_artifacts import requirement_analysis_info


def get_test_report(project_id: str, *, include_html: bool = False, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    task = require_project(project_id, settings)
    analysis_job = analysis_job_view(project_id, settings)
    analysis_info = requirement_analysis_info(settings, project_id)
    approval = effective_approval(settings, project_id, task)
    phase_name = phase(task, analysis_job, analysis_info, approval)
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
        "phase": phase_name,
        "task_status": task.get("status"),
        "report_ready": report_ready,
        "summary": task.get("stats") or {},
        "business_understanding": business_brief(project_id, settings),
        "error": task.get("error"),
        "executions": results.get("executions") or [],
        "defects": results.get("defects") or [],
        "report": {"markdown": markdown, "html": html},
        "approval": approval_view(approval),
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
        report["next_actions"] = next_actions(phase_name, task) or ["Poll get_project_status(project_id) until completed or failed."]
    return report