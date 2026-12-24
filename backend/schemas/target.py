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