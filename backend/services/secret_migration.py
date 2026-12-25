"""One-way migration that encrypts legacy plaintext control-plane secrets."""
from __future__ import annotations

from sqlalchemy import select

from backend.database.models import PlatformConfig, TestTarget
from backend.database.session import session_scope
from backend.security.secrets import encrypt_sensitive


def encrypt_legacy_secrets() -> dict[str, int]:
    """Encrypt plaintext secrets already stored in SQLite; safe to run repeatedly."""
    configs = 0
    targets = 0
    with session_scope() as session:
        for row in session.scalars(select(PlatformConfig)).all():
            original = row.payload_json or {}
            encrypted = encrypt_sensitive(original)
            if encrypted != original:
                row.payload_json = encrypted
                configs += 1
        for row in session.scalars(select(TestTarget)).all():
            changed = False
            original_auth = row.auth_config_json or {}
            encrypted_auth = encrypt_sensitive(original_auth)
            if encrypted_auth != original_auth:
                row.auth_config_json = encrypted_auth
                changed = True
            original_headers = row.headers_json or {}
            encrypted_headers = encrypt_sensitive(original_headers)
            if encrypted_headers != original_headers:
                row.headers_json = encrypted_headers
                changed = True
            if changed:
                targets += 1
    return {"config_versions_encrypted": configs, "targets_encrypted": targets}