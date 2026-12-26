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


# --------------------------------------------------------------- free-text redaction
# Used before persisting request/response excerpts, LLM raw outputs, local Trace JSONL
# and Langfuse observations.  Key-based masking cannot catch secrets embedded in prose,
# headers or JSON strings, so pattern-based redaction complements it.
_SAFE_USAGE_KEYS = {
    "token_in",
    "token_out",
    "tokens_in",
    "tokens_out",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "max_tokens",
    "token_count",
}

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization schemes (Bearer / Basic)
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 ***"),
    # Provider API keys and Langfuse public/secret keys
    (re.compile(r"\b(?:sk|pk|rk)-(?:lf-)?[A-Za-z0-9_-]{8,}\b"), "***"),
    # JWT tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b"), "***"),
    # Credentials embedded in URLs
    (re.compile(r"(https?://)([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE), r"\1***@"),
    # JSON / Python-dict style secret fields embedded inside strings
    (
        re.compile(
            r"(?i)([\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|token|password|passwd|secret|client[_-]?secret|authorization|proxy-authorization|cookie|set-cookie)[\"']?\s*[:=]\s*[\"'])([^\"']{3,})([\"'])"
        ),
        r"\1***\3",
    ),
    # Query-string secrets
    (re.compile(r"(?i)([?&](?:api[_-]?key|token|access_token|password|secret)=)([^&\s]{3,})"), r"\1***"),
    # Key: value plain-text secret lines (e.g. logs)
    (
        re.compile(
            r"(?im)^(\s*(?:api[_-]?key|token|password|passwd|secret|authorization|cookie)\s*[:=]\s*)(\S.{2,})$"
        ),
        r"\1***",
    ),
)


def redact_secrets(text: str) -> str:
    """Redact common secret shapes from free-form text."""
    result = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def _secret_field(key: Any, value: Any) -> bool:
    if isinstance(value, (int, float, bool)) or value is None:
        return False
    lower = str(key or "").lower()
    if lower in _SAFE_USAGE_KEYS:
        return False
    return is_sensitive_key(key)


def redact_payload(value: Any) -> Any:
    """Recursively mask sensitive keys and redact secret patterns in strings."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            if _secret_field(key, item) and item not in (None, ""):
                cleaned[key] = MASK
            else:
                cleaned[key] = redact_payload(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_payload(item) for item in value]
    return value