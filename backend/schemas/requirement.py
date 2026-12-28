from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Rule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    text: str

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"id": "", "text": data}
        return data


class RequirementItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    title: str
    description: str = ""
    kind: Literal["functional", "non_functional"] = "functional"
    priority: Literal["P0", "P1", "P2"] = "P1"
    rules: list[Rule] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)

    @field_validator("priority", mode="before")
    @classmethod
    def _priority(cls, value: Any) -> str:
        text = str(value or "P1").upper().strip()
        return text if text in {"P0", "P1", "P2"} else "P1"

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, value: Any) -> str:
        text = str(value or "functional").strip().lower().replace("-", "_").replace(" ", "_")
        if text in {"non_functional", "nonfunctional", "nfr", "quality", "quality_attribute"}:
            return "non_functional"
        return "functional"

    @field_validator("rules", "acceptance_criteria", "ambiguities", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return list(value)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "title" not in data:
                data["title"] = data.get("name") or data.get("description") or "Requirement"
            if "description" not in data:
                data["description"] = data.get("details") or data.get("title") or ""
            if "kind" not in data:
                data["kind"] = data.get("requirement_type") or data.get("type") or data.get("category") or "functional"
        return data


class RequirementAnalysis(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    requirements: list[RequirementItem] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _unwrap(cls, data: Any) -> Any:
        if isinstance(data, list):
            return {"summary": "", "requirements": data}
        if isinstance(data, dict) and "requirements" not in data:
            if isinstance(data.get("items"), list):
                return {"summary": data.get("summary", ""), "requirements": data["items"]}
        return data