"""Langfuse-based observability for TestPilot.

Mapping (kept intentionally thin — Langfuse owns trace storage, UI and analytics):

* one TestPilot task -> one Langfuse Trace (deterministic ``trace_id`` derived from ``task_id``)
* each LangGraph node -> one Span (``agent`` for LLM agents, ``tool``/``span`` otherwise)
* each model call attempt -> one Generation (model, prompt name/version, tokens, latency, output)

Tracing is strictly best-effort: missing keys, SDK errors or an unreachable Langfuse
server must never break the testing workflow.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import sys
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import Settings, get_settings, normalize_observability_mode
from backend.security.redaction import redact_payload, redact_secrets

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


def _node_as_type(node_name: str) -> str:
    if node_name.endswith("_agent") and node_name != "api_discovery_agent":
        return "agent"
    if node_name in _TOOL_NODES:
        return "tool"
    return "span"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class _NullObservation:
    """No-op observation used when tracing is disabled."""

    def update(self, **_: Any) -> None:  # noqa: D401
        return None


_NULL_OBSERVATION = _NullObservation()


def normalize_langfuse_usage(usage: dict[str, Any]) -> dict[str, Any]:
    """Map common LLM token names to Langfuse's standard input/output/total keys."""
    aliases = {
        "prompt_tokens": "input",
        "completion_tokens": "output",
        "total_tokens": "total",
        "input_tokens": "input",
        "output_tokens": "output",
    }
    normalized: dict[str, Any] = {}
    for key, value in usage.items():
        if value is None:
            continue
        normalized[aliases.get(key, key)] = value
    if "total" not in normalized and isinstance(normalized.get("input"), (int, float)) and isinstance(normalized.get("output"), (int, float)):
        normalized["total"] = normalized["input"] + normalized["output"]
    return normalized


class _SafeObservation:
    """Wrapper that never lets a Langfuse/OTel error break business code."""

    def __init__(self, observation: Any) -> None:
        self._observation = observation

    def update(self, **kwargs: Any) -> None:
        try:
            payload = {k: v for k, v in kwargs.items() if v is not None}
            payload = redact_payload(payload)
            if isinstance(payload.get("usage_details"), dict):
                payload["usage_details"] = normalize_langfuse_usage(payload["usage_details"])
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
    provider: str | None = None

    def update(self, **kwargs: Any) -> None:
        self.observation.update(**kwargs)


class LangfuseTracer:
    def __init__(self, settings: Settings | None = None, *, client: Any | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._client_failed = False
        self.auth_checked = False
        self.degraded_reason: str | None = None
        self.auth_error = ""
        # An explicitly injected client is always active (used by tests / custom wiring).
        self.enabled = client is not None or self.settings.langfuse_configured

    def _safe_text(self, value: Any, limit: int = 240) -> str:
        text = str(value)
        for secret in (self.settings.langfuse_secret_key, self.settings.langfuse_public_key):
            if secret:
                text = text.replace(secret, "***")
        return text[:limit]

    def verify_connection(self) -> bool:
        """Authenticate once against Langfuse; on failure mark this tracer degraded.

        The workflow never depends on Langfuse, so an invalid key, wrong host or
        unreachable cloud endpoint must fall back to the local JSONL backend with
        an explicit ``degraded_reason`` instead of silently dropping spans.
        """
        if not self.enabled:
            return False
        client = self.client
        if client is None:
            self.enabled = False
            self.degraded_reason = self.degraded_reason or "langfuse_sdk_unavailable"
            return False
        probe = getattr(client, "auth_check", None)
        if not callable(probe):
            self.auth_checked = True
            return True
        try:
            ok = bool(probe())
        except Exception as exc:  # noqa: BLE001 - network/auth failures must never break startup
            self.enabled = False
            self.auth_checked = False
            self.degraded_reason = "langfuse_unreachable"
            self.auth_error = self._safe_text(f"{type(exc).__name__}: {exc}")
            logger.warning(
                "Langfuse auth probe failed (%s); falling back to local JSONL tracing: %s",
                self.degraded_reason,
                self._safe_text(exc),
            )
            return False
        if not ok:
            self.enabled = False
            self.auth_checked = False
            self.degraded_reason = "langfuse_auth_failed"
            self.auth_error = "Langfuse rejected the configured public/secret key"
            logger.warning("Langfuse rejected the configured credentials; falling back to local JSONL tracing")
            return False
        self.auth_checked = True
        self.degraded_reason = None
        self.auth_error = ""
        return True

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
                self.degraded_reason = "langfuse_sdk_unavailable"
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
            "auth_checked": self.auth_checked,
            "degraded_reason": self.degraded_reason,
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
        # Redact before either local persistence or remote Langfuse export.
        for field_name in ("input", "output", "metadata", "model_parameters", "status_message"):
            if kwargs.get(field_name) is not None:
                kwargs[field_name] = redact_payload(kwargs[field_name])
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
                # get_trace_url uses the SDK's cached project id (no per-task network call).
                url = self.trace_url(trace_id)
                yield TraceHandle(
                    enabled=True,
                    trace_id=trace_id,
                    url=url,
                    observation=observation,
                    provider="langfuse",
                )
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
        as_type = _node_as_type(node_name)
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


# --------------------------------------------------------------------------- local backend
class LocalTraceStore:
    """Append-only per-task JSONL trace store (zero external dependencies)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()

    def path_for(self, task_id: str) -> Path:
        return self.root / task_id / "trace.jsonl"

    def append(self, task_id: str, record: dict[str, Any]) -> None:
        try:
            path = self.path_for(task_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            # Final safety net: no secret reaches trace.jsonl even if a caller forgot to redact.
            safe_record = redact_payload(record)
            line = json.dumps(safe_record, ensure_ascii=False, default=str)
            with self._lock:
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except Exception as exc:  # noqa: BLE001 - observability must never fail a task
            logger.warning("local trace write failed for task %s: %s", task_id, exc)

    def read(self, task_id: str) -> list[dict[str, Any]]:
        path = self.path_for(task_id)
        if not path.exists():
            return []
        events: list[dict[str, Any]] = []
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        events.append(item)
        except OSError:
            return []
        return events


class _LocalObservation:
    """Local span observation with the same update contract as a Langfuse observation."""

    def __init__(self, record: dict[str, Any], *, store: LocalTraceStore | None, task_id: str | None, started: float) -> None:
        self.record = record
        self._store = store
        self._task_id = task_id
        self._started = started
        self._lock = threading.Lock()
        self._closed = False

    def update(self, **kwargs: Any) -> None:
        with self._lock:
            if self._closed:
                return
            kwargs = redact_payload(kwargs)
            for key, value in kwargs.items():
                if value is None:
                    continue
                if key == "metadata" and isinstance(value, dict):
                    merged = dict(self.record.get("metadata") or {})
                    merged.update(value)
                    self.record["metadata"] = merged
                elif key == "usage_details" and isinstance(value, dict):
                    merged = dict(self.record.get("usage") or {})
                    merged.update(value)
                    self.record["usage"] = merged
                else:
                    self.record[key] = value

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            elapsed_ms = round((time.perf_counter() - self._started) * 1000, 1)
            self.record["ended_at"] = _utc_iso()
            self.record["duration_ms"] = elapsed_ms
            if "status" not in self.record:
                self.record["status"] = "error" if self.record.get("level") == "ERROR" else "ok"
            record = dict(self.record)
            task_id = self._task_id
        if self._store is not None and task_id:
            self._store.append(task_id, record)


class LocalTracer:
    """File-based observability backend used as default in ``local``/``auto`` modes and as Langfuse fallback."""

    def __init__(self, settings: Settings | None = None, *, store: LocalTraceStore | None = None) -> None:
        self.settings = settings or get_settings()
        self.store = store or LocalTraceStore(Path(self.settings.runs_dir))
        self.enabled = True
        self._active: contextvars.ContextVar[tuple[dict[str, Any], ...]] = contextvars.ContextVar(
            f"testpilot_local_spans_{id(self)}", default=()
        )

    @staticmethod
    def trace_id_for(task_id: str) -> str:
        return trace_id_for_task(task_id)

    def describe(self) -> dict[str, Any]:
        return {
            "provider": "local",
            "enabled": True,
            "configured": True,
            "host": "local-jsonl",
            "environment": self.settings.langfuse_environment,
            "release": self.settings.langfuse_effective_release,
            "sample_rate": 1.0,
            "public_key_hint": "",
            "trace_id_strategy": "sha256(task_id)[:16]",
            "sdk": "none",
            "mapping": {
                "task": "trace (session_id=task_id, metadata.task_id=task_id)",
                "node": "span",
                "llm_call": "generation",
            },
            "local_trace": "runs/{task_id}/trace.jsonl",
        }

    @contextmanager
    def _span(
        self,
        *,
        name: str,
        as_type: str,
        input: Any = None,
        output: Any = None,
        metadata: dict[str, Any] | None = None,
        model: str | None = None,
        model_parameters: dict[str, Any] | None = None,
        usage_details: dict[str, Any] | None = None,
        version: str | None = None,
        trace_id: str | None = None,
        task_id: str | None = None,
    ) -> Iterator[_LocalObservation]:
        stack = self._active.get()
        parent = stack[-1] if stack else None
        meta = dict(metadata or {})
        if parent is not None:
            trace_id = trace_id or parent.get("trace_id")
            task_id = task_id or parent.get("task_id")
        if not task_id:
            task_id = meta.get("task_id")
        if not trace_id and task_id:
            trace_id = trace_id_for_task(str(task_id))
        record: dict[str, Any] = {
            "trace_id": trace_id,
            "task_id": task_id,
            "span_id": uuid.uuid4().hex[:16],
            "parent_span_id": parent.get("span_id") if parent else None,
            "type": as_type,
            "name": name,
            "started_at": _utc_iso(),
            "input": redact_payload(input),
            "output": redact_payload(output),
            "metadata": redact_payload(meta),
            "status": "ok",
        }
        if model:
            record["model"] = model
        if model_parameters:
            record["model_parameters"] = redact_payload(model_parameters)
        if usage_details:
            record["usage"] = redact_payload(usage_details)
        if version:
            record["version"] = version
        started = time.perf_counter()
        observation = _LocalObservation(
            record,
            store=self.store,
            task_id=str(task_id) if task_id else None,
            started=started,
        )
        token = self._active.set(stack + (record,))
        exc_info: tuple[Any, Any, Any] = (None, None, None)
        try:
            yield observation
        except BaseException as exc:  # noqa: BLE001 - record and re-raise
            exc_info = sys.exc_info()
            observation.update(level="ERROR", status="error", status_message=f"{type(exc).__name__}: {exc}"[:500])
            raise
        finally:
            try:
                self._active.reset(token)
            except Exception:  # noqa: BLE001
                pass
            if exc_info[1] is not None and not observation.record.get("status_message"):
                observation.update(level="ERROR", status="error", status_message=f"{type(exc_info[1]).__name__}: {exc_info[1]}"[:500])
            observation.close()

    @contextmanager
    def task_context(
        self,
        task_id: str,
        *,
        name: str = "task.run",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[TraceHandle]:
        trace_id = self.trace_id_for(task_id)
        meta = {"task_id": task_id, **(metadata or {})}
        with self._span(
            name=name,
            as_type="task",
            input=input,
            metadata=meta,
            trace_id=trace_id,
            task_id=task_id,
        ) as observation:
            yield TraceHandle(enabled=True, trace_id=trace_id, url=None, observation=observation, provider="local")

    @contextmanager
    def node_context(
        self,
        node_name: str,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[_LocalObservation]:
        with self._span(
            name=f"node.{node_name}",
            as_type=_node_as_type(node_name),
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
    ) -> Iterator[_LocalObservation]:
        with self._span(
            name=name,
            as_type="generation",
            input=input,
            metadata=metadata or {},
            model=model,
            model_parameters=model_parameters or {},
            version=version,
        ) as observation:
            yield observation

    def trace_url(self, trace_id: str | None) -> str | None:
        return None

    def flush(self) -> None:
        return None

    def flush_async(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


# --------------------------------------------------------------------------- composite backend
class _CompositeObservation:
    """Fan-out observation wrapper updating multiple observability backends safely."""

    def __init__(self, observations: list[Any]) -> None:
        self._observations = [obs for obs in observations if obs is not None]

    def update(self, **kwargs: Any) -> None:
        for observation in self._observations:
            try:
                observation.update(**kwargs)
            except Exception:  # noqa: BLE001
                logger.debug("composite observation update failed", exc_info=True)


class ObservabilityTracer:
    """Normalized observability facade: ``off`` / ``local`` / ``langfuse`` / ``auto``.

    - ``off``: no-op, zero side effects.
    - ``local``: writes ``runs/{task_id}/trace.jsonl``; never imports or calls Langfuse.
    - ``langfuse``: uses Langfuse when configured and active; missing keys or SDK failure
      degrade gracefully to the local JSONL backend instead of failing the workflow.
    - ``auto``: Langfuse when keys are configured, otherwise local JSONL.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        langfuse_client: Any | None = None,
        local_store: LocalTraceStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        requested = self.settings.normalized_observability_mode
        if requested == "auto" and not self.settings.langfuse_enabled:
            # Backward compatible with LANGFUSE_ENABLED=false.
            requested = "off"
        self.requested_mode = requested
        self.degraded = False
        self.degraded_reason: str | None = None
        self._langfuse: LangfuseTracer | None = None
        self._local: LocalTracer | None = None

        if requested == "off":
            self.effective_mode = "off"
        elif requested == "local":
            self.effective_mode = "local"
            self._local = LocalTracer(self.settings, store=local_store)
        else:
            langfuse_ready = self.settings.langfuse_enabled and (
                langfuse_client is not None or self.settings.langfuse_configured
            )
            if langfuse_ready:
                candidate = LangfuseTracer(self.settings, client=langfuse_client)
                if candidate.enabled and langfuse_client is None and self.settings.langfuse_auth_check:
                    candidate.verify_connection()
                self._langfuse = candidate
                if candidate.enabled:
                    self.effective_mode = "langfuse"
                else:
                    self.effective_mode = "local"
                    self.degraded = True
                    self.degraded_reason = candidate.degraded_reason or "langfuse_unavailable"
            else:
                self.effective_mode = "local"
                self.degraded = True
                self.degraded_reason = (
                    "langfuse_disabled" if not self.settings.langfuse_enabled else "langfuse_not_configured"
                )
            # Always keep a local mirror as fallback/audit trail for non-off modes.
            self._local = LocalTracer(self.settings, store=local_store)
        self.enabled = self.effective_mode != "off"

    @property
    def provider(self) -> str:
        if not self.enabled:
            return "none"
        if self._langfuse is not None and self._langfuse.enabled and self.effective_mode == "langfuse":
            return "langfuse"
        return "local"

    @staticmethod
    def trace_id_for(task_id: str) -> str:
        return trace_id_for_task(task_id)

    def describe(self) -> dict[str, Any]:
        base_source = self._langfuse or LangfuseTracer(self.settings)
        info = dict(base_source.describe())
        langfuse_active = bool(self._langfuse is not None and self._langfuse.enabled and self.effective_mode == "langfuse")
        effective = "langfuse" if langfuse_active else ("local" if self.enabled else "off")
        degraded = self.degraded
        reason = self.degraded_reason
        if self.effective_mode == "langfuse" and not langfuse_active:
            effective = "local"
            degraded = True
            reason = reason or "langfuse_unavailable"
        info.update(
            {
                "provider": "langfuse" if effective == "langfuse" else ("local" if effective == "local" else "none"),
                "enabled": self.enabled,
                "configured": self.settings.langfuse_configured,
                "mode": self.requested_mode,
                "requested_mode": self.requested_mode,
                "effective_mode": effective,
                "degraded": degraded,
                "degraded_reason": reason,
                "auth_checked": bool(getattr(self._langfuse, "auth_checked", False)),
                "auth_check_enabled": bool(self.settings.langfuse_auth_check),
                "local_trace_enabled": bool(self.enabled and self._local is not None),
                "local_trace": "runs/{task_id}/trace.jsonl" if (self.enabled and self._local is not None) else None,
                "local_mirror_enabled": bool(self.enabled and self._local is not None),
                "local_fallback": bool(degraded and effective == "local" and self._local is not None),
            }
        )
        return info

    def local_trace_events(self, task_id: str) -> list[dict[str, Any]]:
        if self._local is None:
            return []
        return self._local.store.read(task_id)

    @contextmanager
    def task_context(
        self,
        task_id: str,
        *,
        name: str = "task.run",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[TraceHandle]:
        if not self.enabled:
            yield TraceHandle(enabled=False, trace_id=None, url=None, provider="none")
            return
        trace_id = self.trace_id_for(task_id)
        with ExitStack() as stack:
            observations: list[Any] = []
            url: str | None = None
            if self._local is not None:
                local_handle = stack.enter_context(
                    self._local.task_context(task_id, name=name, input=input, metadata=metadata)
                )
                observations.append(local_handle.observation)
            if self._langfuse is not None and self._langfuse.enabled:
                langfuse_handle = stack.enter_context(
                    self._langfuse.task_context(task_id, name=name, input=input, metadata=metadata)
                )
                if langfuse_handle.enabled:
                    observations.append(langfuse_handle.observation)
                    url = langfuse_handle.url
            yield TraceHandle(
                enabled=True,
                trace_id=trace_id,
                url=url,
                observation=_CompositeObservation(observations),
                provider=self.provider,
            )

    @contextmanager
    def node_context(
        self,
        node_name: str,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        if not self.enabled:
            yield _NULL_OBSERVATION
            return
        with ExitStack() as stack:
            observations: list[Any] = []
            if self._local is not None:
                observations.append(
                    stack.enter_context(self._local.node_context(node_name, input=input, metadata=metadata))
                )
            if self._langfuse is not None and self._langfuse.enabled:
                observations.append(
                    stack.enter_context(self._langfuse.node_context(node_name, input=input, metadata=metadata))
                )
            yield _CompositeObservation(observations)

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
    ) -> Iterator[Any]:
        if not self.enabled:
            yield _NULL_OBSERVATION
            return
        with ExitStack() as stack:
            observations: list[Any] = []
            if self._local is not None:
                observations.append(
                    stack.enter_context(
                        self._local.generation_context(
                            name,
                            model=model,
                            input=input,
                            model_parameters=model_parameters,
                            metadata=metadata,
                            version=version,
                        )
                    )
                )
            if self._langfuse is not None and self._langfuse.enabled:
                observations.append(
                    stack.enter_context(
                        self._langfuse.generation_context(
                            name,
                            model=model,
                            input=input,
                            model_parameters=model_parameters,
                            metadata=metadata,
                            version=version,
                        )
                    )
                )
            yield _CompositeObservation(observations)

    def trace_url(self, trace_id: str | None) -> str | None:
        if not self.enabled or not trace_id:
            return None
        if self._langfuse is not None and self._langfuse.enabled:
            try:
                return self._langfuse.trace_url(trace_id)
            except Exception:  # noqa: BLE001
                return None
        return None

    def flush(self) -> None:
        if self._langfuse is not None:
            self._langfuse.flush()

    def flush_async(self) -> None:
        if self._langfuse is not None:
            self._langfuse.flush_async()

    def shutdown(self) -> None:
        if self._langfuse is not None:
            self._langfuse.shutdown()


_TRACERS: dict[tuple[Any, ...], Any] = {}
_TRACERS_LOCK = threading.Lock()


def _settings_key(settings: Settings) -> tuple[Any, ...]:
    return (
        settings.normalized_observability_mode,
        str(settings.runs_dir),
        settings.langfuse_enabled,
        settings.langfuse_auth_check,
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


def get_tracer(settings: Settings | None = None) -> ObservabilityTracer:
    settings = settings or get_settings()
    key = _settings_key(settings)
    with _TRACERS_LOCK:
        tracer = _TRACERS.get(key)
        if tracer is None:
            tracer = ObservabilityTracer(settings)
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