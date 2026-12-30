"""Local-admin authentication for the TestPilot HTTP API.

Design:
- Every ``/api/*`` endpoint except session bootstrap and login requires a bearer token.
- The token comes from ``ADMIN_API_TOKEN`` when configured; otherwise it is generated once
  and stored in a private token file (default ``data/admin_token``).
- A browser on the same machine (loopback client + loopback Host) may fetch the local
  bootstrap token from ``GET /api/auth/session``. Remote callers must present the token
  explicitly, e.g. ``Authorization: Bearer <token>``.
- MCP stdio has no HTTP surface; external MCP callers cannot reach control-plane endpoints
  except through this authenticated API.
"""
from __future__ import annotations

import hmac
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from backend.config import Settings, get_settings

PUBLIC_API_PATHS = {"/api/auth/session", "/api/auth/login"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_TOKEN_LOCK = threading.RLock()
_LOGIN_FAILURES: dict[str, tuple[int, float]] = {}
_MAX_LOGIN_FAILURES = 5
_LOGIN_LOCK_SECONDS = 30.0
COOKIE_NAME = "testpilot_admin"


def _write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    finally:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)


def resolve_admin_token(settings: Settings | None = None) -> tuple[str, str]:
    """Return ``(token, source)`` where source is ``env`` or ``file``."""
    settings = settings or get_settings()
    explicit = settings.admin_api_token.strip()
    if explicit:
        return explicit, "env"
    path = settings.admin_token_file
    with _TOKEN_LOCK:
        try:
            if path.exists():
                token = path.read_text(encoding="utf-8").strip()
                if token:
                    return token, "file"
        except OSError:
            pass
        token = secrets.token_urlsafe(32)
        _write_private_file(path, token + "\n")
        return token, "file"


def _extract_token(request: Request) -> str:
    header = request.headers.get("authorization", "").strip()
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    alt = request.headers.get("x-testpilot-token", "").strip()
    return alt


def _cookie_token(request: Request) -> str:
    return (request.cookies.get(COOKIE_NAME) or "").strip()


def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=8 * 3600,
        httponly=True,
        samesite="strict",
        secure=False,
        path="/api",
    )


def _host_name(host_header: str) -> str:
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    return host.split(":", 1)[0]


def is_loopback_request(request: Request) -> bool:
    client_host = (request.client.host if request.client else "").strip().lower()
    host = _host_name(request.headers.get("host", ""))
    forwarded = [name for name in ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded") if request.headers.get(name)]
    if forwarded:
        return False
    return client_host in LOOPBACK_HOSTS and host in LOOPBACK_HOSTS


def token_matches(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class AdminAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api") or path in PUBLIC_API_PATHS or request.method == "OPTIONS":
            return await call_next(request)
        settings = get_settings()
        try:
            expected, _source = resolve_admin_token(settings)
        except OSError:
            return JSONResponse(
                status_code=503,
                content={"detail": "管理员凭据不可用，请检查数据目录权限或配置 ADMIN_API_TOKEN"},
            )
        provided = _extract_token(request)
        if not provided and request.method in {"GET", "HEAD"}:
            # HttpOnly cookie is only accepted for read/download requests (PDF/HTML reports in iframes);
            # all mutating requests must carry an explicit bearer token.
            provided = _cookie_token(request)
        if not token_matches(provided, expected):
            return JSONResponse(
                status_code=401,
                content={"detail": "需要管理员认证：请在请求头提供 Authorization: Bearer <token>"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.admin_authenticated = True
        return await call_next(request)


class LoginInput(BaseModel):
    token: str = Field(min_length=1, max_length=500)


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/session")
def auth_session(request: Request, response: Response) -> dict[str, Any]:
    settings = get_settings()
    token, source = resolve_admin_token(settings)
    provided = _extract_token(request)
    # Cookie auth is only a supplement for read/download requests; an authenticated browser
    # session still needs the bearer token in JS memory for control-plane writes.
    authenticated = token_matches(provided, token)
    body: dict[str, Any] = {
        "auth_required": True,
        "authenticated": authenticated,
        "mode": "environment-token" if source == "env" else "local-token-file",
        "bootstrap": False,
    }
    if (
        not authenticated
        and source == "file"
        and settings.admin_allow_local_bootstrap
        and is_loopback_request(request)
    ):
        # Loopback browser convenience: the token never leaves this machine's HTTP response.
        body["bootstrap"] = True
        body["token"] = token
        _set_auth_cookie(response, token)
    elif authenticated:
        _set_auth_cookie(response, token)
    return body


@router.post("/login")
def auth_login(payload: LoginInput, request: Request) -> JSONResponse:
    settings = get_settings()
    client_key = (request.client.host if request.client else "unknown")
    now = time.monotonic()
    fails, locked_until = _LOGIN_FAILURES.get(client_key, (0, 0.0))
    if locked_until > now:
        return JSONResponse(
            status_code=429,
            content={"detail": f"尝试次数过多，请 {int(locked_until - now) + 1} 秒后重试"},
            headers={"Retry-After": str(int(locked_until - now) + 1)},
        )
    token, _source = resolve_admin_token(settings)
    if not token_matches(payload.token.strip(), token):
        fails += 1
        locked = now + _LOGIN_LOCK_SECONDS if fails >= _MAX_LOGIN_FAILURES else 0.0
        _LOGIN_FAILURES[client_key] = (fails, locked)
        return JSONResponse(status_code=401, content={"detail": "管理员令牌无效"})
    _LOGIN_FAILURES.pop(client_key, None)
    response = JSONResponse(status_code=200, content={"ok": True})
    _set_auth_cookie(response, token)
    return response