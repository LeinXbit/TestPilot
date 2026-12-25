"""Boundary adapter: exposes AgentRuntime through the LLMClient-shaped interface used by agents.

The existing business agents call ``llm.structured(node, schema_cls, system_prompt, context)``.
This adapter builds a runtime-neutral ``AgentTask``, executes the configured runtime,
validates the output with Pydantic and keeps tracing/token/event behavior compatible with
the built-in LLM path.  It is also the single place where external runtimes get bounded
repair attempts and structured validation.
"""
from __future__ import annotations

import json
import time
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from backend.agent_runtime.base import (
    AgentContext,
    AgentRuntime,
    AgentRuntimeError,
    AgentTask,
    RuntimeConfigurationError,
)
from backend.agents.llm import LLMError, LLMResult, StructuredOutputError, _extract_json
from backend.config import Settings
from backend.observability import tracing
from backend.services.events import add_tokens, log_event

T = TypeVar("T", bound=BaseModel)


def _compact_schema(schema_cls: type[BaseModel]) -> dict[str, Any]:
    try:
        return schema_cls.model_json_schema()
    except Exception:  # noqa: BLE001
        return {}


def _validation_error_text(exc: ValidationError) -> str:
    return json.dumps(
        [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()][:8],
        ensure_ascii=False,
    )


class RuntimeBackedAgentClient:
    """Drop-in replacement for LLMClient inside business agent functions."""

    def __init__(
        self,
        *,
        role: str,
        settings: Settings,
        runtime: AgentRuntime,
        runtime_info: dict[str, Any],
        task_id: str | None = None,
        node: str | None = None,
        model_override: str | None = None,
        fallback_runtime: AgentRuntime | None = None,
    ) -> None:
        self.role = role
        self.settings = settings
        self.runtime = runtime
        self.fallback_runtime = fallback_runtime
        self.runtime_info = runtime_info
        self.task_id = task_id
        self.node = node or role
        self.model_override = model_override
        self.tracer = tracing.get_tracer(settings)

    # ------------------------------------------------------------------ events
    def _event(self, node: str, payload: dict[str, Any], duration_ms: float | None = None) -> None:
        if not self.task_id:
            return
        try:
            log_event(self.task_id, node, "runtime_call", payload, duration_ms=duration_ms)
        except Exception:  # noqa: BLE001
            pass

    def _add_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        if self.task_id and (prompt_tokens or completion_tokens):
            try:
                add_tokens(self.task_id, prompt_tokens, completion_tokens)
            except Exception:  # noqa: BLE001
                pass

    def describe(self) -> dict[str, Any]:
        return dict(self.runtime_info)

    # --------------------------------------------------------------- entrypoint
    def structured(
        self,
        node: str,
        schema_cls: type[T],
        system_prompt: str,
        context: dict[str, Any],
        *,
        num_predict: int | None = None,
        prompt_name: str | None = None,
    ) -> LLMResult:
        task = AgentTask(
            role=self.role,
            node=node,
            task_id=self.task_id,
            prompt_name=prompt_name,
            system_prompt=system_prompt,
            context=context,
            schema_name=schema_cls.__name__,
            json_schema=_compact_schema(schema_cls),
            num_predict=num_predict,
            metadata={"model_override": self.model_override, "runtime": self.runtime.name},
            schema_cls=schema_cls,
        )
        total_latency = 0.0
        if str(getattr(self.runtime, "kind", "llm")) == "llm":
            return self._run_builtin(task, node, total_latency=0.0)
        try:
            return self._run_external(task, schema_cls, node, prompt_name, num_predict, total_latency)
        except (StructuredOutputError, LLMError) as exc:
            if self.fallback_runtime is None:
                raise
            self._event(
                node,
                {
                    "runtime": self.runtime.name,
                    "runtime_kind": "command",
                    "role": self.role,
                    "ok": False,
                    "fallback": "builtin",
                    "reason": str(exc)[:500],
                },
            )
            result = self._run_builtin(task, node, total_latency=total_latency)
            result.raw = result.raw or ""
            return result

    def _run_builtin(self, task: AgentTask, node: str, *, total_latency: float) -> LLMResult:
        runtime = self.fallback_runtime if str(getattr(self.runtime, "kind", "llm")) != "llm" else self.runtime
        agent_ctx = AgentContext(
            task_id=self.task_id,
            role=self.role,
            node=node,
            attempt=1,
            metadata={"schema_name": task.schema_name, "runtime": runtime.name},
        )
        started = time.perf_counter()
        result = runtime.execute(task, agent_ctx)
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        data = result.data
        if not isinstance(data, task.schema_cls):
            data = task.schema_cls.model_validate(data)
        return LLMResult(
            data=data,
            attempts=result.attempts,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            mode=result.mode,
            model=result.model,
            latency_ms=result.latency_ms or total_latency + elapsed,
            raw=result.raw,
        )

    def _run_external(
        self,
        task: AgentTask,
        schema_cls: type[T],
        node: str,
        prompt_name: str | None,
        num_predict: int | None,
        total_latency: float,
    ) -> LLMResult:
        external = True
        max_attempts = (max(1, int(self.settings.max_repair)) + 1) if external else 1
        total_latency = 0.0
        last_error = ""
        last_raw = ""
        for attempt in range(1, max_attempts + 1):
            agent_ctx = AgentContext(
                task_id=self.task_id,
                role=self.role,
                node=node,
                attempt=attempt,
                previous_error=last_error or None,
                metadata={"schema_name": task.schema_name, "runtime": self.runtime.name},
            )
            started = time.perf_counter()
            try:
                if external:
                    with self.tracer.generation_context(
                        name=f"llm.{node}",
                        model=str(self.runtime_info.get("name") or self.runtime.name),
                        input={
                            "runtime": self.runtime.name,
                            "protocol": task.protocol,
                            "task_id": self.task_id or "",
                            "role": self.role,
                            "node": node,
                            "schema": task.schema_name,
                            "context_keys": sorted(task.context.keys()),
                            "attempt": attempt,
                        },
                        model_parameters={"runtime_type": "command", "attempt": attempt},
                        metadata={
                            "task_id": self.task_id or "",
                            "node": node,
                            "attempt": attempt,
                            "provider": "command",
                            "prompt_name": prompt_name or "",
                            "runtime": self.runtime.name,
                            "role": self.role,
                        },
                    ) as gen:
                        result = self.runtime.execute(task, agent_ctx)
                        elapsed = round((time.perf_counter() - started) * 1000, 1)
                        total_latency += elapsed
                        last_raw = result.raw or ""
                        self._add_tokens(result.prompt_tokens, result.completion_tokens)
                        try:
                            parsed = result.data
                            if isinstance(parsed, str):
                                parsed = _extract_json(parsed)
                            validated = schema_cls.model_validate(parsed)
                        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                            last_error = (
                                _validation_error_text(exc)
                                if isinstance(exc, ValidationError)
                                else str(exc)[:500]
                            )
                            gen.update(
                                level="WARNING",
                                output=(result.raw or "")[:3000],
                                status_message=f"invalid structured output: {last_error[:400]}",
                                usage_details={
                                    "prompt_tokens": result.prompt_tokens,
                                    "completion_tokens": result.completion_tokens,
                                },
                                metadata={"duration_ms": elapsed},
                            )
                            self._event(
                                node,
                                {
                                    "runtime": self.runtime.name,
                                    "runtime_kind": "command",
                                    "role": self.role,
                                    "attempt": attempt,
                                    "ok": False,
                                    "validation_error": last_error[:500],
                                    "latency_ms": elapsed,
                                },
                                duration_ms=elapsed,
                            )
                            if attempt >= max_attempts:
                                raise StructuredOutputError(
                                    f"external runtime '{self.runtime.name}' structured output failed "
                                    f"after {max_attempts} attempts: {last_error}",
                                    raw=last_raw,
                                    attempts=max_attempts,
                                ) from exc
                            continue
                        gen.update(
                            level="DEFAULT",
                            output=(result.raw or "")[:4000],
                            usage_details={
                                "prompt_tokens": result.prompt_tokens,
                                "completion_tokens": result.completion_tokens,
                            },
                            metadata={"duration_ms": elapsed, "runtime": self.runtime.name},
                        )
                        self._event(
                            node,
                            {
                                "runtime": self.runtime.name,
                                "runtime_kind": "command",
                                "role": self.role,
                                "attempt": attempt,
                                "ok": True,
                                "latency_ms": elapsed,
                            },
                            duration_ms=elapsed,
                        )
                        return LLMResult(
                            data=validated,
                            attempts=attempt,
                            prompt_tokens=result.prompt_tokens,
                            completion_tokens=result.completion_tokens,
                            mode="command",
                            model=result.model or self.runtime.name,
                            latency_ms=round(total_latency, 1),
                            raw=last_raw,
                        )
                else:
                    result = self.runtime.execute(task, agent_ctx)
                    elapsed = round((time.perf_counter() - started) * 1000, 1)
                    total_latency += elapsed
                    data = result.data
                    if not isinstance(data, schema_cls):
                        data = schema_cls.model_validate(data)
                    return LLMResult(
                        data=data,
                        attempts=result.attempts,
                        prompt_tokens=result.prompt_tokens,
                        completion_tokens=result.completion_tokens,
                        mode=result.mode,
                        model=result.model,
                        latency_ms=result.latency_ms or total_latency,
                        raw=result.raw,
                    )
            except (StructuredOutputError, LLMError):
                raise
            except RuntimeConfigurationError:
                raise
            except AgentRuntimeError as exc:
                elapsed = round((time.perf_counter() - started) * 1000, 1)
                total_latency += elapsed
                self._event(
                    node,
                    {
                        "runtime": self.runtime.name,
                        "runtime_kind": "command",
                        "role": self.role,
                        "attempt": attempt,
                        "ok": False,
                        "error": str(exc)[:500],
                        "latency_ms": elapsed,
                    },
                    duration_ms=elapsed,
                )
                raise LLMError(f"agent runtime '{self.runtime.name}' failed: {exc}") from exc
        raise StructuredOutputError(
            f"agent runtime '{self.runtime.name}' structured output failed: {last_error}",
            raw=last_raw,
            attempts=max_attempts,
        )

    def close(self) -> None:
        close = getattr(self.runtime, "close", None)
        if callable(close):
            close()