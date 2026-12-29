from __future__ import annotations

from typing import Any

from backend.agents.llm import LLMClient, LLMResult
from backend.agents.prompts import load_prompt
from backend.schemas.review import ReviewIssue, ReviewResult


def review_cases(
    llm: LLMClient,
    requirements: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    coverage: dict[str, Any],
    target_key: str,
    review_feedback: str = "",
    validation_report: dict[str, Any] | None = None,
    required_min_cases: int = 0,
) -> LLMResult:
    compact_cases = []
    for c in cases:
        req = c.get("request") or {}
        exp = c.get("expected") or {}
        steps = c.get("steps") or []
        compact_case = {
            "case_key": c.get("case_key"),
            "title": c.get("title"),
            "requirement_ids": c.get("requirement_ids"),
            "category": c.get("category"),
            "method": req.get("method") if not steps else "MULTI_STEP",
            "path": req.get("path") if not steps else " -> ".join(
                f"{str((s.get('request') or {}).get('method') or '').upper()} {str((s.get('request') or {}).get('path') or '')}".strip()
                for s in steps
            ),
            "path_params": req.get("path_params"),
            "headers": req.get("headers"),
            "body": req.get("json"),
            "expected": exp,
            "knowledge_refs": c.get("knowledge_refs"),
        }
        if steps:
            compact_case["steps"] = [
                {
                    "step_id": s.get("step_id"),
                    "depends_on": s.get("depends_on"),
                    "method": (s.get("request") or {}).get("method"),
                    "path": (s.get("request") or {}).get("path"),
                    "extract": s.get("extract") or [],
                    "expected": s.get("expected") or {},
                }
                for s in steps
            ]
        compact_cases.append(compact_case)
    validation_summary = {}
    if validation_report:
        validation_summary = {
            "raw_count": validation_report.get("raw_count"),
            "valid_count": validation_report.get("valid_count"),
            "rejected": validation_report.get("rejected", [])[:8],
            "deduplicated": validation_report.get("duplicates", [])[:8],
        }
    context = {
        "target_key": target_key,
        "requirements": [{"id": r.get("req_key") or r.get("id"), "title": r.get("title"), "kind": r.get("kind", "functional")} for r in requirements],
        "cases": compact_cases,
        "coverage": coverage,
        "required_min_cases": required_min_cases,
        "validation": validation_summary,
        "review_feedback": review_feedback,
    }
    return llm.structured(
        node="review_agent",
        schema_cls=ReviewResult,
        system_prompt=load_prompt("review_v1.md"),
        prompt_name="review_v1.md",
        context=context,
        num_predict=520,
    )


def deterministic_review(
    requirements: list[dict[str, Any]],
    coverage: dict[str, Any],
    required_min_cases: int = 0,
    validation_report: dict[str, Any] | None = None,
) -> ReviewResult:
    """Purely deterministic quality gate; no LLM. Issues block approval/execution."""
    missing = list(coverage.get("missing_requirement_ids") or [])
    case_count = int(coverage.get("case_count") or 0)
    issues: list[ReviewIssue] = []
    for req_id in missing:
        issues.append(
            ReviewIssue(
                case_key="",
                severity="critical",
                issue=f"需求 {req_id} 没有被任何有效用例覆盖",
                suggestion="为该需求生成至少一条有效用例",
            )
        )
    if required_min_cases and case_count < required_min_cases:
        issues.append(
            ReviewIssue(
                case_key="",
                severity="high",
                issue=f"有效用例数 {case_count} 低于最低要求 {required_min_cases}",
                suggestion="为覆盖不足的需求补充不同场景用例",
            )
        )
    for req_id, count in (coverage.get("per_requirement_counts") or {}).items():
        if count < 2:
            issues.append(
                ReviewIssue(
                    case_key="",
                    severity="medium",
                    issue=f"需求 {req_id} 仅有 {count} 条用例",
                    suggestion="补充正向/异常或权限场景（若契约允许）",
                )
            )
    if validation_report:
        rejected = validation_report.get("rejected") or []
        if rejected:
            issues.append(
                ReviewIssue(
                    case_key="",
                    severity="medium",
                    issue=f"校验阶段拒绝了 {len(rejected)} 条无效用例",
                    suggestion="修复被拒绝用例的路径/断言/占位符问题",
                )
            )
    blocking = any(i.severity in {"critical", "high"} for i in issues)
    verdict = "revise" if blocking or missing else "approve"
    score = max(0, min(100, 86 - 15 * len([i for i in issues if i.severity == "critical"]) - 8 * len([i for i in issues if i.severity == "high"]) - 3 * len([i for i in issues if i.severity == "medium"])))
    if blocking:
        summary = "确定性质量门未通过：覆盖或用例数量不足"
    elif issues:
        summary = "确定性质量门通过：有非阻断提示"
    else:
        summary = "确定性覆盖率复核：全部需求已覆盖"
    return ReviewResult(
        verdict=verdict,
        score=score,
        summary=summary,
        issues=issues,
        rejected_case_keys=[],
        missing_requirement_ids=missing,
        coverage_comment=f"covered {coverage.get('covered', 0)}/{coverage.get('total', 0)} requirements",
    )