"""Local CLI agent runtime (generic command adapter).

This is intentionally protocol-first instead of vendor-specific.  A user can wire
Codex CLI, Claude Code or any custom local agent through a small wrapper command
that implements ``testpilot.agent.v1``:

1. TestPilot writes an envelope JSON file containing ``task`` (role, node,
   task_id, system_prompt, context, schema_name, json_schema, ...) and
   ``context`` (attempt, previous_error, ...).
2. TestPilot starts the configured argv (never through a shell).  The file path
   is available as ``{task_file}`` / ``TESTPILOT_AGENT_TASK_FILE`` and appended
   as the last argument when ``append_task_file`` is true.
3. The command must print one JSON object conforming to ``json_schema`` on
   stdout.  TestPilot validates it with Pydantic at the boundary and may perform
   bounded repair retries via ``context.previous_error``.

Configuration is local-only (environment ``AGENT_RUNTIMES_JSON``).  External
MCP callers cannot provide commands, paths or environment variables.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from backend.agent_runtime.base import (
    AGENT_TASK_PROTOCOL,
    AgentContext,
    AgentResult,
    AgentRuntimeError,
    AgentTask,
    RuntimeConfigurationError,
)
from backend.agents.llm import _extract_json


class CommandRuntimeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["command"] = "command"
    command: list[str] = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=180.0, ge=1.0, le=1800.0)
    env: dict[str, str] = Field(default_factory=dict)
    working_dir: str | None = None
    append_task_file: bool = True

    @field_validator("command", mode="before")
    @classmethod
    def _command_list(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            parts = shlex.split(value, posix=(os.name != "nt"))
            if not parts:
                raise ValueError("command 不能为空")
            return parts
        return list(value)


class CommandRuntime:
    kind = "command"

    def __init__(self, config: CommandRuntimeConfig | dict[str, Any]) -> None:
        try:
            self.config = config if isinstance(config, CommandRuntimeConfig) else CommandRuntimeConfig.model_validate(config)
        except ValidationError as exc:
            raise RuntimeConfigurationError(f"invalid command runtime config: {exc}") from exc
        executable = Path(self.config.command[0]).name or self.config.command[0]
        self.name = f"command:{executable}"

    def describe(self) -> dict[str, Any]:
        return {
            "type": "command",
            "name": self.name,
            "executable": Path(self.config.command[0]).name or self.config.command[0],
            "arg_count": len(self.config.command) - 1 + len(self.config.args),
            "timeout_s": self.config.timeout_s,
            "append_task_file": self.config.append_task_file,
            "working_dir_configured": bool(self.config.working_dir),
            "env_keys": sorted(self.config.env.keys()),
            "contract": AGENT_TASK_PROTOCOL,
        }

    def _argv(self, task_file: Path) -> list[str]:
        tokens = {
            "{task_file}": str(task_file),
            "{task_dir}": str(task_file.parent),
        }
        argv = [*self.config.command, *self.config.args]
        replaced = False
        resolved: list[str] = []
        for token in argv:
            changed = token
            for key, value in tokens.items():
                if key in changed:
                    changed = changed.replace(key, value)
                    replaced = True
            resolved.append(changed)
        if not replaced and self.config.append_task_file:
            resolved.append(str(task_file))
        return resolved

    def execute(self, task: AgentTask, context: AgentContext) -> AgentResult:
        envelope = {
            "protocol": AGENT_TASK_PROTOCOL,
            "task": task.envelope(),
            "context": context.model_dump(mode="json"),
        }
        with tempfile.TemporaryDirectory(prefix="testpilot-agent-") as tmp_dir:
            task_file = Path(tmp_dir) / "task.json"
            task_file.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
            argv = self._argv(task_file)
            env = os.environ.copy()
            env.update({str(k): str(v) for k, v in self.config.env.items()})
            env.update(
                {
                    "TESTPILOT_AGENT_TASK_FILE": str(task_file),
                    "TESTPILOT_AGENT_TASK_DIR": str(task_file.parent),
                    "TESTPILOT_AGENT_ROLE": task.role,
                    "TESTPILOT_AGENT_NODE": task.node,
                    "TESTPILOT_AGENT_ATTEMPT": str(context.attempt),
                    "TESTPILOT_AGENT_PROTOCOL": AGENT_TASK_PROTOCOL,
                }
            )
            cwd = self.config.working_dir or None
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            started = time.perf_counter()
            try:
                proc = subprocess.run(
                    argv,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.config.timeout_s,
                    cwd=cwd,
                    env=env,
                    shell=False,
                    creationflags=creationflags,
                )
            except subprocess.TimeoutExpired as exc:
                raise AgentRuntimeError(
                    f"external agent '{self.name}' timed out after {self.config.timeout_s}s"
                ) from exc
            except OSError as exc:
                raise AgentRuntimeError(f"cannot start external agent '{self.name}': {exc}") from exc
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            if proc.returncode != 0:
                detail = (stderr or stdout)[-600:]
                raise AgentRuntimeError(
                    f"external agent '{self.name}' exited with code {proc.returncode}: {detail}"
                )
            if not stdout:
                raise AgentRuntimeError(f"external agent '{self.name}' returned empty stdout")
            try:
                data = _extract_json(stdout)
            except Exception as exc:  # noqa: BLE001
                raise AgentRuntimeError(
                    f"external agent '{self.name}' stdout is not valid JSON: {stdout[:300]}"
                ) from exc
            return AgentResult(
                data=data,
                raw=stdout,
                runtime=self.name,
                kind=self.kind,
                model=self.name,
                mode="command",
                attempts=context.attempt,
                latency_ms=latency_ms,
                metadata={"exit_code": 0, "stderr_chars": len(stderr)},
            )