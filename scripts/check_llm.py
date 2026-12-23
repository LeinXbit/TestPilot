"""Quick connectivity check for the configured LLM and embedding endpoints."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel  # noqa: E402

from backend.agents.llm import LLMClient  # noqa: E402
from backend.config import get_settings  # noqa: E402
from backend.rag.embedding import EmbeddingClient  # noqa: E402


class PingSchema(BaseModel):
    message: str


def main() -> int:
    settings = get_settings()
    print(f"LLM_MODE={settings.llm_mode}  model={settings.llm_model}  base_url={settings.llm_base_url}")
    if settings.llm_mode == "offline":
        print("[OK] offline 模式：不会调用外部模型，可运行测试与演示。")
        print("     需要真实模型时在 .env 中设置 LLM_MODE=api 并填写 LLM_API_KEY。")
    else:
        try:
            result = LLMClient(settings).structured(
                node="check_llm",
                schema_cls=PingSchema,
                system_prompt='你是连通性检查助手。只输出 JSON：{"message": "pong"}',
                context={"ping": "pong"},
            )
            print(f"[OK] LLM 调用成功: {result.data.model_dump()}  tokens={result.prompt_tokens}/{result.completion_tokens}")
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] LLM 调用失败: {exc}")
            return 1

    embedding = EmbeddingClient(settings)
    if embedding.enabled:
        vectors = embedding.embed(["TestPilot embedding connectivity check"])
        if vectors:
            print(f"[OK] Embedding 调用成功: dim={len(vectors[0])} model={settings.embedding_model}")
        else:
            print("[WARN] Embedding 调用失败，知识库将退化为关键词检索（不影响主流程）。")
    else:
        print("[INFO] Embedding 未配置或处于 offline 模式，知识库使用关键词检索。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())