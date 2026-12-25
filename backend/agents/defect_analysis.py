from __future__ import annotations

import json
from typing import Any

from backend.agents.failure_classifier import FAILURE_CATEGORIES, normalize_category
from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.defect import Defect, DefectEvidence

_SEVERITY_ORDER = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def _request_text(evidence: dict[str, Any]) -> str:
    method = evidence.get("request_method") or ""
    url = evidence.get("request_url") or ""
    headers = evidence.get("request_headers") or {}
    body = evidence.get("request_body")
    lines = [f"{method} {url}".strip()]
    if headers:
        lines.append("Headers: " + json.dumps(headers, ensure_ascii=False, default=str)[:500])
    if body not in (None, "", {}):
        lines.append("Body: " + json.dumps(body, ensure_ascii=False, default=str)[:500])
    return "\n".join(lines)


def _response_text(evidence: dict[str, Any]) -> str:
    status = evidence.get("response_status")
    body = str(evidence.get("response_body") or "")
    prefix = f"HTTP {status}" if status is not None else "无 HTTP 响应"
    return f"{prefix} {body}".strip()[:1600]


def deterministic_defect(preliminary: dict[str, Any]) -> Defect:
    """Build a complete defect straight from deterministic classification (no LLM needed)."""
    evidence = preliminary.get("evidence") or {}
    req_id = str(preliminary.get("requirement_id") or evidence.get("requirement_id") or "")
    category = normalize_category(preliminary.get("category"))
    if category not in FAILURE_CATEGORIES:
        category = "unknown"
    rule_ref = ", ".join(str(x) for x in ([req_id] if req_id else []))
    return Defect(
        case_key=str(preliminary.get("case_key") or "UNKNOWN"),
        category=category,  # type: ignore[arg-type]
        severity=str(preliminary.get("severity") or "medium"),  # type: ignore[arg-type]
        title=str(preliminary.get("title") or "用例执行失败"),
        evidence=DefectEvidence(
            expected=str(evidence.get("expected") or ""),
            actual=str(evidence.get("actual") or ""),
            rule_ref=rule_ref,
            request=_request_text(evidence),
            response=_response_text(evidence),
            requirement_id=req_id,
            failure_type=category,
            classification_basis=str(preliminary.get("classification_basis") or evidence.get("classification_basis") or ""),
            expected_status=evidence.get("expected_status"),
            response_status=evidence.get("response_status"),
        ),
        root_cause=str(preliminary.get("root_cause") or ""),
        suggestion=str(preliminary.get("suggestion") or ""),
        confidence=float(preliminary.get("confidence") or 0.5),
    )


def merge_preliminary(defect: Defect, preliminary: dict[str, Any]) -> Defect:
    """Ground an LLM defect explanation on the deterministic classification and evidence."""
    evidence = preliminary.get("evidence") or {}
    req_id = str(preliminary.get("requirement_id") or evidence.get("requirement_id") or "")
    prelim_category = normalize_category(preliminary.get("category"))
    llm_category = normalize_category(defect.category)
    if prelim_category != "unknown":
        category = prelim_category
    else:
        category = llm_category
    if category not in FAILURE_CATEGORIES:
        category = "unknown"
    severity = str(preliminary.get("severity") or defect.severity)
    if prelim_category == "test_case_issue":
        # A bad test case is never a high-severity product defect.
        severity = "low"
    elif prelim_category == "unknown" and _SEVERITY_ORDER.get(defect.severity, 0) > _SEVERITY_ORDER.get(severity, 0):
        severity = defect.severity
    if prelim_category != "unknown":
        # Deterministic classification/severity/root-cause is authoritative; the LLM
        # only supplies wording when deterministic evidence is unavailable.
        title = str(preliminary.get("title") or "").strip() or defect.title.strip() or "用例执行失败"
        root_cause = str(preliminary.get("root_cause") or "").strip() or defect.root_cause.strip()
        suggestion = str(preliminary.get("suggestion") or "").strip() or defect.suggestion.strip()
    else:
        title = defect.title.strip() or str(preliminary.get("title") or "用例执行失败")
        root_cause = defect.root_cause.strip() or str(preliminary.get("root_cause") or "")
        suggestion = defect.suggestion.strip() or str(preliminary.get("suggestion") or "")
    confidence = max(float(defect.confidence or 0.0), float(preliminary.get("confidence") or 0.0))
    rule_ref = str(evidence.get("rule_ref") or defect.evidence.rule_ref or ", ".join(str(x) for x in ([req_id] if req_id else [])))
    merged_evidence = DefectEvidence(
        expected=str(evidence.get("expected") or defect.evidence.expected or ""),
        actual=str(evidence.get("actual") or defect.evidence.actual or ""),
        rule_ref=rule_ref,
        request=_request_text(evidence) or defect.evidence.request,
        response=_response_text(evidence) or defect.evidence.response,
        requirement_id=req_id,
        failure_type=category,
        classification_basis=str(preliminary.get("classification_basis") or evidence.get("classification_basis") or ""),
        expected_status=evidence.get("expected_status"),
        response_status=evidence.get("response_status"),
    )
    return defect.model_copy(
        update={
            "category": category,
            "severity": severity,
            "title": title,
            "root_cause": root_cause,
            "suggestion": suggestion,
            "confidence": round(min(1.0, max(0.0, confidence)), 2),
            "evidence": merged_evidence,
        }
    )


def analyze_defect(
    llm: LLMClient,
    case: dict[str, Any],
    execution: dict[str, Any],
    requirements: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    preliminary: dict[str, Any] | None = None,
    endpoint: dict[str, Any] | None = None,
) -> LLMResult:
    ids = set(case.get("requirement_ids") or [])
    related_requirements = [
        r for r in requirements if not ids or r.get("req_key") in ids or r.get("id") in ids
    ] or requirements
    context = {
        "case": {
            "case_key": case.get("case_key"),
            "title": case.get("title"),
            "requirement_ids": case.get("requirement_ids"),
            "request": case.get("request"),
            "expected": case.get("expected"),
            "rationale": case.get("rationale", ""),
        },
        "execution": {
            "status": execution.get("status"),
            "http_status": execution.get("http_status"),
            "request_excerpt": (execution.get("request_excerpt") or "")[:1500],
            "response_excerpt": (execution.get("response_excerpt") or "")[:2000],
            "assertion_message": execution.get("assertion_message"),
        },
        "preliminary_classification": preliminary or {},
        "endpoint_contract": endpoint or {},
        "requirements": related_requirements,
        "knowledge_chunks": [
            {"chunk_id": c["chunk_key"], "heading": c.get("heading", ""), "content": c["content"]}
            for c in chunks
        ],
    }
    return llm.structured(
        node="defect_analysis_agent",
        schema_cls=Defect,
        system_prompt=load_prompt("defect_v1.md"),
        prompt_name="defect_v1.md",
        context=context,
        num_predict=320,
    )