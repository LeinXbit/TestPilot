"""Replaceable per-role agent runtime layer (built-in LLM or user-supplied local CLI agent)."""
from backend.agent_runtime.base import (
    AGENT_TASK_PROTOCOL,
    AgentContext,
    AgentResult,
    AgentRuntime,
    AgentRuntimeError,
    AgentTask,
    RuntimeConfigurationError,
)
from backend.agent_runtime.command import CommandRuntime, CommandRuntimeConfig
from backend.agent_runtime.facade import RuntimeBackedAgentClient
from backend.agent_runtime.llm_runtime import LLMRuntime
from backend.agent_runtime.registry import (
    DETERMINISTIC_COMPONENTS,
    ResolvedRuntime,
    create_runtime,
    describe_runtimes,
    get_agent_client,
    normalize_role,
    parse_runtime_config,
    resolve_runtime,
)

__all__ = [
    "AGENT_TASK_PROTOCOL",
    "AgentContext",
    "AgentResult",
    "AgentRuntime",
    "AgentRuntimeError",
    "AgentTask",
    "RuntimeConfigurationError",
    "CommandRuntime",
    "CommandRuntimeConfig",
    "RuntimeBackedAgentClient",
    "LLMRuntime",
    "DETERMINISTIC_COMPONENTS",
    "ResolvedRuntime",
    "create_runtime",
    "describe_runtimes",
    "get_agent_client",
    "normalize_role",
    "parse_runtime_config",
    "resolve_runtime",
]