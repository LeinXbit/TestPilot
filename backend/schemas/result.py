from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExecutionStatus = Literal["passed", "failed", "error"]


class ExecutionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_key: str
    status: ExecutionStatus
    http_status: int | None = None
    duration_ms: float = 0.0
    request_excerpt: str = ""
    response_excerpt: str = ""
    assertion_message: str | None = None