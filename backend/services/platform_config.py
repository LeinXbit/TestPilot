"""Versioned storage for writable platform control-plane configuration.

Configuration namespaces (models, runtimes, ...) are append-only: every save
creates version N+1 and activates it.  A rollback creates a new version from an
older payload instead of mutating history, keeping every change auditable.
"""
from __future__ import annotations

import copy
import threading
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from backend.database.models import PlatformConfig
from backend.database.session import session_scope

_LOCK = threading.RLock()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def load_active_payload(namespace: str) -> tuple[dict[str, Any] | None, int]:
    """Return (payload, version) of the active configuration, or (None, 0)."""
    try:
        with session_scope() as session:
            row = session.scalars(
                select(PlatformConfig)
                .where(PlatformConfig.namespace == namespace, PlatformConfig.active.is_(True))
                .order_by(PlatformConfig.version.desc())
                .limit(1)
            ).first()
            if row is None:
                return None, 0
            return copy.deepcopy(row.payload_json or {}), int(row.version)
    except OperationalError:
        # Table is created by init_db(); early callers (unit tests on Settings only)
        # simply fall back to environment configuration.
        return None, 0


def save_config_version(namespace: str, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
    """Persist a new active version atomically and return its metadata."""
    clean = copy.deepcopy(payload or {})
    with _LOCK:
        with session_scope() as session:
            max_version = session.scalar(
                select(func.max(PlatformConfig.version)).where(PlatformConfig.namespace == namespace)
            ) or 0
            session.execute(
                update(PlatformConfig)
                .where(PlatformConfig.namespace == namespace, PlatformConfig.active.is_(True))
                .values(active=False)
            )
            row = PlatformConfig(
                namespace=namespace,
                version=int(max_version) + 1,
                payload_json=clean,
                summary=(summary or "")[:300],
                active=True,
            )
            session.add(row)
            session.flush()
            return {"namespace": namespace, "version": row.version, "summary": row.summary, "created_at": _iso(row.created_at)}


def list_config_versions(namespace: str, limit: int = 20) -> list[dict[str, Any]]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(PlatformConfig)
                .where(PlatformConfig.namespace == namespace)
                .order_by(PlatformConfig.version.desc())
                .limit(max(1, min(limit, 100)))
            ).all()
            return [
                {
                    "namespace": row.namespace,
                    "version": int(row.version),
                    "summary": row.summary,
                    "active": bool(row.active),
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]
    except OperationalError:
        return []


def rollback_config_version(namespace: str, version: int, note: str = "") -> dict[str, Any]:
    """Copy target_version payload into a new active version (history is immutable)."""
    with session_scope() as session:
        target = session.get(PlatformConfig, {"namespace": namespace, "version": int(version)})
        if target is None:
            raise KeyError(f"{namespace} v{version} not found")
        payload = copy.deepcopy(target.payload_json or {})
        target_version = int(target.version)
    summary = f"回滚至 v{target_version}" + (f"：{note}" if note else "")
    meta = save_config_version(namespace, payload, summary)
    meta["rolled_back_to"] = target_version
    return meta