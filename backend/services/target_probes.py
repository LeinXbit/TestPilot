"""Low-level reachability probes for target inspection.

Split out from target CRUD/inspection orchestration; network primitives are
injected so callers/tests can control the exact httpx client and socket opener.
"""
from __future__ import annotations

import socket
from typing import Any, Callable
from urllib.parse import urlparse

from backend.config import Settings
from backend.security.network import NetworkPolicyError, inspect_url, parse_http_url


def check_reachability(
    base_url: str,
    timeout_s: float,
    settings: Settings,
    *,
    http_client_cls: Any,
    socket_create_connection: Callable[..., Any],
) -> tuple[bool, str]:
    try:
        inspect_url(base_url, allow_special=settings.target_allow_special_ips, label="base_url")
    except NetworkPolicyError as exc:
        return False, f"网络策略拒绝：{exc}"
    try:
        # Never follow redirects: an authorized target must not bounce probes elsewhere.
        with http_client_cls(timeout=timeout_s, follow_redirects=False) as client:
            response = client.get(base_url)
        if 300 <= response.status_code < 400:
            return True, f"HTTP {response.status_code}（重定向被安全策略阻止，未跟随）"
        return True, f"HTTP {response.status_code}（服务可访问）"
    except Exception as exc:  # noqa: BLE001
        try:
            parsed = parse_http_url(base_url)
            with socket_create_connection((parsed.host, parsed.port), timeout=min(timeout_s, 3.0)):
                return True, "TCP 端口可连接（HTTP 探测失败，可能仅允许特定路径）"
        except Exception:
            return False, f"无法连接：{type(exc).__name__}: {str(exc)[:160]}"


def redis_reachable(redis_url: str, *, socket_create_connection: Callable[..., Any]) -> tuple[bool, str]:
    try:
        parsed = urlparse(redis_url or "")
        with socket_create_connection((parsed.hostname or "127.0.0.1", int(parsed.port or 6379)), timeout=1.5) as sock:
            sock.sendall(b"*1\r\n$4\r\nPING\r\n")
            data = sock.recv(64)
            if b"PONG" in data:
                return True, "Redis PING 成功"
            return False, f"Redis 响应异常：{data[:40]!r}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Redis 不可达：{str(exc)[:120]}"


__all__ = ["check_reachability", "redis_reachable", "socket"]