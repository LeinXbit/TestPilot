from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExecutionStatus = Literal["passed", "failed", "error"]
RequestState = Literal["not_sent", "response_received", "unknown"]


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