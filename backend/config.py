"""Application configuration loaded from environment / .env."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_OBSERVABILITY_MODE_ALIASES = {
    "auto": "auto",
    "langfuse": "langfuse",
    "cloud": "langfuse",
    "local": "local",
    "file": "local",
    "jsonl": "local",
    "off": "off",
    "none": "off",
    "disabled": "off",
    "noop": "off",
}


def normalize_observability_mode(value: str | None) -> str:
    raw = str(value or "auto").strip().lower()
    return _OBSERVABILITY_MODE_ALIASES.get(raw, "auto")


def _abs_path(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # TESTPILOT_ENV_FILE lets tests/deployments point at a specific env file;
        # automated tests set it to a nonexistent path so local developer secrets are never loaded.
        env_file=(os.environ.get("TESTPILOT_ENV_FILE") or str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "TestPilot"
    app_version: str = "0.9.0"

    # openai = any OpenAI-compatible API (product default); ollama = optional local runtime;
# api is accepted as an alias of openai; stub / offline are deterministic test doubles.
    llm_mode: Literal["ollama", "openai", "api", "stub", "offline"] = "openai"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "codellama-test:latest"
    ollama_num_ctx: int = 2048
    ollama_num_predict: int = 620
    ollama_keep_alive: str = "30m"
    ollama_timeout_s: float = 180.0

    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    # Provider-neutral model layer (see backend/llm): optional JSON profiles + per-agent routing.
    llm_providers_json: str = ""
    llm_agent_models_json: str = ""

    # Replaceable per-role agent runtimes (see backend/agent_runtime). Local-only config, e.g.
    # AGENT_RUNTIMES_JSON={"test_design":{"type":"command","command":["my-agent-cli"],"timeout_s":180}}
    # Only reasoning roles can be replaced; validator/executor/approval stay deterministic.
    agent_runtimes_json: str = ""

    # Local hashing embedding enables hybrid retrieval without any external dependency.
    # Set EMBEDDING_PROVIDER=openai to use an OpenAI-compatible embedding endpoint.
    embedding_provider: Literal["local", "openai"] = "local"
    embedding_dim: int = 384
    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_api_key: str = ""
    embedding_model: str = "BAAI/bge-m3"

    # Observability modes (normalized): off | local | langfuse | auto.
    # auto = Langfuse when keys are configured, otherwise local JSONL fallback;
    # local = always write runs/{task_id}/trace.jsonl without any network dependency;
    # langfuse = prefer Langfuse and gracefully degrade to local when keys are missing.
    observability_mode: str = "auto"
    # Optional Langfuse observability (task -> Trace, LangGraph node -> Span, LLM call -> Generation).
    # Tracing is disabled automatically when public/secret keys are blank; the core workflow never depends on it.
    langfuse_enabled: bool = True
    # Run one blocking auth/connectivity probe when Langfuse is selected for the first time.
    # On failure tracing degrades to local JSONL instead of claiming Langfuse is active.
    # Set false to trust configured credentials without a network probe (air-gapped/offline dev).
    langfuse_auth_check: bool = True
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://127.0.0.1:3000"
    langfuse_environment: str = "development"
    langfuse_release: str = ""
    langfuse_sample_rate: float = 1.0
    langfuse_timeout_s: int = 5
    langfuse_flush_at: int = 20
    langfuse_flush_interval: float = 2.0

    # local = vectors stored in SQLite; qdrant = optional Docker middleware (see docker-compose.yml)
    vector_backend: Literal["local", "qdrant"] = "local"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_collection: str = "testpilot_kb"
    redis_url: str = "redis://127.0.0.1:6380/0"

    database_url: str = "sqlite:///./data/testpilot.db"
    knowledge_dir: Path = Path("./knowledge_base")
    reports_dir: Path = Path("./reports")
    runs_dir: Path = Path("./runs")

    mock_api_base_url: str = "http://127.0.0.1:8001"
    gin_vue_admin_base_url: str = "http://127.0.0.1:8888"
    gin_vue_admin_username: str = "admin"
    gin_vue_admin_password: str = "123456"
    gin_vue_admin_swagger_path: Path = Path("./vendor/gin-vue-admin/server/docs/swagger.json")
    allowed_target_hosts: str = "127.0.0.1,localhost"
    mock_bug_mode: bool = False

    # ---------------------------------------------------------------- outbound safety (Phase 1)
    # Special-use ranges (link-local/metadata, multicast, unspecified, reserved) are denied
    # even for explicitly authorized targets unless this escape hatch is enabled.
    target_allow_special_ips: bool = False
    # Local OpenAPI spec files may only be read from these directories (comma separated,
    # relative paths resolve against PROJECT_ROOT). Blank = project root only.
    openapi_allowed_dirs: str = ""
    openapi_max_bytes: int = 2 * 1024 * 1024
    # External command Agent Runtime policy. Only listed executable basenames may run and
    # explicit executable paths must live in PATH, the project venv or runtime_allowed_bin_dirs.
    runtime_allowed_executables: str = "python,python3,node,npx,codex,claude,uv,uvx"
    runtime_allowed_bin_dirs: str = ""
    # Working directories for external runtimes must stay inside these roots (comma separated).
    runtime_allowed_work_dirs: str = ""

    # ---------------------------------------------------------------- control-plane security
    # Explicit admin token for HTTP API access. When blank, a random token is generated
    # on first use and stored in admin_token_file (default: data/admin_token, chmod 600).
    # The local browser console can bootstrap the token from loopback only.
    admin_api_token: str = ""
    admin_token_file: Path = Path("./data/admin_token")
    admin_allow_local_bootstrap: bool = True
    cors_allow_origins: str = (
        "http://127.0.0.1:8000,http://localhost:8000,"
        "http://127.0.0.1:5173,http://localhost:5173"
    )
    # At-rest encryption key for API keys and target credentials. Blank = auto-generated
    # in data/secret.key (chmod 600); override with TESTPILOT_SECRET_KEY in production.
    secret_encryption_key: str = ""
    secret_key_file: Path = Path("./data/secret.key")
    runtime_max_output_bytes: int = 1_000_000

    llm_temperature: float = 0.1
    max_repair: int = 2
    requirement_chunk_chars: int = 450
    rag_top_k: int = 4
    rag_min_score: float = 0.12
    knowledge_max_rounds: int = 2
    review_max_repair: int = 2
    min_design_cases: int = 8
    request_timeout_s: float = 8.0
    suite_timeout_s: int = 120

    # Background job reliability: durable job records, heartbeats and cancellation.
    job_timeout_s: int = 1800
    job_heartbeat_timeout_s: int = 300

    @field_validator("knowledge_dir", "reports_dir", "runs_dir", "admin_token_file", "secret_key_file", mode="after")
    @classmethod
    def _resolve_dir(cls, value: Path) -> Path:
        return _abs_path(value)

    @property
    def allowed_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.allowed_target_hosts.split(",") if h.strip()}

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip().rstrip("/") for item in self.cors_allow_origins.split(",") if item.strip() and item.strip() != "*"]

    @property
    def sqlite_path(self) -> Path:
        """Absolute filesystem path for the SQLite database (used by sqlite3 checkpointer)."""
        url = self.database_url
        if not url.startswith("sqlite:///"):
            raise ValueError("Only sqlite:/// URLs are supported in V1")
        raw = url[len("sqlite:///"):]
        return _abs_path(raw)

    @property
    def effective_llm_mode(self) -> str:
        if self.llm_mode in {"stub", "offline"}:
            return "stub"
        if self.llm_mode in {"openai", "api"}:
            return "openai"
        return "ollama"

    @property
    def llm_configured(self) -> bool:
        mode = self.effective_llm_mode
        if mode == "stub":
            return True
        if mode == "ollama":
            return bool(self.ollama_base_url.strip() and self.ollama_model.strip())
        return bool(self.llm_api_key.strip() and self.llm_api_key.strip() != "sk-xxx")

    @property
    def embedding_configured(self) -> bool:
        if self.embedding_provider == "local":
            return True
        return bool(self.embedding_api_key.strip())

    @property
    def normalized_observability_mode(self) -> str:
        return normalize_observability_mode(self.observability_mode)

    @property
    def langfuse_configured(self) -> bool:
        if not self.langfuse_enabled:
            return False
        public = self.langfuse_public_key.strip()
        secret = self.langfuse_secret_key.strip()
        if not public or not secret:
            return False
        placeholder_tokens = {"pk-lf-xxx", "sk-lf-xxx", "your-public-key", "your-secret-key"}
        return public.lower() not in placeholder_tokens and secret.lower() not in placeholder_tokens

    @property
    def langfuse_effective_release(self) -> str:
        return self.langfuse_release.strip() or f"testpilot@{self.app_version}"

    @property
    def model_name(self) -> str:
        mode = self.effective_llm_mode
        if mode == "ollama":
            return self.ollama_model
        if mode == "openai":
            return self.llm_model
        return "stub"

    def ensure_dirs(self) -> None:
        for path in (self.sqlite_path.parent, self.reports_dir, self.runs_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
