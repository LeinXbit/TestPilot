"""Versioned storage for writable platform control-plane configuration.

Configuration namespaces (models, runtimes, ...) are append-only: every save
creates version N+1 and activates it.  A rollback creates a new version from an
older payload instead of mutating history, keeping every change auditable.

Security & concurrency:
- Secret fields inside payloads are encrypted with ``backend.security.secrets``
  before they reach SQLite; callers always receive decrypted payloads.
- Writes are serialized across processes with an OS file lock next to the SQLite
  database plus an optional ``expected_version`` optimistic check (→ 409).
- Deleting a Provider/Runtime scrubs its secret material from historical payloads
  while preserving metadata and marking versions with ``secret_scrubbed``.
"""
from __future__ import annotations

import copy
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from backend.config import get_settings
from backend.database.models import PlatformConfig
from backend.database.session import session_scope
from backend.security.secrets import ENC_PREFIX, decrypt_sensitive, encrypt_sensitive

_LOCK = threading.RLock()


class ConfigConflictError(RuntimeError):
    """Optimistic concurrency conflict for versioned configuration writes."""

    def __init__(self, namespace: str, expected: int, actual: int) -> None:
        self.namespace = namespace
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"配置 {namespace} 已被其他会话更新（期望 v{expected}，当前 v{actual}），请刷新后重试"
        )


@contextmanager
def _cross_process_lock() -> Iterator[None]:
    """Serialize config writes across processes sharing the same SQLite DB."""
    try:
        db_path = get_settings().sqlite_path
    except Exception:  # noqa: BLE001
        db_path = Path("testpilot.db")
    lock_path = db_path.with_name(db_path.name + ".config.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")
    except OSError:
        yield
        return
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"0")
                handle.flush()
            deadline = time.monotonic() + 15.0
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("获取配置写锁超时，请稍后重试")
                    time.sleep(0.05)
            try:
                yield
            finally:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _contains_encrypted(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith(ENC_PREFIX)
    if isinstance(value, dict):
        return any(_contains_encrypted(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_encrypted(v) for v in value)
    return False


def _secrets_scrubbed(raw_payload: Any) -> bool:
    if not isinstance(raw_payload, dict):
        return False
    profiles = raw_payload.get("profiles")
    if not isinstance(profiles, dict):
        return False
    return any(isinstance(profile, dict) and profile.get("secret_scrubbed") for profile in profiles.values())


def load_active_payload(namespace: str) -> tuple[dict[str, Any] | None, int]:
    """Return decrypted (payload, version) of the active configuration, or (None, 0)."""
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
            raw = copy.deepcopy(row.payload_json or {})
            return decrypt_sensitive(raw), int(row.version)
    except OperationalError:
        # Table is created by init_db(); early callers (unit tests on Settings only)
        # simply fall back to environment configuration.
        return None, 0


def save_config_version(
    namespace: str,
    payload: dict[str, Any],
    summary: str = "",
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Persist a new active version atomically and return its metadata."""
    encrypted = encrypt_sensitive(copy.deepcopy(payload or {}))
    with _LOCK:
        with _cross_process_lock():
            try:
                with session_scope() as session:
                    max_version = int(
                        session.scalar(
                            select(func.max(PlatformConfig.version)).where(PlatformConfig.namespace == namespace)
                        )
                        or 0
                    )
                    if expected_version is not None and int(expected_version) != max_version:
                        raise ConfigConflictError(namespace, int(expected_version), max_version)
                    session.execute(
                        update(PlatformConfig)
                        .where(PlatformConfig.namespace == namespace, PlatformConfig.active.is_(True))
                        .values(active=False)
                    )
                    row = PlatformConfig(
                        namespace=namespace,
                        version=max_version + 1,
                        payload_json=encrypted,
                        summary=(summary or "")[:300],
                        active=True,
                    )
                    session.add(row)
                    session.flush()
                    return {
                        "namespace": namespace,
                        "version": row.version,
                        "summary": row.summary,
                        "created_at": _iso(row.created_at),
                    }
            except IntegrityError as exc:
                raise ConfigConflictError(namespace, int(expected_version or 0), 0) from exc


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
                    "secrets_encrypted": _contains_encrypted(row.payload_json),
                    "secrets_scrubbed": _secrets_scrubbed(row.payload_json),
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]
    except OperationalError:
        return []


def rollback_config_version(
    namespace: str,
    version: int,
    note: str = "",
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Copy target_version payload into a new active version (history is immutable)."""
    with session_scope() as session:
        target = session.get(PlatformConfig, {"namespace": namespace, "version": int(version)})
        if target is None:
            raise KeyError(f"{namespace} v{version} not found")
        # Stored payload is already encrypted; save_config_version keeps ciphertext as-is.
        payload = copy.deepcopy(target.payload_json or {})
        target_version = int(target.version)
    summary = f"回滚至 v{target_version}" + (f"：{note}" if note else "")
    meta = save_config_version(namespace, payload, summary, expected_version=expected_version)
    meta["rolled_back_to"] = target_version
    return meta


def scrub_profile_secrets(namespace: str, profile_name: str, fields: tuple[str, ...]) -> int:
    """Remove secret material for a deleted profile across all stored versions.

    This is the only mutation of historical payloads: summaries and non-secret
    metadata remain auditable, affected profiles are flagged ``secret_scrubbed``.
    """
    with _LOCK:
        with _cross_process_lock():
            with session_scope() as session:
                rows = session.scalars(
                    select(PlatformConfig).where(PlatformConfig.namespace == namespace)
                ).all()
                count = 0
                for row in rows:
                    raw = copy.deepcopy(row.payload_json or {})
                    profiles = raw.get("profiles") if isinstance(raw, dict) else None
                    if not isinstance(profiles, dict):
                        continue
                    profile = profiles.get(profile_name)
                    if not isinstance(profile, dict):
                        continue
                    changed = False
                    for field in fields:
                        if field == "env":
                            if profile.get("env"):
                                profile["env"] = {}
                                changed = True
                        elif profile.get(field):
                            profile[field] = ""
                            changed = True
                    if changed:
                        profile["secret_scrubbed"] = True
                        profiles[profile_name] = profile
                        raw["profiles"] = profiles
                        row.payload_json = raw
                        count += 1
                return count