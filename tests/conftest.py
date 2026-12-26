from __future__ import annotations

import os
import shlex
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Ensure real network LLM / observability backends are never called during the default test run.
# Point Settings at a nonexistent env file so a developer's local .env (real keys/hosts) is not loaded.
os.environ.setdefault("TESTPILOT_ENV_FILE", str(PROJECT_ROOT / ".env.test-isolated"))
os.environ.setdefault("LLM_MODE", "offline")
os.environ["OBSERVABILITY_MODE"] = "auto"
os.environ["LANGFUSE_ENABLED"] = "true"
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["LANGFUSE_HOST"] = "http://127.0.0.1:3000"
os.environ["LANGFUSE_ENVIRONMENT"] = "test"
os.environ["LANGFUSE_AUTH_CHECK"] = "true"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(autouse=True)
def _runtime_test_interpreter(tmp_path, monkeypatch):
    """Keep Runtime tests hermetic across Windows and POSIX Python installs.

    The production command-runtime allowlist deliberately permits stable command
    names (``python`` / ``python3``), not arbitrary versioned binaries.  On CI
    (and many POSIX installs) ``sys.executable`` resolves to ``python3.11``, so
    running it directly would exercise a name the production policy must reject.
    Point the tests at a tiny ``python`` wrapper that execs the current test
    interpreter, and explicitly trust only that wrapper directory.
    """
    monkeypatch.setenv("RUNTIME_ALLOWED_EXECUTABLES", "python,python3,node,npx,codex,claude,uv,uvx")
    monkeypatch.setenv("RUNTIME_ALLOWED_BIN_DIRS", "")

    real_python = Path(sys.executable).resolve()
    stem = real_python.name.lower()
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    if stem in {"python", "python3"}:
        return

    bin_dir = tmp_path / "runtime-test-bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "python"
    wrapper.write_text(
        f"#!/bin/sh\nexec {shlex.quote(str(real_python))} \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("RUNTIME_ALLOWED_BIN_DIRS", str(bin_dir))
    monkeypatch.setattr(sys, "executable", str(wrapper))


@pytest.fixture(scope="session")
def mock_server() -> str:
    """Run the mock e-commerce API in a background uvicorn server for executor tests."""
    import uvicorn

    port = _free_port()
    os.environ["MOCK_BUG_MODE"] = "0"
    config = uvicorn.Config("mock_api.main:app", host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:  # pragma: no cover
        raise RuntimeError("mock server did not start")
    yield base_url
    server.should_exit = True
    thread.join(timeout=5)
    os.environ["MOCK_BUG_MODE"] = "0"


@pytest.fixture
def isolated_env(tmp_path, monkeypatch, mock_server):
    """Fresh SQLite DB + output dirs + offline LLM for one test."""
    from backend.config import reset_settings_cache
    from backend.database.session import init_db, reset_engine

    db_path = (tmp_path / "testpilot_test.db").as_posix()
    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MOCK_API_BASE_URL", mock_server)
    monkeypatch.setenv("MOCK_BUG_MODE", "0")
    monkeypatch.setenv("EMBEDDING_API_KEY", "")
    monkeypatch.setenv("ADMIN_API_TOKEN", "test-admin-token")
    monkeypatch.setenv("ADMIN_TOKEN_FILE", str(tmp_path / "admin_token"))
    monkeypatch.setenv("SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    reset_settings_cache()
    reset_engine()
    init_db()
    from backend.config import get_settings

    settings = get_settings()
    yield settings
    reset_engine()
    reset_settings_cache()