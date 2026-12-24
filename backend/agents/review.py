from __future__ import annotations

from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.review import ReviewResult


def review_cases(
    llm: LLMClient,
    requirements: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    coverage: dict[str, Any],
    target_key: str,
    review_feedback: str = "",
) -> LLMResult:
    compact_cases = []
    for c in cases:
        req = c.get("request") or {}
        exp = c.get("expected") or {}
        compact_cases.append(
            {
                "case_key": c.get("case_key"),
                "title": c.get("title"),
                "requirement_ids": c.get("requirement_ids"),
                "method": req.get("method"),
                "path": req.get("path"),
                "headers": req.get("headers"),
                "body": req.get("json"),
                "expected": exp,
                "knowledge_refs": c.get("knowledge_refs"),
            }
        )
    context = {
        "target_key": target_key,
        "requirements": [{"id": r.get("req_key") or r.get("id"), "title": r.get("title")} for r in requirements],
        "cases": compact_cases,
        "coverage": coverage,
        "review_feedback": review_feedback,
    }
    return llm.structured(
        node="review_agent",
        schema_cls=ReviewResult,
        system_prompt=load_prompt("review_v1.md"),
        context=context,
        num_predict=420,
    )


def deterministic_review(requirements: list[dict[str, Any]], coverage: dict[str, Any]) -> ReviewResult:
    missing = list(coverage.get("missing_requirement_ids") or [])
    verdict = "revise" if missing else "approve"
    return ReviewResult(
        verdict=verdict,
        score=70 if missing else 86,
        summary="确定性覆盖率复核" + ("：存在未覆盖需求" if missing else "：全部需求已覆盖"),
        issues=[],
        rejected_case_keys=[],
        missing_requirement_ids=missing,
        coverage_comment=f"covered {coverage.get('covered', 0)}/{coverage.get('total', 0)} requirements",
    )