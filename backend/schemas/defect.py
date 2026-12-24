from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Canonical categories according to the quality contract.  Legacy names are still
# accepted at schema level so older prompts/models do not break validation; the
# workflow normalises them to canonical values before persisting.
DefectCategory = Literal[
    "target_bug",
    "executor_issue",
    "environment_issue",
    "test_case_issue",
    "unknown",
    "product_defect",
    "env_issue",
]
DefectSeverity = Literal["critical", "high", "medium", "low"]


class DefectEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore")

    expected: str = ""
    actual: str = ""
    rule_ref: str = ""
    request: str = ""
    response: str = ""
    requirement_id: str = ""
    failure_type: str = ""
    classification_basis: str = ""
    expected_status: int | None = None
    response_status: int | None = None


class Defect(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str
    category: DefectCategory = "unknown"
    severity: DefectSeverity = "medium"
    title: str
    evidence: DefectEvidence
    root_cause: str = ""
    suggestion: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class DefectList(BaseModel):
    model_config = ConfigDict(extra="ignore")

    defects: list[Defect] = Field(default_factory=list)