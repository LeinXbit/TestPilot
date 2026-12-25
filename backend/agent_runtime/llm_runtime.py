"""Built-in LLM runtime: preserves existing Ollama / OpenAI-compatible / stub behavior."""
from __future__ import annotations

from typing import Any

from backend.agent_runtime.base import AgentContext, AgentResult, AgentTask
from backend.agents.llm import LLMClient
from backend.config import Settings


class LLMRuntime:
    """Thin AgentRuntime wrapper around the existing provider-routing LLMClient."""

    kind = "llm"
    name = "builtin"

    def __init__(
        self,
        settings: Settings,
        *,
        role: str,
        node: str,
        task_id: str | None = None,
        model_override: str | None = None,
    ) -> None:
        self.settings = settings
        self.role = role
        self.node = node
        self.task_id = task_id
        self.model_override = model_override
        self._client: LLMClient | None = None

    def _llm(self) -> LLMClient:
        if self._client is None:
            self._client = LLMClient(
                self.settings,
                task_id=self.task_id,
                node=self.node,
                model_override=self.model_override,
            )
        return self._client

    def execute(self, task: AgentTask, context: AgentContext) -> AgentResult:
        if task.schema_cls is None:
            raise ValueError("built-in LLM runtime requires task.schema_cls")
        result = self._llm().structured(
            task.node,
            task.schema_cls,
            task.system_prompt,
            task.context,
            num_predict=task.num_predict,
            prompt_name=task.prompt_name,
        )
        data = result.data.model_dump() if hasattr(result.data, "model_dump") else result.data
        return AgentResult(
            data=data,
            raw=result.raw,
            runtime=self.name,
            kind=self.kind,
            model=result.model,
            mode=result.mode,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            attempts=result.attempts,
            latency_ms=result.latency_ms,
            metadata={"provider": result.mode, "model_override": self.model_override},
        )

    def describe(self) -> dict[str, Any]:
        resolved = self._llm().resolved
        return {
            "type": "builtin",
            "name": self.name,
            "provider": resolved.provider,
            "model": resolved.model,
            "profile": resolved.profile,
            "source": resolved.source,
            "capabilities": resolved.capabilities,
        }

    def close(self) -> None:
        if self._client is not None:
            self._client.close()