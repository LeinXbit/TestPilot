"""Unified redaction for secrets returned to clients or written to logs."""
from __future__ import annotations

import re
from typing import Any

MASK = "***"

_SENSITIVE_KEY_RE = re.compile(
    r"(authorization|proxy-authorization|api[-_]?key|x-api-key|token|secret|password|passwd|cookie|credential|private[-_]?key)",
    re.IGNORECASE,
)


def is_sensitive_key(key: Any) -> bool:
    return bool(_SENSITIVE_KEY_RE.search(str(key or "")))


def mask_value(value: Any) -> Any:
    """Recursively replace values under sensitive keys with ``***``."""
    if isinstance(value, dict):
        return {k: (MASK if (is_sensitive_key(k) and v not in (None, "")) else mask_value(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_value(item) for item in value]
    return value


def mask_mapping(mapping: dict[str, Any] | None) -> dict[str, Any]:
    return {
        str(k): (MASK if (is_sensitive_key(k) and v not in (None, "")) else mask_value(v))
        for k, v in dict(mapping or {}).items()
    }


def merge_masked_mapping(incoming: dict[str, Any] | None, existing: dict[str, Any] | None) -> dict[str, Any]:
    """Merge incoming config while keeping existing secrets for ``***`` placeholders."""
    merged = dict(existing or {})
    for key, value in (incoming or {}).items():
        if is_sensitive_key(key) and value == MASK:
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_masked_mapping(value, merged[key])
        else:
            merged[key] = value
    return merged