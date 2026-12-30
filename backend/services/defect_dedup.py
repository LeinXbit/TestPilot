"""Deterministic defect de-duplication helpers.

Multiple failing cases can expose the same underlying target bug (for example,
different users or order IDs hitting the same broken authorization check).  The
fingerprint intentionally uses only stable failure semantics, never case keys or
per-run IDs, so duplicate reports collapse into one traceable defect with all
related case keys retained.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlsplit

_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def _normalize_path(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith(("http://", "https://")):
        text = urlsplit(text).path or "/"
    else:
        text = text.split("?", 1)[0].split("#", 1)[0]
    if not text.startswith("/"):
        text = "/" + text
    if len(text) > 1:
        text = text.rstrip("/") or "/"
    return text


def _extract_method_path(evidence: dict[str, Any]) -> tuple[str, str]:
    method = str(evidence.get("request_method") or "").strip().upper()
    path = _normalize_path(evidence.get("request_url"))
    if method and path:
        return method, path
    text = str(evidence.get("request") or "").strip()
    if text:
        first = text.splitlines()[0].strip()
        parts = first.split()
        if len(parts) >= 2 and parts[0].upper() in _HTTP_METHODS:
            return parts[0].upper(), _normalize_path(parts[1])
        if parts and parts[0].upper() in _HTTP_METHODS:
            return parts[0].upper(), ""
    return method, path


def _normalized_failure_path(path: str) -> str:
    normalized = _normalize_path(path)
    # Collapse concrete numeric path IDs to a stable placeholder.
    normalized = re.sub(r"/\d+(?=/|$)", "/{id}", normalized)
    return normalized


def _error_code_from_response(response_text: str) -> str:
    match = re.search(r'"error_code"\s*:\s*"([A-Za-z0-9_:-]+)"', response_text or "")
    return match.group(1).upper() if match else ""


def _expected_error_code(evidence: dict[str, Any]) -> str:
    explicit = str(evidence.get("expected_error_code") or "").strip().upper()
    if explicit:
        return explicit
    expected = str(evidence.get("expected") or "")
    # Evidence text commonly looks like: "HTTP 400; $.error_code eq 'INVALID_QUANTITY'".
    match = re.search(r"error_code[^'\"]{0,30}['\"]([A-Z][A-Z0-9_]{2,})['\"]", expected)
    if match:
        return match.group(1).upper()
    return ""


def defect_fingerprint(defect: dict[str, Any]) -> str:
    evidence = defect.get("evidence") or {}
    method, path = _extract_method_path(evidence)
    if not method and not path:
        request_text = str(evidence.get("request") or "")
        first = request_text.splitlines()[0].strip() if request_text else ""
        parts = first.split()
        if len(parts) >= 2:
            method, path = parts[0].upper(), _normalized_failure_path(parts[1])
        elif len(parts) == 1 and parts[0].isupper():
            method = parts[0]
    error_code = str(evidence.get("error_code") or "").upper() or _error_code_from_response(
        str(evidence.get("response") or "")
    )
    parts = [
        str(defect.get("category") or "unknown").lower(),
        method.upper(),
        _normalized_failure_path(path) if path else "",
        str(evidence.get("expected_status") if evidence.get("expected_status") is not None else ""),
        str(evidence.get("response_status") if evidence.get("response_status") is not None else ""),
        error_code,
        _expected_error_code(evidence),
    ]
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"dfp-{digest}"


def deduplicate_defects(defects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge defects with the same fingerprint; preserve first report order and all case keys."""
    merged: list[dict[str, Any]] = []
    by_fp: dict[str, dict[str, Any]] = {}
    for raw in defects:
        item = dict(raw)
        fp = defect_fingerprint(item)
        case_key = str(item.get("case_key") or "UNKNOWN")
        related = list(item.get("related_case_keys") or [])
        if case_key not in related:
            related.append(case_key)
        item["fingerprint"] = fp
        item["related_case_keys"] = related
        if fp in by_fp:
            existing = by_fp[fp]
            existing_keys = list(existing.get("related_case_keys") or [])
            for key in related:
                if key not in existing_keys:
                    existing_keys.append(key)
            existing["related_case_keys"] = existing_keys
            existing["occurrence_count"] = int(existing.get("occurrence_count") or 1) + int(
                item.get("occurrence_count") or 1
            )
            # Keep the strongest confidence / highest severity wording found for the same bug.
            existing["confidence"] = max(float(existing.get("confidence") or 0.0), float(item.get("confidence") or 0.0))
            severity_rank = {"low": 1, "medium": 2, "high": 3, "critical": 4}
            if severity_rank.get(str(item.get("severity") or ""), 0) > severity_rank.get(
                str(existing.get("severity") or ""), 0
            ):
                existing["severity"] = item.get("severity")
            continue
        item["occurrence_count"] = int(item.get("occurrence_count") or 1)
        by_fp[fp] = item
        merged.append(item)
    return merged