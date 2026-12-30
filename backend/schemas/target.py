from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_VARIABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def normalize_variables(raw: dict[str, Any] | None) -> dict[str, str]:
    """Validate target variables used through ``{{var:<name>}}`` placeholders."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("variables 必须是键值对象（字符串 -> 字符串）")
    if len(raw) > 64:
        raise ValueError("variables 最多允许 64 个变量")
    result: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip()
        if not _VARIABLE_NAME_RE.match(name):
            raise ValueError(f"非法变量名：{key!r}（需匹配 [A-Za-z_][A-Za-z0-9_]*，最长 64 字符）")
        if value is None:
            continue
        text = str(value)
        if len(text) > 2000:
            raise ValueError(f"变量 {name} 的值过长（最多 2000 字符）")
        result[name] = text
    return result


class EndpointSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    description: str = ""
    auth: str = "none"
    request_body: dict[str, Any] | None = None
    request_body_required: list[str] = Field(default_factory=list)
    request_content_type: str = ""
    request_form_schema: dict[str, Any] | None = None
    parameters: list[dict[str, Any]] = Field(default_factory=list)
    query_params: list[dict[str, Any]] = Field(default_factory=list)
    success: str = ""
    errors: list[dict[str, Any]] = Field(default_factory=list)
    safe_mutating: bool = False


class FixtureSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    placeholder: str
    meaning: str


class TargetCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=160)
    adapter_type: Literal["openapi", "http", "postman"] = "openapi"
    base_url: str = Field(min_length=1, max_length=500)
    spec_url: str | None = None
    auth_type: Literal["none", "bearer", "basic", "api_key"] = "none"
    auth_config: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    variables: dict[str, str] = Field(default_factory=dict)
    endpoints: list[EndpointSpec] = Field(default_factory=list)
    description: str = ""
    environment: Literal["development", "testing", "staging", "production"] = "testing"
    timeout_s: float = Field(default=15.0, ge=1.0, le=120.0)
    allow_write: bool = False
    # Explicit opt-in only: saving a target must not authorize automated tests implicitly.
    authorized: bool = False

    @field_validator("variables", mode="before")
    @classmethod
    def _variables(cls, value: Any) -> dict[str, str]:
        return normalize_variables(value or {})


class TargetUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    adapter_type: Literal["openapi", "http", "postman"] | None = None
    base_url: str | None = None
    spec_url: str | None = None
    auth_type: Literal["none", "bearer", "basic", "api_key"] | None = None
    auth_config: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    variables: dict[str, str] | None = None
    endpoints: list[EndpointSpec] | None = None
    description: str | None = None
    environment: Literal["development", "testing", "staging", "production"] | None = None
    timeout_s: float | None = Field(default=None, ge=1.0, le=120.0)
    allow_write: bool | None = None
    authorized: bool | None = None

    @field_validator("variables", mode="before")
    @classmethod
    def _variables(cls, value: Any) -> dict[str, str] | None:
        return None if value is None else normalize_variables(value)


class TargetProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    name: str
    description: str
    default_base_url: str
    auth_scheme: str = "bearer"
    auth_header: str = "Authorization"
    auth_location: str = "header"
    auth_name: str = ""
    endpoints: list[EndpointSpec] = Field(default_factory=list)
    fixtures: list[FixtureSpec] = Field(default_factory=list)
    sample_requirement_path: str | None = None
    discovery_summary: dict[str, Any] = Field(default_factory=dict)