from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TaskStatus = Literal["created", "running", "waiting_review", "completed", "failed", "cancelled", "interrupted"]


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=200)
    document_id: int | None = None
    requirement_text: str | None = None
    target_key: str | None = None
    target_id: str | None = None
    target_base_url: str | None = None
    model_override: str | None = Field(default=None, max_length=160, description="单次任务模型覆盖，如 local:qwen2.5:3b 或 cloud:gpt-4o-mini")
    auto_approve: bool = False

    @model_validator(mode="after")
    def _need_source(self) -> "TaskCreate":
        if self.document_id is None and not (self.requirement_text and self.requirement_text.strip()):
            raise ValueError("document_id 或 requirement_text 至少提供一个")
        return self


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    approved_case_ids: list[str] | None = None
    approve_all: bool = False


class BusinessConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_ids: list[str] = Field(default_factory=list)
    transition_ids: list[str] = Field(default_factory=list)
    scenario_ids: list[str] = Field(default_factory=list)
    confirm_all: bool = False
    confirmed: bool = True
    note: str = Field(default="", max_length=500)


class TaskListItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    status: TaskStatus
    current_node: str | None = None
    target_key: str = ""
    target_id: str | None = None
    target_name: str = ""
    model_name: str = ""
    trace_id: str | None = None
    created_at: str
    updated_at: str


class TaskDetail(TaskListItem):
    model_config = ConfigDict(extra="ignore")

    requirement_text: str
    target_key: str = ""
    target_id: str | None = None
    target_base_url: str
    model_name: str = ""
    model_override: str | None = None
    auto_approve: bool
    error: str | None = None
    report_path: str | None = None
    token_in: int = 0
    token_out: int = 0
    trace_id: str | None = None
    trace_url: str | None = None
    trace_provider: str = "langfuse"
    stats: dict[str, Any] = Field(default_factory=dict)
    finished_at: str | None = None
    recent_events: list[dict[str, Any]] = Field(default_factory=list)