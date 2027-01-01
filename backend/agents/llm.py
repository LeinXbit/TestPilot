"""LLM client with provider adapters, JSON-schema validation and bounded repair.

Providers:
- ollama: native local Ollama runtime (`/api/generate`, `format=json`, keep_alive).
- openai: any OpenAI-compatible chat completions endpoint.
- stub: deterministic unit-test double only (never used as product output).
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from backend.config import Settings, get_settings
from backend.llm import resolve_model
from backend.observability import tracing
from backend.security.redaction import redact_secrets
from backend.services.events import add_tokens, log_event, update_task

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)
_PROMPT_VERSION_RE = re.compile(r"^(?P<name>.+)_v(?P<version>\d+)$")
_DEFAULT_PROMPTS: dict[str, tuple[str, str]] = {
    "requirement": ("requirement", "v1"),
    "knowledge": ("knowledge_plan", "v1"),
    "test_design": ("test_design", "v1"),
    "review": ("review", "v1"),
    "defect": ("defect", "v1"),
}


def _prompt_meta(node: str, prompt_name: str | None = None) -> tuple[str, str]:
    """Resolve (prompt_name, prompt_version) for Langfuse generation metadata."""
    raw = prompt_name or ""
    if not raw:
        short = node[:-6] if node.endswith("_agent") else node
        return _DEFAULT_PROMPTS.get(short, (short or "unknown", "v1"))
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    if base.endswith(".md"):
        base = base[:-3]
    match = _PROMPT_VERSION_RE.match(base)
    if match:
        return match.group("name"), f"v{match.group('version')}"
    return base, "v1"


class LLMError(RuntimeError):
    pass


class LLMConfigurationError(LLMError):
    pass


class StructuredOutputError(LLMError):
    """Raised when the LLM cannot produce schema-valid output within repair budget."""

    def __init__(self, message: str, *, raw: str = "", attempts: int = 1):
        super().__init__(message)
        self.raw = raw
        self.attempts = attempts


@dataclass
class LLMResult:
    data: Any
    attempts: int
    prompt_tokens: int
    completion_tokens: int
    mode: str
    model: str = ""
    latency_ms: float = 0.0
    raw: str = ""


def _extract_json(text: str) -> Any:
    cleaned = _FENCE_RE.sub("", (text or "").strip()).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start:end + 1])
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end > start:
            return json.loads(cleaned[start:end + 1])
        raise


def _compact_context(context: dict[str, Any], limit: int = 9000) -> str:
    text = json.dumps(context, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) <= limit:
        return text
    return text[:limit] + "...(truncated)"


def _schema_hint(schema_cls: type[BaseModel]) -> str:
    """A compact shape hint; full JSON Schema is too expensive for tiny local models."""
    try:
        schema = schema_cls.model_json_schema()
    except Exception:  # noqa: BLE001
        return "Return a JSON object."
    # Strip verbose titles/descriptions iteratively to save local-model tokens.
    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in {"title", "description", "default"}}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    compact = json.dumps(strip(schema), ensure_ascii=False, separators=(",", ":"))
    if len(compact) > 1800:
        compact = compact[:1800]
    return f"JSON schema: {compact}"


class LLMClient:
    def __init__(
        self,
        settings: Settings | None = None,
        task_id: str | None = None,
        *,
        node: str | None = None,
        model_override: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.task_id = task_id
        self.node = node
        self.model_override = model_override
        self._client: Any = None  # OpenAI client injection point used by tests
        self._http: httpx.Client | None = None
        self.resolved = resolve_model(node, self.settings, model_override)
        self.tracer = tracing.get_tracer(self.settings)

    def _generation(self, node: str, attempt: int, *, input: Any, prompt_name: str | None = None):
        """Create a Langfuse Generation observation for one model request attempt."""
        pname, pver = _prompt_meta(node, prompt_name)
        model_parameters: dict[str, Any] = {"temperature": self.resolved.temperature}
        if self.resolved.provider == "ollama":
            model_parameters.update(
                {
                    "num_predict": self.resolved.num_predict,
                    "num_ctx": self.resolved.num_ctx,
                    "keep_alive": self.resolved.keep_alive,
                    "format": "json",
                }
            )
        elif self.resolved.provider == "openai":
            model_parameters["response_format"] = "json_object"
        return self.tracer.generation_context(
            name=f"llm.{node}",
            model=self.resolved.model,
            input=input,
            model_parameters=model_parameters,
            metadata={
                "task_id": self.task_id or "",
                "node": node,
                "attempt": attempt,
                "provider": self.resolved.provider,
                "prompt_name": pname,
                "prompt_version": pver,
            },
            version=pver,
        )

    # ------------------------------------------------------------------ helpers
    def _event(self, node: str, payload: dict[str, Any], duration_ms: float | None = None) -> None:
        if not self.task_id:
            return
        try:
            log_event(self.task_id, node, "llm_call", payload, duration_ms=duration_ms)
        except Exception:  # noqa: BLE001
            logger.debug("event logging failed", exc_info=True)

    def _save_raw(self, node: str, attempt: int, raw: str) -> None:
        if not self.task_id:
            return
        try:
            raw_dir = self.settings.runs_dir / self.task_id / "raw"
            raw_dir.mkdir(parents=True, exist_ok=True)
            path = raw_dir / f"{node}.attempt{attempt}.txt"
            # Raw model output is kept for debugging but never with credential-like text.
            path.write_text(redact_secrets(raw or ""), encoding="utf-8")
        except Exception:  # noqa: BLE001
            logger.debug("raw response save failed", exc_info=True)

    def _add_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        if self.task_id and (prompt_tokens or completion_tokens):
            try:
                add_tokens(self.task_id, prompt_tokens, completion_tokens)
            except Exception:  # noqa: BLE001
                logger.debug("add_tokens failed", exc_info=True)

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
        mode = self.resolved.provider
        if mode == "stub":
            return self._structured_stub(node, schema_cls, context)
        if mode == "ollama":
            return self._structured_ollama(
                node, schema_cls, system_prompt, context, num_predict=num_predict, prompt_name=prompt_name
            )
        return self._structured_openai(node, schema_cls, system_prompt, context, prompt_name=prompt_name)

    # ------------------------------------------------------------------- stub
    def _structured_stub(self, node: str, schema_cls: type[T], context: dict[str, Any]) -> LLMResult:
        from backend.agents import offline

        raw_data = offline.respond(node, context)
        data = schema_cls.model_validate(raw_data)
        label = "offline" if self.settings.llm_mode == "offline" else "stub"
        raw = json.dumps(raw_data, ensure_ascii=False)
        self._save_raw(node, 1, raw)
        self._event(
            node,
            {"mode": label, "model": "stub", "attempt": 1, "ok": True, "tokens_in": 0, "tokens_out": 0, "stub": True},
            duration_ms=0.0,
        )
        return LLMResult(data=data, attempts=1, prompt_tokens=0, completion_tokens=0, mode=label, model="stub", raw=raw)

    # ------------------------------------------------------------------ ollama
    def _http_client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(
                base_url=self.resolved.base_url.rstrip("/"),
                timeout=httpx.Timeout(self.resolved.timeout_s, connect=5.0),
            )
        return self._http

    def _ollama_generate(self, prompt: str, num_predict: int | None = None) -> tuple[str, int, int, float]:
        payload = {
            "model": self.resolved.model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            # Structured agent output must be the JSON answer, not hidden reasoning.
            # Thinking-capable local models (e.g. Qwen3.5) otherwise spend the whole
            # num_predict budget in the separate `thinking` field and return an empty
            # `response`, which breaks JSON schema validation.
            "think": False,
            "keep_alive": self.resolved.keep_alive,
            "options": {
                "temperature": self.resolved.temperature,
                "num_predict": int(num_predict or self.resolved.num_predict),
                "num_ctx": int(self.resolved.num_ctx),
            },
        }
        started = time.perf_counter()
        try:
            response = self._http_client().post("/api/generate", json=payload)
        except httpx.TimeoutException as exc:
            raise LLMError(f"Ollama request timed out after {self.resolved.timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama unreachable at {self.resolved.base_url}: {exc}") from exc
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        if response.status_code != 200:
            raise LLMError(f"Ollama HTTP {response.status_code}: {response.text[:400]}")
        data = response.json()
        text = str(data.get("response") or "")
        return text, int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0), elapsed_ms

    def _structured_ollama(
        self,
        node: str,
        schema_cls: type[T],
        system_prompt: str,
        context: dict[str, Any],
        *,
        num_predict: int | None = None,
        prompt_name: str | None = None,
    ) -> LLMResult:
        if not self.resolved.base_url or not self.resolved.model:
            raise LLMConfigurationError("OLLAMA_BASE_URL / OLLAMA_MODEL 未配置")
        base_prompt = (
            f"{system_prompt}\n\n"
            f"INPUT:\n{_compact_context(context)}\n\n"
            "Return ONE valid JSON object only. No markdown, no commentary."
        )
        prompt = base_prompt
        total_in = total_out = 0
        attempts = self.settings.max_repair + 1
        last_error = ""
        last_raw = ""
        total_latency = 0.0
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            call_failed = False
            with self._generation(node, attempt, input={"prompt": prompt}, prompt_name=prompt_name) as gen:
                try:
                    raw, tokens_in, tokens_out, _elapsed = self._ollama_generate(prompt, num_predict=num_predict)
                except Exception as exc:  # noqa: BLE001 - network or runtime failure, retry once
                    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                    total_latency += elapsed_ms
                    last_error = str(exc)
                    gen.update(level="ERROR", status_message=last_error[:500], metadata={"duration_ms": elapsed_ms})
                    payload = {
                        "mode": "ollama", "model": self.resolved.model, "attempt": attempt,
                        "ok": False, "error": last_error[:300], "tokens_in": 0, "tokens_out": 0,
                    }
                    self._event(node, payload, duration_ms=elapsed_ms)
                    if attempt >= attempts:
                        raise LLMError(f"Ollama call failed after {attempts} attempts: {last_error}") from exc
                    call_failed = True
                if not call_failed:
                    total_in += tokens_in
                    total_out += tokens_out
                    self._add_tokens(tokens_in, tokens_out)
                    self._save_raw(node, attempt, raw)
                    last_raw = raw
                    gen.update(
                        output=raw,
                        usage_details={"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
                    )
                    try:
                        parsed = _extract_json(raw)
                        data = schema_cls.model_validate(parsed)
                    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                        if isinstance(exc, ValidationError):
                            error_text = json.dumps(
                                [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()][:6],
                                ensure_ascii=False,
                            )
                        else:
                            error_text = str(exc)[:500]
                        last_error = error_text
                        gen.update(level="WARNING", status_message=f"invalid structured output: {error_text[:400]}")
                        payload = {
                            "mode": "ollama", "model": self.resolved.model, "attempt": attempt,
                            "ok": False, "error": error_text[:500], "tokens_in": tokens_in, "tokens_out": tokens_out,
                            "latency_ms": _elapsed,
                        }
                        self._event(node, payload, duration_ms=_elapsed)
                        total_latency += _elapsed
                        if attempt < attempts:
                            # Re-send the same bounded input plus a short repair note (never append the
                            # long previous output: with a small local context it would crowd out space).
                            prompt = (
                                f"{base_prompt}\n\n"
                                f"REPAIR: previous output was invalid ({error_text[:220]}). "
                                "Return ONE complete, syntactically valid, compact JSON object only. "
                                "Keep every string short; close all braces/brackets."
                            )
                    else:
                        gen.update(level="DEFAULT")
                        payload = {
                            "mode": "ollama", "model": self.resolved.model, "attempt": attempt, "ok": True,
                            "tokens_in": tokens_in, "tokens_out": tokens_out, "latency_ms": _elapsed,
                            "total_duration_ms": round(total_latency + _elapsed, 1),
                        }
                        self._event(node, payload, duration_ms=_elapsed)
                        return LLMResult(
                            data=data,
                            attempts=attempt,
                            prompt_tokens=total_in,
                            completion_tokens=total_out,
                            mode="ollama",
                            model=self.resolved.model,
                            latency_ms=round(total_latency + _elapsed, 1),
                            raw=last_raw,
                        )
            if call_failed:
                time.sleep(0.5)
                continue
        raise StructuredOutputError(
            f"ollama structured output failed after {attempts} attempts: {last_error}",
            raw=last_raw,
            attempts=attempts,
        )

    # ------------------------------------------------------------------ openai
    def _get_openai(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.resolved.api_key or self.resolved.api_key == "sk-xxx":
            raise LLMConfigurationError("LLM_API_KEY 未配置")
        from openai import OpenAI

        # OpenAI-compatible endpoints can spend >120s generating large structured
        # business/test designs; keep a generous floor while honoring larger configs.
        timeout = max(float(self.resolved.timeout_s or 120.0), 240.0)
        self._client = OpenAI(
            api_key=self.resolved.api_key,
            base_url=self.resolved.base_url,
            timeout=timeout,
            max_retries=1,
        )
        return self._client

    def _structured_openai(
        self,
        node: str,
        schema_cls: type[T],
        system_prompt: str,
        context: dict[str, Any],
        *,
        prompt_name: str | None = None,
    ) -> LLMResult:
        client = self._get_openai()
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, default=str)},
        ]
        total_in = total_out = 0
        max_attempts = self.settings.max_repair + 1
        last_error = ""
        last_raw = ""

        def _complete(current_messages: list[dict[str, str]]):
            started = time.perf_counter()
            response = client.chat.completions.create(
                model=self.resolved.model,
                messages=current_messages,
                response_format={"type": "json_object"},
                temperature=self.resolved.temperature,
            )
            return response, round((time.perf_counter() - started) * 1000, 1)

        for attempt in range(1, max_attempts + 1):
            with self._generation(
                node, attempt, input={"messages": messages}, prompt_name=prompt_name
            ) as gen:
                try:
                    response, latency_ms = _complete(messages)
                except Exception as exc:  # noqa: BLE001 - record and re-raise provider error
                    message = str(exc)
                    lowered = message.lower()
                    gen.update(level="ERROR", status_message=f"{type(exc).__name__}: {message}"[:500])
                    if "model" in lowered and any(
                        marker in lowered
                        for marker in (
                            "does not exist",
                            "not found",
                            "not exist",
                            "invalid model",
                            "unknown model",
                            "no such model",
                        )
                    ):
                        raise LLMConfigurationError(
                            f"模型配置不可用（{self.resolved.model}）：{message[:240]}"
                        ) from exc
                    raise
                raw = response.choices[0].message.content or ""
                usage = getattr(response, "usage", None)
                p_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                c_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                total_in += p_tokens
                total_out += c_tokens
                self._add_tokens(p_tokens, c_tokens)
                self._save_raw(node, attempt, raw)
                last_raw = raw
                gen.update(
                    output=raw,
                    usage_details={"prompt_tokens": p_tokens, "completion_tokens": c_tokens},
                    metadata={"duration_ms": latency_ms},
                )
                try:
                    parsed = _extract_json(raw)
                    data = schema_cls.model_validate(parsed)
                except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                    if isinstance(exc, ValidationError):
                        error_text = json.dumps(
                            [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()][:6],
                            ensure_ascii=False,
                        )
                    else:
                        error_text = str(exc)[:500]
                    last_error = error_text
                    gen.update(level="WARNING", status_message=f"invalid structured output: {error_text[:400]}")
                    self._event(
                        node,
                        {"mode": "openai", "model": self.resolved.model, "attempt": attempt, "ok": False,
                         "error": error_text[:400], "tokens_in": p_tokens, "tokens_out": c_tokens, "latency_ms": latency_ms},
                        duration_ms=latency_ms,
                    )
                    messages = [
                        *messages,
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": f"你的输出未通过 JSON/Schema 校验：{error_text}。请返回修复后的完整 JSON，只输出 JSON。"},
                    ]
                    continue
                gen.update(level="DEFAULT")
                self._event(
                    node,
                    {"mode": "openai", "model": self.resolved.model, "attempt": attempt, "ok": True,
                     "tokens_in": p_tokens, "tokens_out": c_tokens, "latency_ms": latency_ms},
                    duration_ms=latency_ms,
                )
                return LLMResult(
                    data=data,
                    attempts=attempt,
                    prompt_tokens=total_in,
                    completion_tokens=total_out,
                    mode="openai",
                    model=self.resolved.model,
                    latency_ms=latency_ms,
                    raw=last_raw,
                )
        raise StructuredOutputError(
            f"structured output failed after {max_attempts} attempts: {last_error}",
            raw=last_raw,
            attempts=max_attempts,
        )

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None
        if self._client is not None and hasattr(self._client, "close"):
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None