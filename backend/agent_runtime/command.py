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

Security boundary:
- Configuration is local-only (control plane requires admin auth).  External MCP
  callers cannot provide commands, paths or environment variables.
- The child process does NOT inherit the full server environment.  It only gets a
  small OS allowlist (PATH, HOME, TEMP, ...), explicit ``env_from`` names that
  are non-sensitive, and literal ``env`` values from the local profile.
- Output is byte-capped, timeouts terminate the whole process tree, and the task
  envelope lives in a private temporary directory cleaned up after each call.
"""
from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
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
from backend.config import PROJECT_ROOT, get_settings
from backend.security.redaction import is_sensitive_key

_SAFE_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "LOGNAME",
    "USER",
    "USERNAME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "NO_COLOR",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
)

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Dynamic-loader / interpreter startup hooks can inject code into the child process even
# when argv has no shell. They are never accepted from runtime profile environment config.
_FORBIDDEN_ENV_NAMES = {
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "LD_AUDIT",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH",
    "NODE_OPTIONS",
    "PYTHONSTARTUP",
    "PYTHONINSPECT",
    "PYTHONHOME",
    "BASH_ENV",
    "ENV",
}
_FORBIDDEN_ENV_PREFIXES = ("TESTPILOT_",)


def _split_csv(raw: str) -> list[str]:
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]


def _executable_stem(path: Path) -> str:
    name = path.name.lower()
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _allowed_executable_names(settings: Any) -> set[str]:
    names = {item.lower() for item in _split_csv(getattr(settings, "runtime_allowed_executables", ""))}
    if not names:
        # Even an empty override must not silently allow every binary.
        names = {"python", "python3", "node", "npx", "codex", "claude", "uv", "uvx"}
    return names


def _trusted_executable_dirs(settings: Any) -> list[Path]:
    dirs: list[Path] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry.strip():
            try:
                dirs.append(Path(entry.strip()).resolve())
            except OSError:
                continue
    for extra in (Path(sys.executable).resolve().parent, PROJECT_ROOT / ".venv" / "Scripts", PROJECT_ROOT / ".venv" / "bin"):
        dirs.append(extra.resolve())
    for entry in _split_csv(getattr(settings, "runtime_allowed_bin_dirs", "")):
        path = Path(entry)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        dirs.append(path.resolve())
    unique: list[Path] = []
    for item in dirs:
        if item not in unique:
            unique.append(item)
    return unique


def _resolve_runtime_executable(command0: str, settings: Any) -> Path:
    raw = str(command0 or "").strip()
    if not raw or "\x00" in raw:
        raise RuntimeConfigurationError("Runtime 可执行文件不能为空或包含非法字符")
    explicit = Path(raw).is_absolute() or os.sep in raw or (os.altsep and os.altsep in raw)
    if explicit:
        candidate = Path(raw)
        if not candidate.is_absolute():
            raise RuntimeConfigurationError("Runtime 可执行文件不允许使用相对路径（请使用 PATH 中的命令名或绝对路径）")
        resolved = candidate.resolve()
    else:
        if "/" in raw or "\\" in raw or raw in {".", ".."}:
            raise RuntimeConfigurationError("Runtime 可执行文件名不合法")
        found = shutil.which(raw)
        if not found:
            raise RuntimeConfigurationError(f"Runtime 可执行文件不在 PATH 中：{raw}")
        resolved = Path(found).resolve()
    if not resolved.is_file():
        raise RuntimeConfigurationError(f"Runtime 可执行文件不存在或不是普通文件：{raw}")
    stem = _executable_stem(resolved)
    allowed = _allowed_executable_names(settings)
    if stem not in allowed:
        raise RuntimeConfigurationError(
            f"Runtime 可执行文件 {resolved.name} 不在允许列表（RUNTIME_ALLOWED_EXECUTABLES）中"
        )
    trusted = _trusted_executable_dirs(settings)
    if resolved.parent not in trusted:
        raise RuntimeConfigurationError(
            f"Runtime 可执行文件目录不受信任：{resolved.parent}；请安装到 PATH/项目虚拟环境，"
            "或将其目录加入 RUNTIME_ALLOWED_BIN_DIRS"
        )
    return resolved


def _resolve_runtime_workdir(working_dir: str | None, settings: Any) -> Path | None:
    if not working_dir:
        return None
    raw = str(working_dir).strip()
    if "\x00" in raw:
        raise RuntimeConfigurationError("Runtime working_dir 包含非法字符")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    resolved = candidate.resolve(strict=False)
    roots = [PROJECT_ROOT.resolve()]
    for entry in _split_csv(getattr(settings, "runtime_allowed_work_dirs", "")):
        path = Path(entry).expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        roots.append(path.resolve())
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise RuntimeConfigurationError(
            f"Runtime working_dir 超出允许目录（默认仅项目根目录，可用 RUNTIME_ALLOWED_WORK_DIRS 扩展）：{working_dir}"
        )
    if not resolved.is_dir():
        raise RuntimeConfigurationError(f"Runtime working_dir 不存在或不是目录：{working_dir}")
    return resolved


def _validate_env_name(name: str, *, field: str) -> None:
    if not _ENV_NAME_RE.match(name):
        raise ValueError(f"{field} 环境变量名不合法：{name}")
    upper = name.upper()
    if upper in _FORBIDDEN_ENV_NAMES:
        raise ValueError(f"{field} 不允许设置危险/注入类环境变量：{name}")
    if upper.startswith(_FORBIDDEN_ENV_PREFIXES):
        raise ValueError(f"{field} 不允许占用平台保留变量：{name}")


def _validate_env_value(name: str, value: Any) -> str:
    text = str(value)
    if any(ch in text for ch in ("\x00", "\r", "\n")):
        raise ValueError(f"环境变量 {name} 的值不能包含 NUL 或换行控制字符")
    if len(text) > 8192:
        raise ValueError(f"环境变量 {name} 的值过长")
    return text


class CommandRuntimeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["command"] = "command"
    command: list[str] = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=180.0, ge=1.0, le=1800.0)
    env: dict[str, str] = Field(default_factory=dict)
    # Explicit non-sensitive parent environment variables to pass through.
    # Sensitive names are rejected on purpose; put their values in ``env`` (encrypted at rest).
    env_from: list[str] = Field(default_factory=list)
    max_output_bytes: int = Field(default=1_000_000, ge=4096, le=20_000_000)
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

    @field_validator("env")
    @classmethod
    def _env_names(cls, value: dict[str, str]) -> dict[str, str]:
        clean: dict[str, str] = {}
        for key, raw in (value or {}).items():
            name = str(key)
            _validate_env_name(name, field="env")
            clean[name] = _validate_env_value(name, raw)
        return clean

    @field_validator("env_from")
    @classmethod
    def _env_from_names(cls, value: list[str]) -> list[str]:
        clean: list[str] = []
        for raw in value or []:
            name = str(raw).strip()
            _validate_env_name(name, field="env_from")
            if is_sensitive_key(name):
                raise ValueError(
                    f"env_from 不允许继承敏感变量 {name}；如确需传递请使用 profile 的 env 字段（加密存储）"
                )
            if name not in clean:
                clean.append(name)
        return clean


def _isolated_environment(config: CommandRuntimeConfig) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    for name in config.env_from:
        value = os.environ.get(name)
        if value is not None:
            env[name] = value
    env.update({str(k): str(v) for k, v in config.env.items()})
    return env


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Best-effort kill of the child and any descendants."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.wait(timeout=3)
    except Exception:  # noqa: BLE001
        pass


def _posix_resource_limits(timeout_s: float):
    """Optional POSIX hard limits applied in the child (CPU + max file size)."""
    if os.name == "nt":
        return None
    try:
        import resource  # type: ignore
    except Exception:  # noqa: BLE001
        return None

    cpu_seconds = max(2, int(math.ceil(timeout_s)) + 2)

    def _apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        for limit_name, limit_value in (
            ("RLIMIT_FSIZE", 64 * 1024 * 1024),
            ("RLIMIT_AS", 1024 * 1024 * 1024),
            ("RLIMIT_NOFILE", 256),
        ):
            limit = getattr(resource, limit_name, None)
            if limit is None:
                continue
            try:
                resource.setrlimit(limit, (limit_value, limit_value))
            except (ValueError, OSError):
                pass

    return _apply


class CommandRuntime:
    kind = "command"

    def __init__(self, config: CommandRuntimeConfig | dict[str, Any]) -> None:
        try:
            self.config = config if isinstance(config, CommandRuntimeConfig) else CommandRuntimeConfig.model_validate(config)
        except ValidationError as exc:
            raise RuntimeConfigurationError(f"invalid command runtime config: {exc}") from exc
        settings = get_settings()
        self._resolved_executable = _resolve_runtime_executable(self.config.command[0], settings)
        self._resolved_cwd = _resolve_runtime_workdir(self.config.working_dir, settings)
        executable = Path(self.config.command[0]).name or self.config.command[0]
        self.name = f"command:{executable}"

    def describe(self) -> dict[str, Any]:
        return {
            "type": "command",
            "name": self.name,
            "executable": Path(self.config.command[0]).name or self.config.command[0],
            "executable_path": str(self._resolved_executable),
            "arg_count": len(self.config.command) - 1 + len(self.config.args),
            "timeout_s": self.config.timeout_s,
            "append_task_file": self.config.append_task_file,
            "working_dir_configured": bool(self.config.working_dir),
            "env_keys": sorted(self.config.env.keys()),
            "env_from": list(self.config.env_from),
            "max_output_bytes": self.config.max_output_bytes,
            "isolated_environment": True,
            "executable_policy": "allowlist",
            "os_sandbox": False,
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

    def _run_bounded(self, argv: list[str], cwd: str | None, env: dict[str, str]) -> tuple[int, bytes, bytes]:
        """Run without a shell, capping output bytes and terminating the process tree on timeout."""
        max_bytes = int(self.config.max_output_bytes)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": cwd,
            "env": env,
            "shell": False,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = creationflags
        else:
            popen_kwargs["start_new_session"] = True
            preexec = _posix_resource_limits(self.config.timeout_s)
            if preexec is not None:
                popen_kwargs["preexec_fn"] = preexec
        proc = subprocess.Popen(argv, **popen_kwargs)
        buffers: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
        totals: dict[str, int] = {"stdout": 0, "stderr": 0}
        exceeded = threading.Event()

        def reader(name: str, pipe: Any) -> None:
            try:
                while True:
                    chunk = pipe.read1(8192) if hasattr(pipe, "read1") else pipe.read(8192)
                    if not chunk:
                        break
                    totals[name] += len(chunk)
                    if totals[name] <= max_bytes:
                        buffers[name].extend(chunk)
                    else:
                        exceeded.set()
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    pipe.close()
                except Exception:  # noqa: BLE001
                    pass

        readers = [
            threading.Thread(target=reader, args=("stdout", proc.stdout), daemon=True),
            threading.Thread(target=reader, args=("stderr", proc.stderr), daemon=True),
        ]
        for thread in readers:
            thread.start()
        deadline = time.monotonic() + float(self.config.timeout_s)
        timed_out = False
        while proc.poll() is None:
            if exceeded.is_set():
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.05)
        if timed_out or exceeded.is_set():
            _terminate_process_tree(proc)
        else:
            try:
                proc.wait(timeout=max(1.0, float(self.config.timeout_s)))
            except subprocess.TimeoutExpired:
                timed_out = True
                _terminate_process_tree(proc)
        for thread in readers:
            thread.join(timeout=2.0)
        if timed_out:
            raise AgentRuntimeError(f"external agent '{self.name}' timed out after {self.config.timeout_s}s")
        if exceeded.is_set():
            raise AgentRuntimeError(
                f"external agent '{self.name}' output exceeded limit of {max_bytes} bytes"
            )
        return (
            int(proc.returncode if proc.returncode is not None else -1),
            bytes(buffers["stdout"]),
            bytes(buffers["stderr"]),
        )

    def execute(self, task: AgentTask, context: AgentContext) -> AgentResult:
        envelope = {
            "protocol": AGENT_TASK_PROTOCOL,
            "task": task.envelope(),
            "context": context.model_dump(mode="json"),
        }
        cwd: str | None = str(self._resolved_cwd) if self._resolved_cwd is not None else None
        with tempfile.TemporaryDirectory(prefix="testpilot-agent-") as tmp_dir:
            task_file = Path(tmp_dir) / "task.json"
            task_file.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
            argv = self._argv(task_file)
            argv[0] = str(self._resolved_executable)
            env = _isolated_environment(self.config)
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
            started = time.perf_counter()
            try:
                returncode, stdout_bytes, stderr_bytes = self._run_bounded(argv, cwd, env)
            except AgentRuntimeError:
                raise
            except OSError as exc:
                raise AgentRuntimeError(f"cannot start external agent '{self.name}': {exc}") from exc
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
            stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
            if returncode != 0:
                detail = (stderr or stdout)[-600:]
                raise AgentRuntimeError(
                    f"external agent '{self.name}' exited with code {returncode}: {detail}"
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
                metadata={"exit_code": 0, "stderr_chars": len(stderr), "isolated_environment": True},
            )