from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal["positive", "negative", "boundary", "auth", "security", "permission"]
Priority = Literal["P0", "P1", "P2"]
HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
AssertionOp = Literal["eq", "ne", "in", "contains", "exists", "not_exists", "gte", "lte", "type", "min_length", "max_length", "matches"]

ALLOWED_ASSERTION_OPS: set[str] = {
    "eq", "ne", "in", "contains", "exists", "not_exists", "gte", "lte",
    "type", "min_length", "max_length", "matches",
}
_CATEGORIES = {"positive", "negative", "boundary", "auth", "security", "permission"}
_PRIORITIES = {"P0", "P1", "P2"}


class RequestSpec(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    method: HttpMethod
    path: str
    path_params: dict[str, Any] | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: dict[str, str] | None = None
    params: dict[str, Any] | None = None
    body: Any = Field(default=None, alias="json")
    form: dict[str, Any] | None = None

    @field_validator("method", mode="before")
    @classmethod
    def _method(cls, value: Any) -> str:
        return str(value or "GET").upper().strip()

    @field_validator("path", mode="before")
    @classmethod
    def _path(cls, value: Any) -> str:
        path = str(value or "").strip()
        if path and not path.startswith("/"):
            path = "/" + path
        return path

    @field_validator("cookies", mode="before")
    @classmethod
    def _cookies(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, list):
            return {}
        if isinstance(value, dict):
            return {str(k): str(v) for k, v in value.items() if v is not None}
        return value

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "json" not in data and "body" in data:
                data["json"] = data.pop("body")
            if data.get("form") and data.get("json") in (None, {}):
                data["json"] = None
            if isinstance(data.get("headers"), list):
                data["headers"] = {}
            if not data.get("headers"):
                data["headers"] = {}
            if "path_params" not in data and isinstance(data.get("pathParams"), dict):
                data["path_params"] = data["pathParams"]
        return data

    @model_validator(mode="after")
    def _single_body(self) -> "RequestSpec":
        if self.body not in (None, {}) and self.form not in (None, {}):
            raise ValueError("request cannot contain both json and form bodies")
        return self


class JsonAssertion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = "$"
    op: AssertionOp = "eq"
    value: Any = None
    coerce: Literal["integer", "number", "boolean"] | None = None

    @field_validator("path", mode="before")
    @classmethod
    def _path(cls, value: Any) -> str:
        text = str(value or "$").strip()
        return text if text.startswith("$") else "$." + text.lstrip(".")


class TestCaseExpected(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status_code: int = Field(ge=100, le=599)
    json_assertions: list[JsonAssertion] = Field(default_factory=list)
    max_duration_ms: int | None = Field(default=None, ge=1, le=600000)

    @field_validator("status_code", mode="before")
    @classmethod
    def _status(cls, value: Any) -> int:
        if isinstance(value, str):
            digits = "".join(ch for ch in value if ch.isdigit())
            if digits:
                return int(digits)
        return int(value)

    @field_validator("json_assertions", mode="before")
    @classmethod
    def _assertions(cls, value: Any) -> Any:
        return [] if value is None else value


class StepExtract(BaseModel):
    """Whitelisted JSONPath extraction from a step response into a case-scoped variable."""

    model_config = ConfigDict(extra="ignore")

    name: str
    path: str

    @field_validator("name", "path", mode="before")
    @classmethod
    def _strip(cls, value: Any) -> str:
        return str(value or "").strip()


class StepSpec(BaseModel):
    """One HTTP request inside a multi-step test case."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    step_id: str = ""
    title: str = ""
    request: RequestSpec
    # None means "implicitly depend on the previous step" (normalized by Validator/builder).
    depends_on: list[str] | None = None
    extract: list[StepExtract] = Field(default_factory=list)
    expected: TestCaseExpected

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if not data.get("step_id"):
                data["step_id"] = data.get("id") or data.get("key") or ""
            if "title" not in data:
                data["title"] = ""
            deps = data.get("depends_on")
            if isinstance(deps, str):
                data["depends_on"] = [deps]
            extract = data.get("extract")
            if isinstance(extract, dict):
                data["extract"] = [{"name": str(k), "path": v} for k, v in extract.items()]
            elif extract is None:
                data["extract"] = []
        return data


class TestCase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str = ""
    title: str
    requirement_ids: list[str] = Field(default_factory=list)
    category: Category = "positive"
    priority: Priority = "P1"
    request: RequestSpec | None = None
    expected: TestCaseExpected | None = None
    steps: list[StepSpec] = Field(default_factory=list)
    rationale: str = ""
    preconditions: list[str] = Field(default_factory=list)
    knowledge_refs: list[str] = Field(default_factory=list)
    business_scenario_ids: list[str] = Field(default_factory=list)

    @field_validator("requirement_ids", "knowledge_refs", "preconditions", "business_scenario_ids", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return list(value)

    @field_validator("category", mode="before")
    @classmethod
    def _category(cls, value: Any) -> str:
        text = str(value or "positive").lower().strip()
        return text if text in _CATEGORIES else "positive"

    @field_validator("priority", mode="before")
    @classmethod
    def _priority(cls, value: Any) -> str:
        text = str(value or "P1").upper().strip()
        return text if text in _PRIORITIES else "P1"

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "case_key" not in data:
                data["case_key"] = data.get("id") or data.get("key") or ""
            if "requirement_ids" not in data and "requirements" in data:
                data["requirement_ids"] = data.pop("requirements")
            if "business_scenario_ids" not in data:
                data["business_scenario_ids"] = data.get("scenario_ids") or data.get("scenarios") or []
            if "steps" not in data and isinstance(data.get("test_steps"), list):
                data["steps"] = data.pop("test_steps")
            if not data.get("steps") and "request" not in data:
                data["request"] = {}
        return data


class TestCaseList(BaseModel):
    model_config = ConfigDict(extra="ignore")

    test_cases: list[TestCase] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _unwrap(cls, data: Any) -> Any:
        if isinstance(data, list):
            return {"test_cases": data}
        if isinstance(data, dict) and "test_cases" not in data:
            for key in ("cases", "items", "tests"):
                if isinstance(data.get(key), list):
                    return {"test_cases": data[key]}
        return data