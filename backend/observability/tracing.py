"""Langfuse-based observability for TestPilot.

Mapping (kept intentionally thin — Langfuse owns trace storage, UI and analytics):

* one TestPilot task -> one Langfuse Trace (deterministic ``trace_id`` derived from ``task_id``)
* each LangGraph node -> one Span (``agent`` for LLM agents, ``tool``/``span`` otherwise)
* each model call attempt -> one Generation (model, prompt name/version, tokens, latency, output)

Tracing is strictly best-effort: missing keys, SDK errors or an unreachable Langfuse
server must never break the testing workflow.
"""
from __future__ import annotations

import hashlib
import logging
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from backend.config import Settings, get_settings

logger = logging.getLogger("testpilot.tracing")

# Nodes implemented as deterministic tools/chains; LLM agents use as_type="agent".
_TOOL_NODES = {
    "load_context",
    "api_discovery_agent",
    "post_validate",
    "supervisor_gate",
    "human_review",
    "execute_tests",
    "report_generator",
}


def trace_id_for_task(task_id: str) -> str:
    """Deterministic 32-hex Langfuse trace id (same algorithm as ``Langfuse.create_trace_id(seed=...)``)."""
    return hashlib.sha256(task_id.encode("utf-8")).digest()[:16].hex()


class _NullObservation:
    """No-op observation used when tracing is disabled."""

    def update(self, **_: Any) -> None:  # noqa: D401
        return None


_NULL_OBSERVATION = _NullObservation()


class _SafeObservation:
    """Wrapper that never lets a Langfuse/OTel error break business code."""

    def __init__(self, observation: Any) -> None:
        self._observation = observation

    def update(self, **kwargs: Any) -> None:
        try:
            payload = {k: v for k, v in kwargs.items() if v is not None}
            if payload:
                self._observation.update(**payload)
        except Exception:  # noqa: BLE001 - observability must be best-effort
            logger.debug("Langfuse observation update failed", exc_info=True)


@dataclass
class TraceHandle:
    """Handle passed to the workflow runner for the active task trace."""

    enabled: bool = False
    trace_id: str | None = None
    url: str | None = None
    observation: Any = field(default=_NULL_OBSERVATION)

    def update(self, **kwargs: Any) -> None:
        self.observation.update(**kwargs)


class LangfuseTracer:
    def __init__(self, settings: Settings | None = None, *, client: Any | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._client_failed = False
        # An explicitly injected client is always active (used by tests / custom wiring).
        self.enabled = client is not None or self.settings.langfuse_configured

    # ------------------------------------------------------------------ client
    @property
    def client(self) -> Any | None:
        if not self.enabled:
            return None
        if self._client is None and not self._client_failed:
            try:
                from langfuse import Langfuse

                self._client = Langfuse(
                    public_key=self.settings.langfuse_public_key,
                    secret_key=self.settings.langfuse_secret_key,
                    host=self.settings.langfuse_host.rstrip("/"),
                    environment=self.settings.langfuse_environment,
                    release=self.settings.langfuse_effective_release,
                    timeout=self.settings.langfuse_timeout_s,
                    sample_rate=self.settings.langfuse_sample_rate,
                    flush_at=self.settings.langfuse_flush_at,
                    flush_interval=self.settings.langfuse_flush_interval,
                    tracing_enabled=True,
                )
            except Exception as exc:  # noqa: BLE001 - optional dependency / bad config
                logger.warning("Langfuse client initialisation failed; tracing disabled: %s", exc)
                self._client_failed = True
                self.enabled = False
        return self._client

    def describe(self) -> dict[str, Any]:
        """Public observability configuration (never exposes secrets)."""
        configured = self.settings.langfuse_configured
        key_hint = ""
        if self.settings.langfuse_public_key:
            key_hint = self.settings.langfuse_public_key[:6] + "…"
        info: dict[str, Any] = {
            "provider": "langfuse",
            "enabled": bool(self.enabled),
            "configured": configured,
            "host": self.settings.langfuse_host,
            "environment": self.settings.langfuse_environment,
            "release": self.settings.langfuse_effective_release,
            "sample_rate": self.settings.langfuse_sample_rate,
            "public_key_hint": key_hint,
            "trace_id_strategy": "sha256(task_id)[:16]",
            "sdk": "langfuse",
            "mapping": {
                "task": "trace (session_id=task_id, metadata.task_id=task_id)",
                "node": "span",
                "llm_call": "generation",
            },
        }
        try:
            import langfuse as _langfuse

            info["sdk_version"] = getattr(_langfuse, "__version__", "")
        except Exception:  # noqa: BLE001
            info["sdk_version"] = ""
            info["sdk_installed"] = False
        return info

    # ----------------------------------------------------------- naming/helpers
    @staticmethod
    def trace_id_for(task_id: str) -> str:
        return trace_id_for_task(task_id)

    @staticmethod
    def _ascii_name(text: str, fallback: str) -> str:
        cleaned = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in (text or "")).strip()
        return (cleaned or fallback)[:200]

    @contextmanager
    def _observation(self, **kwargs: Any) -> Iterator[_SafeObservation | _NullObservation]:
        if not self.enabled:
            yield _NULL_OBSERVATION
            return
        client = self.client
        if client is None or not self.enabled:
            yield _NULL_OBSERVATION
            return
        cm = None
        observation = None
        try:
            cm = client.start_as_current_observation(**kwargs)
            observation = cm.__enter__()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse observation start failed (name=%s): %s", kwargs.get("name"), exc)
            yield _NULL_OBSERVATION
            return

        wrapped = _SafeObservation(observation)
        exc_info: tuple[Any, Any, Any] = (None, None, None)
        try:
            yield wrapped
        except BaseException as exc:  # noqa: BLE001 - record and re-raise
            exc_info = sys.exc_info()
            wrapped.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:500])
            raise
        finally:
            try:
                cm.__exit__(*exc_info)
            except Exception:  # noqa: BLE001
                logger.debug("Langfuse observation exit failed", exc_info=True)

    # --------------------------------------------------------------- public API
    @contextmanager
    def task_context(
        self,
        task_id: str,
        *,
        name: str = "task.run",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[TraceHandle]:
        """Open the root span for one task invocation under a task-scoped trace."""
        if not self.enabled:
            yield TraceHandle(enabled=False, trace_id=None)
            return
        trace_id = self.trace_id_for(task_id)
        meta = {"task_id": task_id, **(metadata or {})}
        # Langfuse trace-level attributes (trace name / session / metadata) are propagated
        # through OTel baggage; trace_name must be ASCII and <=200 chars. Keep propagated
        # metadata minimal and ASCII-safe so a bad title can never break the workflow.
        attr_cm: Any = None
        try:
            from langfuse import propagate_attributes

            attr_cm = propagate_attributes(
                trace_name=self._ascii_name(name, f"TestPilot task {task_id[:8]}"),
                session_id=task_id[:200],
                metadata={"task_id": str(task_id)[:200]},
                tags=["testpilot"],
                version=self.settings.langfuse_effective_release,
            )
            attr_cm.__enter__()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Langfuse propagate_attributes unavailable: %s", exc)
            attr_cm = None

        exc_info: tuple[Any, Any, Any] = (None, None, None)
        try:
            with self._observation(
                trace_context={"trace_id": trace_id},
                name=name,
                as_type="chain",
                input=input,
                metadata=meta,
            ) as observation:
                yield TraceHandle(enabled=True, trace_id=trace_id, observation=observation)
        except BaseException:
            exc_info = sys.exc_info()
            raise
        finally:
            if attr_cm is not None:
                try:
                    attr_cm.__exit__(*exc_info)
                except Exception:  # noqa: BLE001
                    logger.debug("Langfuse propagate_attributes exit failed", exc_info=True)

    @contextmanager
    def node_context(
        self,
        node_name: str,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[_SafeObservation | _NullObservation]:
        """Create a Span for one LangGraph node execution (nested under the active task span)."""
        if node_name.endswith("_agent") and node_name != "api_discovery_agent":
            as_type = "agent"
        elif node_name in _TOOL_NODES:
            as_type = "tool"
        else:
            as_type = "span"
        with self._observation(
            name=f"node.{node_name}",
            as_type=as_type,
            input=input,
            metadata={"node": node_name, **(metadata or {})},
        ) as observation:
            yield observation

    @contextmanager
    def generation_context(
        self,
        name: str,
        *,
        model: str,
        input: Any = None,
        model_parameters: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        version: str | None = None,
    ) -> Iterator[_SafeObservation | _NullObservation]:
        """Create a Generation observation for one actual LLM request attempt."""
        with self._observation(
            name=name,
            as_type="generation",
            model=model,
            input=input,
            model_parameters=model_parameters or {},
            metadata=metadata or {},
            version=version,
        ) as observation:
            yield observation

    def trace_url(self, trace_id: str | None) -> str | None:
        """Best-effort Langfuse UI URL for a trace (may perform one cached project lookup)."""
        if not self.enabled or not trace_id:
            return None
        try:
            return self.client.get_trace_url(trace_id=trace_id)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse trace URL lookup failed: %s", exc)
            return None

    def flush(self) -> None:
        if not self.enabled or self._client is None:
            return
        try:
            self._client.flush()
        except Exception:  # noqa: BLE001
            logger.debug("Langfuse flush failed", exc_info=True)

    def flush_async(self) -> None:
        """Flush spans in a daemon thread so observability never blocks task completion."""
        if not self.enabled or self._client is None:
            return

        def _run() -> None:
            self.flush()

        try:
            threading.Thread(target=_run, name="testpilot-langfuse-flush", daemon=True).start()
        except Exception:  # noqa: BLE001
            logger.debug("Langfuse async flush thread failed", exc_info=True)

    def shutdown(self) -> None:
        if self._client is None:
            return
        try:
            self._client.shutdown()
        except Exception:  # noqa: BLE001
            logger.debug("Langfuse shutdown failed", exc_info=True)


_TRACERS: dict[tuple[Any, ...], LangfuseTracer] = {}
_TRACERS_LOCK = threading.Lock()


def _settings_key(settings: Settings) -> tuple[Any, ...]:
    return (
        settings.langfuse_enabled,
        settings.langfuse_public_key,
        settings.langfuse_secret_key,
        settings.langfuse_host,
        settings.langfuse_environment,
        settings.langfuse_effective_release,
        settings.langfuse_sample_rate,
        settings.langfuse_timeout_s,
        settings.langfuse_flush_at,
        settings.langfuse_flush_interval,
    )


def get_tracer(settings: Settings | None = None) -> LangfuseTracer:
    settings = settings or get_settings()
    key = _settings_key(settings)
    with _TRACERS_LOCK:
        tracer = _TRACERS.get(key)
        if tracer is None:
            tracer = LangfuseTracer(settings)
            _TRACERS[key] = tracer
        return tracer


def reset_tracers() -> None:
    """Dispose cached tracers (used by tests and environment switches)."""
    with _TRACERS_LOCK:
        tracers = list(_TRACERS.values())
        _TRACERS.clear()
    for tracer in tracers:
        tracer.shutdown()


def shutdown_tracers() -> None:
    """Flush and close all Langfuse clients on application shutdown."""
    with _TRACERS_LOCK:
        tracers = list(_TRACERS.values())
        _TRACERS.clear()
    for tracer in tracers:
        try:
            tracer.flush()
            tracer.shutdown()
        except Exception:  # noqa: BLE001
            logger.debug("Langfuse tracer shutdown failed", exc_info=True)