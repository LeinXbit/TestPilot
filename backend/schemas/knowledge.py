from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RetrievalQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    requirement_id: str
    query: str
    rationale: str = ""


class KnowledgePlan(BaseModel):
    model_config = ConfigDict(extra="ignore")

    queries: list[RetrievalQuery] = Field(default_factory=list)


class EvidenceGap(BaseModel):
    model_config = ConfigDict(extra="ignore")

    requirement_id: str
    missing: str
    follow_up_query: str = ""


class KnowledgeGrade(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sufficient: bool = True
    gaps: list[EvidenceGap] = Field(default_factory=list)
    summary: str = ""


class RetrievalDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: Literal["retrieve_more", "enough"] = "enough"
    queries: list[str] = Field(default_factory=list)
    reason: str = ""