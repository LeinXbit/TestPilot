"""OpenAI-compatible LLM client with JSON mode, Pydantic validation and repair loop."""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from backend.agents import offline
from backend.config import Settings, get_settings
from backend.services.events import add_tokens, log_event

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class StructuredOutputError(LLMError):
    pass


@dataclass
class LLMResult:
    data: Any
    raw: str
    attempts: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _extract_json(raw: str) -> Any:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _format_errors(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors()[:15]:
            loc = ".".join(str(p) for p in error.get("loc", ()))
            parts.append(f"{loc}: {error.get('msg')}")
        return "; ".join(parts)[:1800]
    return str(exc)[:1800]


class LLMClient:
    def __init__(self, settings: Settings | None = None, task_id: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.task_id = task_id
        self._client = None

    # ------------------------------------------------------------------ public
    def structured(self, *, node: str, schema_cls: type, system_prompt: str, context: dict[str, Any]) -> LLMResult:
        """Return a validated instance of ``schema_cls`` or raise StructuredOutputError."""
        if self.settings.llm_mode == "offline":
            return self._structured_offline(node, schema_cls, context)
        return self._structured_api(node, schema_cls, system_prompt, context)

    # ---------------------------------------------------------------- offline
    def _structured_offline(self, node: str, schema_cls: type, context: dict[str, Any]) -> LLMResult:
        payload = offline.respond(node, context)
        raw = json.dumps(payload, ensure_ascii=False, indent=2)
        data = schema_cls.model_validate(payload)
        self._save_raw(node, 1, raw, ok=True)
        self._event(node, {"mode": "offline", "attempt": 1, "ok": True, "tokens_in": 0, "tokens_out": 0, "duration_ms": 0.0})
        return LLMResult(data=data, raw=raw, attempts=1)

    # -------------------------------------------------------------------- api
    def _get_client(self):
        if self._client is None:
            api_key = self.settings.llm_api_key.strip()
            if not api_key or api_key == "sk-xxx":
                raise LLMError("LLM_API_KEY 未配置：请在 .env 中填入有效 Key，或设置 LLM_MODE=offline 使用离线演示桩")
            from openai import OpenAI

            self._client = OpenAI(
                api_key=api_key,
                base_url=self.settings.llm_base_url,
                timeout=90.0,
                max_retries=1,
            )
        return self._client

    def _structured_api(self, node: str, schema_cls: type, system_prompt: str, context: dict[str, Any]) -> LLMResult:
        client = self._get_client()
        user_content = "输入上下文（JSON）：\n" + json.dumps(context, ensure_ascii=False, indent=2)
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        total_in = total_out = 0
        last_raw = ""
        last_error = ""

        for attempt in range(1, self.settings.max_repair + 2):
            started = time.perf_counter()
            try:
                response = client.chat.completions.create(
                    model=self.settings.llm_model,
                    messages=messages,
                    temperature=self.settings.llm_temperature,
                    response_format={"type": "json_object"},
                )
            except Exception as exc:  # noqa: BLE001
                raise LLMError(f"LLM 调用失败（{node}）：{exc}") from exc

            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            raw = (response.choices[0].message.content or "").strip()
            last_raw = raw
            usage = getattr(response, "usage", None)
            tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
            tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
            total_in += tokens_in
            total_out += tokens_out
            if self.task_id:
                try:
                    add_tokens(self.task_id, tokens_in, tokens_out)
                except Exception:  # noqa: BLE001
                    logger.warning("failed to record token usage", exc_info=True)

            try:
                parsed = _extract_json(raw)
                data = schema_cls.model_validate(parsed)
            except Exception as exc:  # noqa: BLE001 - JSONDecodeError / ValidationError
                last_error = _format_errors(exc)
                self._save_raw(node, attempt, raw, ok=False, error=last_error)
                self._event(
                    node,
                    {
                        "mode": "api", "attempt": attempt, "ok": False, "tokens_in": tokens_in,
                        "tokens_out": tokens_out, "duration_ms": duration_ms, "error": last_error[:400],
                    },
                )
                if attempt > self.settings.max_repair:
                    break
                messages.append({"role": "assistant", "content": raw[:6000]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "上一次输出未通过 JSON Schema 校验。错误如下：\n"
                            f"{last_error}\n请只返回修正后的完整 JSON 对象，不要 Markdown 代码块，不要解释文字。"
                        ),
                    }
                )
                continue

            self._save_raw(node, attempt, raw, ok=True)
            self._event(
                node,
                {
                    "mode": "api", "attempt": attempt, "ok": True, "tokens_in": tokens_in,
                    "tokens_out": tokens_out, "duration_ms": duration_ms,
                },
            )
            return LLMResult(data=data, raw=raw, attempts=attempt, prompt_tokens=total_in, completion_tokens=total_out)

        self._save_raw(node, self.settings.max_repair + 1, last_raw, ok=False, error=last_error)
        raise StructuredOutputError(f"{node} 结构化输出校验失败（已重试 {self.settings.max_repair} 次）：{last_error}")

    # --------------------------------------------------------------- helpers
    def _save_raw(self, node: str, attempt: int, raw: str, *, ok: bool, error: str | None = None) -> None:
        if not self.task_id:
            return
        try:
            raw_dir = Path(self.settings.runs_dir) / self.task_id / "raw"
            raw_dir.mkdir(parents=True, exist_ok=True)
            payload = {"node": node, "attempt": attempt, "ok": ok, "error": error, "raw": raw}
            (raw_dir / f"{node}_attempt{attempt}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            logger.warning("failed to persist raw LLM response", exc_info=True)

    def _event(self, node: str, payload: dict[str, Any]) -> None:
        if not self.task_id:
            return
        try:
            log_event(self.task_id, node, "llm_call", payload)
        except Exception:  # noqa: BLE001
            logger.warning("failed to log llm_call event", exc_info=True)