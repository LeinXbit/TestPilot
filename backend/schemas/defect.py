from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DefectCategory = Literal["product_defect", "test_case_issue", "env_issue", "unknown"]
DefectSeverity = Literal["critical", "high", "medium", "low"]


class DefectEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore")

    expected: str
    actual: str
    rule_ref: str = ""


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