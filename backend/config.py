"""Application configuration loaded from environment / .env."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _abs_path(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "TestPilot"
    # api = real OpenAI-compatible LLM; offline = deterministic local stub (tests / demo without key)
    llm_mode: Literal["api", "offline"] = "api"
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"

    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_api_key: str = ""
    embedding_model: str = "BAAI/bge-m3"

    database_url: str = "sqlite:///./data/testpilot.db"
    knowledge_dir: Path = Path("./knowledge_base")
    reports_dir: Path = Path("./reports")
    runs_dir: Path = Path("./runs")

    mock_api_base_url: str = "http://127.0.0.1:8001"
    allowed_target_hosts: str = "127.0.0.1,localhost"
    mock_bug_mode: bool = False

    llm_temperature: float = 0.1
    max_repair: int = 2
    rag_top_k: int = 3
    rag_min_score: float = 0.35
    request_timeout_s: float = 5.0
    suite_timeout_s: int = 90

    @field_validator("knowledge_dir", "reports_dir", "runs_dir", mode="after")
    @classmethod
    def _resolve_dir(cls, value: Path) -> Path:
        return _abs_path(value)

    @property
    def allowed_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.allowed_target_hosts.split(",") if h.strip()}

    @property
    def sqlite_path(self) -> Path:
        """Absolute filesystem path for the SQLite database (used by sqlite3 checkpointer)."""
        url = self.database_url
        if not url.startswith("sqlite:///"):
            raise ValueError("Only sqlite:/// URLs are supported in V1")
        raw = url[len("sqlite:///"):]
        return _abs_path(raw)

    def ensure_dirs(self) -> None:
        for path in (self.sqlite_path.parent, self.reports_dir, self.runs_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()