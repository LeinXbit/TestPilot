from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class EndpointSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    description: str = ""
    auth: str = "none"
    request_body: dict[str, Any] | None = None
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
    adapter_type: Literal["openapi", "http"] = "openapi"
    base_url: str = Field(min_length=1, max_length=500)
    spec_url: str | None = None
    auth_type: Literal["none", "bearer", "basic", "api_key"] = "none"
    auth_config: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    endpoints: list[EndpointSpec] = Field(default_factory=list)
    description: str = ""
    environment: Literal["development", "testing", "staging", "production"] = "testing"
    timeout_s: float = Field(default=15.0, ge=1.0, le=120.0)
    allow_write: bool = False
    # Explicit opt-in only: saving a target must not authorize automated tests implicitly.
    authorized: bool = False


class TargetUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    adapter_type: Literal["openapi", "http"] | None = None
    base_url: str | None = None
    spec_url: str | None = None
    auth_type: Literal["none", "bearer", "basic", "api_key"] | None = None
    auth_config: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    endpoints: list[EndpointSpec] | None = None
    description: str | None = None
    environment: Literal["development", "testing", "staging", "production"] | None = None
    timeout_s: float | None = Field(default=None, ge=1.0, le=120.0)
    allow_write: bool | None = None
    authorized: bool | None = None


class TargetProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    name: str
    description: str
    default_base_url: str
    auth_scheme: str = "bearer"
    auth_header: str = "Authorization"
    endpoints: list[EndpointSpec] = Field(default_factory=list)
    fixtures: list[FixtureSpec] = Field(default_factory=list)
    sample_requirement_path: str | None = None
    discovery_summary: dict[str, Any] = Field(default_factory=dict)