from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Category = Literal["positive", "negative", "boundary", "auth", "security"]
Priority = Literal["P0", "P1", "P2"]
HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
AssertionOp = Literal["eq", "ne", "in", "contains", "exists", "not_exists", "gte", "lte"]

ALLOWED_ASSERTION_OPS: set[str] = {"eq", "ne", "in", "contains", "exists", "not_exists", "gte", "lte"}


class RequestSpec(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    method: HttpMethod
    path: str
    headers: dict[str, str] = Field(default_factory=dict)
    params: dict[str, Any] | None = None
    body: Any = Field(default=None, alias="json")


class JsonAssertion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str
    op: AssertionOp
    value: Any = None


class TestCaseExpected(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status_code: int = Field(ge=100, le=599)
    json_assertions: list[JsonAssertion] = Field(default_factory=list)


class TestCase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str
    title: str
    requirement_ids: list[str] = Field(default_factory=list)
    category: Category = "positive"
    priority: Priority = "P1"
    request: RequestSpec
    expected: TestCaseExpected
    rationale: str = ""
    knowledge_refs: list[str] = Field(default_factory=list)


class TestCaseList(BaseModel):
    model_config = ConfigDict(extra="ignore")

    test_cases: list[TestCase] = Field(min_length=1)