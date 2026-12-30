from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReviewIssue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str = ""
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    issue: str
    suggestion: str = ""
    advisory: bool = False
    requirement_ids: list[str] = Field(default_factory=list)
    scenario_ids: list[str] = Field(default_factory=list)


class ReviewResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    verdict: Literal["approve", "revise", "reject"] = "approve"
    score: int = Field(default=80, ge=0, le=100)
    summary: str = ""
    issues: list[ReviewIssue] = Field(default_factory=list)
    rejected_case_keys: list[str] = Field(default_factory=list)
    missing_requirement_ids: list[str] = Field(default_factory=list)
    coverage_comment: str = ""


class SupervisorDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: Literal["continue", "retry_design", "human_review", "execute", "fail"] = "continue"
    reason: str = ""
    risk_level: Literal["low", "medium", "high"] = "low"