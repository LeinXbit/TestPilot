from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from backend.database.models import Task, TaskEvent, utcnow
from backend.database.session import session_scope
from backend.security.redaction import redact_payload


def log_event(
    task_id: str,
    node: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
    duration_ms: float | None = None,
) -> int:
    with session_scope() as session:
        max_seq = session.scalar(select(func.max(TaskEvent.seq)).where(TaskEvent.task_id == task_id)) or 0
        event = TaskEvent(
            task_id=task_id,
            seq=int(max_seq) + 1,
            node=node,
            event_type=event_type,
            payload_json=redact_payload(payload or {}),
            duration_ms=duration_ms,
        )
        session.add(event)
        task = session.get(Task, task_id)
        if task is not None:
            task.updated_at = utcnow()
        session.flush()
        return int(max_seq) + 1


def update_task(task_id: str, **fields: Any) -> None:
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            return
        for key, value in fields.items():
            if hasattr(task, key):
                setattr(task, key, value)
        task.updated_at = utcnow()


def add_tokens(task_id: str, prompt_tokens: int, completion_tokens: int) -> None:
    if not prompt_tokens and not completion_tokens:
        return
    with session_scope() as session:
        task = session.get(Task, task_id)
        if task is None:
            return
        task.token_in = (task.token_in or 0) + int(prompt_tokens)
        task.token_out = (task.token_out or 0) + int(completion_tokens)
        task.updated_at = utcnow()


def serialize_event(event: TaskEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "seq": event.seq,
        "node": event.node,
        "event_type": event.event_type,
        "payload": event.payload_json or {},
        "duration_ms": event.duration_ms,
        "created_at": _iso(event.created_at),
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None