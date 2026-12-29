from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExecutionStatus = Literal["passed", "failed", "error"]
RequestState = Literal["not_sent", "response_received", "unknown"]
StepStatus = Literal["passed", "failed", "error", "skipped"]


class StepExecution(BaseModel):
    """Per-step evidence for a multi-step test case."""

    model_config = ConfigDict(extra="ignore")

    step_id: str
    title: str = ""
    status: StepStatus = "error"
    depends_on: list[str] = Field(default_factory=list)
    http_status: int | None = None
    duration_ms: float = 0.0
    attempt: int = 1
    request_state: RequestState = "not_sent"
    result_unknown: bool = False
    idempotency_key: str = ""
    request_excerpt: str = ""
    response_excerpt: str = ""
    assertion_message: str | None = None
    extracted_variables: list[str] = Field(default_factory=list)


class ExecutionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str
    status: ExecutionStatus
    http_status: int | None = None
    duration_ms: float = 0.0
    attempt: int = 1
    request_state: RequestState = "not_sent"
    result_unknown: bool = False
    idempotency_key: str = ""
    request_excerpt: str = ""
    response_excerpt: str = ""
    assertion_message: str | None = None
    steps: list[StepExecution] = Field(default_factory=list)