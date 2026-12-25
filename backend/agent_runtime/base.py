"""Provider-neutral contracts between TestPilot agents and their execution runtimes.

A business agent (Requirement, Knowledge, Test Design, Review, Defect Analysis)
only sees an ``AgentTask`` and an ``AgentResult``.  Whether that task is executed
by TestPilot's built-in LLM client or by a user-supplied local CLI agent is a
runtime configuration detail.  Deterministic components (validator, executor,
dedup, approval) deliberately stay outside this abstraction.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

AGENT_TASK_PROTOCOL = "testpilot.agent.v1"


class AgentRuntimeError(RuntimeError):
    """Raised when an agent runtime cannot produce a result at all."""


class RuntimeConfigurationError(AgentRuntimeError):
    """Raised when AGENT_RUNTIMES_JSON contains an invalid role or runtime spec."""


class AgentTask(BaseModel):
    """Serializable description of one agent-role invocation."""

    model_config = ConfigDict(extra="ignore", arbitrary_types_allowed=True)

    protocol: str = AGENT_TASK_PROTOCOL
    role: str
    node: str
    task_id: str | None = None
    prompt_name: str | None = None
    system_prompt: str
    context: dict[str, Any] = Field(default_factory=dict)
    schema_name: str
    json_schema: dict[str, Any] = Field(default_factory=dict)
    num_predict: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Only used by the in-process built-in LLM runtime; excluded from serialization.
    schema_cls: type[BaseModel] | None = Field(default=None, exclude=True, repr=False)

    def envelope(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class AgentContext(BaseModel):
    """Execution metadata for one attempt (kept separate from the task payload)."""

    task_id: str | None = None
    role: str
    node: str
    attempt: int = 1
    previous_error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentResult(BaseModel):
    """Raw result returned by a runtime; schema validation happens at the boundary."""

    data: Any = None
    raw: str = ""
    runtime: str = "builtin"
    kind: str = "llm"
    model: str = ""
    mode: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    attempts: int = 1
    latency_ms: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class AgentRuntime(Protocol):
    """Single abstract capability implemented by built-in and external runtimes."""

    name: str
    kind: str

    def execute(self, task: AgentTask, context: AgentContext) -> AgentResult:
        ...

    def describe(self) -> dict[str, Any]:
        ...