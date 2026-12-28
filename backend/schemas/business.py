from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    return list(value)


def _clamp_confidence(value: Any, default: float = 0.8) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(1.0, number))


class BusinessEntity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str
    description: str = ""
    key_attributes: list[str] = Field(default_factory=list)
    source_ref: str = ""
    confidence: float = 0.8

    @field_validator("key_attributes", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[str]:
        return [str(v) for v in _as_list(value)]

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "name" not in data:
                data["name"] = data.get("title") or data.get("entity") or "Entity"
            if "key_attributes" not in data:
                data["key_attributes"] = data.get("attributes") or []
        return data


class EntityRelation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    source: str
    target: str
    kind: str = "association"
    description: str = ""
    source_ref: str = ""
    confidence: float = 0.8

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "source" not in data:
                data["source"] = data.get("from") or data.get("source_entity") or "User"
            if "target" not in data:
                data["target"] = data.get("to") or data.get("target_entity") or "Order"
            if "kind" not in data:
                data["kind"] = data.get("type") or data.get("relation") or "association"
        return data


class BusinessRule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    statement: str
    kind: Literal["validation", "authorization", "business_rule", "state_transition", "constraint"] = "business_rule"
    requirement_ids: list[str] = Field(default_factory=list)
    entity_ids: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[str] = Field(default_factory=list)
    source_ref: str = ""
    provenance: Literal["requirement", "api_contract", "inferred", "human_confirmed"] = "requirement"
    confidence: float = 0.85
    confirmed: bool = False
    confirmed_at: str | None = None
    confirmed_by: str = ""

    @field_validator("requirement_ids", "entity_ids", "preconditions", "postconditions", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[str]:
        return [str(v) for v in _as_list(value)]

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, value: Any) -> str:
        text = str(value or "business_rule").lower().strip().replace("-", "_").replace(" ", "_")
        if text in {"validation", "authorization", "business_rule", "state_transition", "constraint"}:
            return text
        if text in {"permission", "auth", "security"}:
            return "authorization"
        if text in {"state", "transition"}:
            return "state_transition"
        return "business_rule"

    @field_validator("provenance", mode="before")
    @classmethod
    def _provenance(cls, value: Any) -> str:
        text = str(value or "requirement").lower().strip().replace("-", "_").replace(" ", "_")
        if text in {"requirement", "api_contract", "inferred", "human_confirmed"}:
            return text
        if text in {"contract", "openapi"}:
            return "api_contract"
        if text in {"llm", "model"}:
            return "inferred"
        return "requirement"

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value, 0.85)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"statement": data}
        if isinstance(data, dict):
            data = dict(data)
            if "statement" not in data:
                data["statement"] = data.get("text") or data.get("description") or data.get("rule") or "Business rule"
            if "requirement_ids" not in data:
                data["requirement_ids"] = data.get("requirements") or data.get("requirement_id") or []
            if "provenance" not in data:
                data["provenance"] = data.get("source") or "requirement"
            if "source_ref" not in data:
                data["source_ref"] = data.get("reference") or ""
        return data


class StateTransition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    entity: str
    from_state: str
    action: str
    to_state: str
    transition_kind: Literal["normal", "illegal"] = "normal"
    guard: str = ""
    expected_outcome: str = ""
    api_operation: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)
    source_ref: str = ""
    confidence: float = 0.85
    confirmed: bool = False
    confirmed_at: str | None = None
    confirmed_by: str = ""

    @field_validator("requirement_ids", "rule_ids", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[str]:
        return [str(v) for v in _as_list(value)]

    @field_validator("transition_kind", mode="before")
    @classmethod
    def _kind(cls, value: Any) -> str:
        text = str(value or "normal").lower().strip()
        return "illegal" if text in {"illegal", "invalid", "forbidden", "exception", "rejected"} else "normal"

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value, 0.85)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "entity" not in data:
                data["entity"] = data.get("entity_id") or data.get("entity_name") or "Entity"
            if "from_state" not in data:
                data["from_state"] = data.get("from") or data.get("source_state") or ""
            if "to_state" not in data:
                data["to_state"] = data.get("to") or data.get("target_state") or ""
            if "action" not in data:
                data["action"] = data.get("name") or data.get("event") or "transition"
            if "transition_kind" not in data:
                data["transition_kind"] = data.get("kind") or data.get("type") or "normal"
            if "api_operation" not in data:
                data["api_operation"] = data.get("api") or data.get("operation") or ""
            if "requirement_ids" not in data:
                data["requirement_ids"] = data.get("requirements") or []
            if "rule_ids" not in data:
                data["rule_ids"] = data.get("rules") or []
        return data


class BusinessAction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str
    entity: str = ""
    api_operation: str = ""
    description: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)
    source_ref: str = ""
    confidence: float = 0.85

    @field_validator("requirement_ids", "rule_ids", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[str]:
        return [str(v) for v in _as_list(value)]

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value, 0.85)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "name" not in data:
                data["name"] = data.get("title") or data.get("description") or "Action"
            if "entity" not in data:
                data["entity"] = data.get("entity_id") or data.get("entity_name") or ""
            if "api_operation" not in data:
                data["api_operation"] = data.get("operation") or data.get("api") or ""
            if "requirement_ids" not in data:
                data["requirement_ids"] = data.get("requirements") or []
            if "rule_ids" not in data:
                data["rule_ids"] = data.get("rules") or []
        return data


class ScenarioStep(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order: int = 1
    action: str
    api_operation: str = ""
    expected_outcome: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"action": data}
        if isinstance(data, dict):
            data = dict(data)
            if "action" not in data:
                data["action"] = data.get("name") or data.get("step") or data.get("description") or "step"
            if "expected_outcome" not in data:
                data["expected_outcome"] = data.get("expected") or ""
        return data


class BusinessScenario(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    title: str
    kind: Literal["normal", "exception", "boundary", "permission", "authentication", "state_transition", "security"] = "normal"
    description: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)
    transition_ids: list[str] = Field(default_factory=list)
    api_operations: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    steps: list[ScenarioStep] = Field(default_factory=list)
    expected_outcomes: list[str] = Field(default_factory=list)
    source_ref: str = ""
    source: str = "llm"
    confidence: float = 0.85
    confirmed: bool = False
    confirmed_at: str | None = None
    confirmed_by: str = ""

    @field_validator(
        "requirement_ids", "rule_ids", "transition_ids", "api_operations", "preconditions", "steps", "expected_outcomes",
        mode="before",
    )
    @classmethod
    def _listify(cls, value: Any) -> list[Any]:
        return _as_list(value)

    @field_validator("kind", mode="before")
    @classmethod
    def _kind(cls, value: Any) -> str:
        text = str(value or "normal").lower().strip().replace("-", "_").replace(" ", "_")
        mapping = {
            "positive": "normal", "happy": "normal", "happy_path": "normal",
            "negative": "exception", "error": "exception", "invalid": "exception",
            "auth": "authentication", "unauthorized": "authentication",
            "forbidden": "permission", "authorization": "permission",
            "state": "state_transition", "transition": "state_transition",
            "edge": "boundary", "limit": "boundary",
        }
        text = mapping.get(text, text)
        allowed = {"normal", "exception", "boundary", "permission", "authentication", "state_transition", "security"}
        return text if text in allowed else "normal"

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: Any) -> float:
        return _clamp_confidence(value, 0.85)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "title" not in data:
                data["title"] = data.get("name") or data.get("description") or "Scenario"
            if "kind" not in data:
                data["kind"] = data.get("type") or data.get("category") or "normal"
            if "requirement_ids" not in data:
                data["requirement_ids"] = data.get("requirements") or []
            if "rule_ids" not in data:
                data["rule_ids"] = data.get("rules") or []
            if "transition_ids" not in data:
                data["transition_ids"] = data.get("transitions") or []
            if "api_operations" not in data:
                data["api_operations"] = data.get("operations") or data.get("apis") or []
            if "expected_outcomes" not in data:
                data["expected_outcomes"] = data.get("expected") or data.get("expected_outcome") or []
        return data


class BusinessAnalysis(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    entities: list[BusinessEntity] = Field(default_factory=list)
    relations: list[EntityRelation] = Field(default_factory=list)
    rules: list[BusinessRule] = Field(default_factory=list)
    transitions: list[StateTransition] = Field(default_factory=list)
    actions: list[BusinessAction] = Field(default_factory=list)
    scenarios: list[BusinessScenario] = Field(default_factory=list)
    unmapped_requirements: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)

    @field_validator("entities", "relations", "rules", "transitions", "actions", "scenarios", "unmapped_requirements", "gaps", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[Any]:
        return _as_list(value)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, list):
            return {"scenarios": data}
        if isinstance(data, dict):
            data = dict(data)
            if "state_machine" in data and "transitions" not in data:
                sm = data.get("state_machine")
                if isinstance(sm, dict):
                    data["transitions"] = sm.get("transitions") or []
                elif isinstance(sm, list):
                    data["transitions"] = sm
            if "business_rules" in data and "rules" not in data:
                data["rules"] = data.get("business_rules")
            if "business_scenarios" in data and "scenarios" not in data:
                data["scenarios"] = data.get("business_scenarios")
            if "business_actions" in data and "actions" not in data:
                data["actions"] = data.get("business_actions")
        return data