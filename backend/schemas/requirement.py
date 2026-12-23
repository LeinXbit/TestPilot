from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Rule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    text: str


class RequirementItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    description: str = ""
    priority: Literal["P0", "P1", "P2"] = "P1"
    rules: list[Rule] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)


class RequirementAnalysis(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str
    requirements: list[RequirementItem] = Field(min_length=1)