"""Per-project artifacts shared by the workflow, REST API and MCP adapter.

All files live under ``runs/{task_id}/`` and are written atomically.  They hold
intermediate state that is intentionally not part of the relational domain
schema: cached requirement analysis, requirement-analysis job status, and the
recorded human approval decision for the MCP plugin workflow.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import Settings


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def requirement_hash(requirement_text: str) -> str:
    normalized = (requirement_text or "").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _task_dir(settings: Settings, task_id: str) -> Path:
    if not task_id or any(ch in task_id for ch in ("/", "\\", "..")):
        raise ValueError("invalid task id for artifact path")
    return Path(settings.runs_dir) / task_id


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


# ------------------------------------------------------------ requirement cache
def requirement_analysis_path(settings: Settings, task_id: str) -> Path:
    return _task_dir(settings, task_id) / "requirement_analysis.json"


def save_requirement_analysis(settings: Settings, task_id: str, requirement_text: str, analysis: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "task_id": task_id,
        "requirement_hash": requirement_hash(requirement_text),
        "saved_at": utc_iso(),
        "analysis": analysis,
    }
    _atomic_write_json(requirement_analysis_path(settings, task_id), payload)
    return payload


def load_cached_requirement_analysis(settings: Settings, task_id: str, requirement_text: str) -> dict[str, Any] | None:
    payload = _read_json(requirement_analysis_path(settings, task_id))
    if not payload:
        return None
    if payload.get("requirement_hash") != requirement_hash(requirement_text):
        return None
    analysis = payload.get("analysis")
    return analysis if isinstance(analysis, dict) else None


def requirement_analysis_info(settings: Settings, task_id: str) -> dict[str, Any] | None:
    payload = _read_json(requirement_analysis_path(settings, task_id))
    if not payload:
        return None
    analysis = payload.get("analysis") or {}
    requirements = analysis.get("requirements") if isinstance(analysis, dict) else []
    return {
        "available": True,
        "saved_at": payload.get("saved_at"),
        "requirement_hash": payload.get("requirement_hash"),
        "requirements_count": len(requirements or []),
        "summary": str((analysis or {}).get("summary") or "")[:300],
    }


# ---------------------------------------------------------- analysis job status
def analysis_job_path(settings: Settings, task_id: str) -> Path:
    return _task_dir(settings, task_id) / "requirement_analysis_job.json"


def save_analysis_job(settings: Settings, task_id: str, job: dict[str, Any]) -> dict[str, Any]:
    _atomic_write_json(analysis_job_path(settings, task_id), job)
    return job


def load_analysis_job(settings: Settings, task_id: str) -> dict[str, Any] | None:
    return _read_json(analysis_job_path(settings, task_id))


# ------------------------------------------------------------- approval record
def approval_path(settings: Settings, task_id: str) -> Path:
    return _task_dir(settings, task_id) / "approval.json"


def save_approval(
    settings: Settings,
    task_id: str,
    *,
    approved_case_ids: list[str],
    rejected_case_ids: list[str] | None = None,
    source: str = "mcp",
    note: str = "",
) -> dict[str, Any]:
    payload = {
        "task_id": task_id,
        "approved_case_ids": list(approved_case_ids),
        "rejected_case_ids": list(rejected_case_ids or []),
        "source": source,
        "note": (note or "")[:500],
        "approved_at": utc_iso(),
    }
    _atomic_write_json(approval_path(settings, task_id), payload)
    return payload


def load_approval(settings: Settings, task_id: str) -> dict[str, Any] | None:
    return _read_json(approval_path(settings, task_id))