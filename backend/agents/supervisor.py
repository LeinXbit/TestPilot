"""Supervisor agent: owns stage routing, repair budgets and quality gates.

Kept deterministic by design: the supervisor makes auditable decisions from
validated artefacts (coverage, rejection reasons, execution evidence) while the
LLM agents handle language-centric work.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Action = Literal["continue", "retry_design", "human_review", "execute", "fail"]


@dataclass
class SupervisorDecision:
    action: Action
    reason: str
    risk_level: Literal["low", "medium", "high"] = "low"
    metadata: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "reason": self.reason,
            "risk_level": self.risk_level,
            "metadata": self.metadata or {},
        }


class SupervisorAgent:
    def __init__(self, max_design_repair: int = 2, max_review_repair: int = 1) -> None:
        self.max_design_repair = max_design_repair
        self.max_review_repair = max_review_repair

    def after_post_validate(
        self,
        valid_count: int,
        rejected_count: int,
        repair_count: int,
    ) -> SupervisorDecision:
        if valid_count == 0:
            if repair_count <= self.max_design_repair:
                return SupervisorDecision(
                    action="retry_design",
                    reason=f"0 valid cases after validation ({rejected_count} rejected); retry {repair_count}/{self.max_design_repair}",
                    risk_level="high",
                    metadata={"repair_count": repair_count, "rejected_count": rejected_count},
                )
            return SupervisorDecision(action="fail", reason="no executable cases passed deterministic validation", risk_level="high")
        return SupervisorDecision(
            action="continue",
            reason=f"{valid_count} valid cases, {rejected_count} rejected; routing to review agent",
            risk_level="medium" if rejected_count else "low",
            metadata={"valid_count": valid_count, "rejected_count": rejected_count},
        )

    def after_review(
        self,
        *,
        total_cases: int,
        missing_requirement_ids: list[str],
        review_repair_count: int,
        review_verdict: str,
        required_min_cases: int = 0,
        blocking_issues: list[str] | None = None,
    ) -> SupervisorDecision:
        if total_cases == 0:
            return SupervisorDecision(action="fail", reason="no cases after review", risk_level="high")
        issues = list(blocking_issues or [])
        if missing_requirement_ids:
            issues.append(f"uncovered requirements: {', '.join(missing_requirement_ids)}")
        if required_min_cases and total_cases < required_min_cases:
            issues.append(f"only {total_cases} valid cases, minimum is {required_min_cases}")
        needs_repair = bool(issues) or review_verdict in {"revise", "reject"}
        if needs_repair and review_repair_count < self.max_review_repair:
            reason = "; ".join(issues[:4]) or f"reviewer verdict={review_verdict}"
            return SupervisorDecision(
                action="retry_design",
                reason=f"quality gate requires revision: {reason}",
                risk_level="high" if issues else "medium",
                metadata={
                    "missing_requirement_ids": missing_requirement_ids,
                    "required_min_cases": required_min_cases,
                    "total_cases": total_cases,
                    "review_verdict": review_verdict,
                    "blocking_issues": issues,
                },
            )
        if issues:
            # Never release or auto-approve a task whose hard quality gate still fails.
            return SupervisorDecision(
                action="fail",
                reason="quality gate failed after repair budget: " + "; ".join(issues[:6]),
                risk_level="high",
                metadata={"blocking_issues": issues, "review_verdict": review_verdict},
            )
        return SupervisorDecision(
            action="human_review",
            reason=f"quality gate passed with {total_cases} cases; review verdict={review_verdict}",
            risk_level="low" if review_verdict == "approve" else "medium",
            metadata={"required_min_cases": required_min_cases, "review_verdict": review_verdict},
        )

    def after_human_gate(self, approved: int, rejected: int, auto_approve: bool) -> SupervisorDecision:
        if approved > 0:
            return SupervisorDecision(
                action="execute",
                reason=f"{approved} cases approved" + (f", {rejected} rejected" if rejected else "") + (" (auto policy)" if auto_approve else ""),
                risk_level="low",
            )
        return SupervisorDecision(action="fail", reason="所有用例均被驳回，未执行测试", risk_level="low")