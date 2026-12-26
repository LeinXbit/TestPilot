"""Task lifecycle state machine shared by REST, MCP/core and background workers.

The persisted Task status keeps the historical API names (created/running/
waiting_review/completed/failed/cancelled) and adds ``interrupted`` for a
running task whose worker lease expired (crash / host restart).  Transitions
are validated centrally and can be applied conditionally in SQL so concurrent
callers cannot move a task backwards or overwrite a terminal state.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import update

from backend.database.models import Task, utcnow
from backend.database.session import session_scope

TASK_STATUSES = (
    "created",
    "running",
    "waiting_review",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
)
ACTIVE_TASK_STATUSES = {"created", "running", "waiting_review"}
TERMINAL_TASK_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
RETRYABLE_TASK_STATUSES = {"failed", "cancelled", "interrupted"}

# Explicit transition matrix.  waiting_review -> waiting_review is used when a
# retry re-opens the human approval gate and is treated as an idempotent update.
TRANSITIONS: dict[str, set[str]] = {
    "created": {"running", "cancelled"},
    "running": {"running", "waiting_review", "completed", "failed", "cancelled", "interrupted"},
    "waiting_review": {"waiting_review", "running", "cancelled"},
    "completed": set(),
    "failed": {"running", "waiting_review"},
    "cancelled": {"running", "waiting_review"},
    "interrupted": {"running", "waiting_review"},
}

# Operation-level permissions and idempotency contract:
# - start/run: created can start; failed/cancelled/interrupted need explicit retry
# - retry: only retryable terminal statuses, one active job enforced by DB
# - cancel: idempotent for cancelled; allowed for created/running/waiting_review
# - approve/execute: only waiting_review; re-approval is idempotent
STARTABLE_TASK_STATUSES = {"created"}
CANCELLABLE_TASK_STATUSES = {"created", "running", "waiting_review"}
APPROVABLE_TASK_STATUSES = {"waiting_review"}


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(str(current or "created"), set())


def can_retry(status: str) -> bool:
    return str(status) in RETRYABLE_TASK_STATUSES


def can_cancel(status: str) -> bool:
    return str(status) in CANCELLABLE_TASK_STATUSES


def can_start(status: str) -> bool:
    return str(status) in STARTABLE_TASK_STATUSES


def ensure_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise ValueError(f"illegal task status transition: {current} -> {target}")


def transition_task(
    task_id: str,
    target_status: str,
    *,
    allowed_from: set[str] | tuple[str, ...] | None = None,
    **fields: Any,
) -> bool:
    """Atomically transition a task if its current status is permitted.

    Returns True when this caller performed the transition, False when another
    concurrent request already moved the task (no fields are written in that
    case).  This is the database-level guard behind retry/cancel/start states.
    """
    expected = set(allowed_from) if allowed_from is not None else {
        state for state, targets in TRANSITIONS.items() if target_status in targets
    }
    values: dict[str, Any] = {"status": target_status, "updated_at": utcnow()}
    for key, value in fields.items():
        if key in {"id", "status", "updated_at"}:
            continue
        values[key] = value
    with session_scope() as session:
        result = session.execute(
            update(Task)
            .where(Task.id == task_id, Task.status.in_(sorted(expected)))
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)


def transition_task_to_target(task_id: str, target_status: str, **fields: Any) -> bool:
    """Validate globally then apply a conditional transition."""
    return transition_task(task_id, target_status, **fields)


def task_status(task_id: str) -> str | None:
    with session_scope() as session:
        row = session.get(Task, task_id)
        return row.status if row is not None else None