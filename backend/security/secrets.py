"""At-rest encryption helpers for control-plane secrets.

Secrets (LLM API keys, runtime profile env values, target credentials/headers) are
encrypted with Fernet before they are persisted.  The encryption key comes from
``SECRET_ENCRYPTION_KEY`` when set; otherwise a key is generated once in a private
file (default ``data/secret.key``).

Legacy plaintext values are accepted on read and encrypted on the next write.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from backend.config import Settings, get_settings
from backend.security.redaction import MASK, is_sensitive_key

ENC_PREFIX = "enc:v1:"


class SecretDecryptionError(RuntimeError):
    """Raised when stored secret material cannot be decrypted with the current key."""


def _write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    finally:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)


def _derive_key(material: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(material.encode("utf-8")).digest())


def _key_bytes(settings: Settings) -> bytes:
    configured = settings.secret_encryption_key.strip()
    if configured:
        try:
            Fernet(configured.encode("utf-8"))
            return configured.encode("utf-8")
        except Exception:  # noqa: BLE001 - arbitrary passphrases are hashed to a Fernet key
            return _derive_key(configured)
    path = settings.secret_key_file
    try:
        if path.exists():
            existing = path.read_text(encoding="utf-8").strip()
            if existing:
                return existing.encode("utf-8")
    except OSError:
        pass
    generated = Fernet.generate_key().decode("utf-8")
    _write_private_file(path, generated + "\n")
    return generated.encode("utf-8")


def _fernet(settings: Settings | None = None) -> Fernet:
    return Fernet(_key_bytes(settings or get_settings()))


def is_encrypted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def encrypt_secret(value: str, settings: Settings | None = None) -> str:
    if not value or value == MASK or is_encrypted(value):
        return value
    token = _fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret(value: str, settings: Settings | None = None) -> str:
    if not is_encrypted(value):
        return value
    token = value[len(ENC_PREFIX):]
    try:
        return _fernet(settings).decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretDecryptionError(
            "无法解密已保存的密钥：请确认 SECRET_ENCRYPTION_KEY 或密钥文件未被更换"
        ) from exc


def _transform_all_strings(value: Any, transform: Any) -> Any:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, dict):
        return {str(k): _transform_all_strings(v, transform) for k, v in value.items()}
    if isinstance(value, list):
        return [_transform_all_strings(item, transform) for item in value]
    return value


def encrypt_sensitive(value: Any, settings: Settings | None = None) -> Any:
    """Encrypt string values under sensitive keys, recursively."""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if is_sensitive_key(key) and item not in (None, ""):
                if isinstance(item, str):
                    result[str(key)] = encrypt_secret(item, settings)
                else:
                    result[str(key)] = _transform_all_strings(item, lambda text: encrypt_secret(text, settings))
            else:
                result[str(key)] = encrypt_sensitive(item, settings)
        return result
    if isinstance(value, list):
        return [encrypt_sensitive(item, settings) for item in value]
    return value


def decrypt_sensitive(value: Any, settings: Settings | None = None) -> Any:
    """Decrypt every encrypted string found anywhere in a JSON-like structure."""
    if isinstance(value, str):
        return decrypt_secret(value, settings) if is_encrypted(value) else value
    if isinstance(value, dict):
        return {str(k): decrypt_sensitive(v, settings) for k, v in value.items()}
    if isinstance(value, list):
        return [decrypt_sensitive(item, settings) for item in value]
    return value