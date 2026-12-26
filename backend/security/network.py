"""Network destination validation shared by target access and document import.

The platform explicitly supports testing localhost, Docker networks and private
test servers.  Safety therefore comes from *explicit scope* (scheme, host, port
and resolved IP addresses) plus a strict no-redirect policy, not from blindly
blocking private networks.  Special-use addresses that are never legitimate
API targets (unspecified, multicast, link-local metadata, reserved) are denied.

Note: this module validates destinations in-process.  It narrows SSRF exposure
(for example DNS rebinding to an address outside the pinned scope is rejected)
but is not an OS-level network sandbox; a full sandbox remains an operational
responsibility.
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlsplit


class NetworkPolicyError(ValueError):
    """Raised when a destination violates the outbound network policy."""


@dataclass(frozen=True)
class ParsedHttpUrl:
    scheme: str
    host: str
    port: int
    path: str
    normalized: str

    @property
    def origin(self) -> tuple[str, str, int]:
        return (self.scheme, self.host, self.port)

    @property
    def origin_text(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default = (self.scheme == "http" and self.port == 80) or (self.scheme == "https" and self.port == 443)
        suffix = "" if default else f":{self.port}"
        return f"{self.scheme}://{host}{suffix}"


def parse_http_url(value: str | None, *, label: str = "URL") -> ParsedHttpUrl:
    raw = str(value or "").strip()
    if not raw:
        raise NetworkPolicyError(f"{label} 不能为空")
    if len(raw) > 2000:
        raise NetworkPolicyError(f"{label} 过长")
    if any(ord(ch) < 32 or ch.isspace() for ch in raw):
        raise NetworkPolicyError(f"{label} 不能包含空白或控制字符")
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise NetworkPolicyError(f"{label} 无法解析：{exc}") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise NetworkPolicyError(f"{label} 必须使用 http 或 https")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise NetworkPolicyError(f"{label} 不允许包含用户信息（user:pass@host）")
    if parsed.fragment:
        raise NetworkPolicyError(f"{label} 不允许包含片段（#fragment）")
    host = parsed.hostname
    if not host:
        raise NetworkPolicyError(f"{label} 缺少主机名")
    host = host.strip().rstrip(".").lower()
    if "%" in host:
        raise NetworkPolicyError(f"{label} 不允许 IPv6 zone id")
    try:
        port = parsed.port
    except ValueError as exc:
        raise NetworkPolicyError(f"{label} 端口不合法") from exc
    port = int(port if port is not None else (443 if scheme == "https" else 80))
    if not (1 <= port <= 65535):
        raise NetworkPolicyError(f"{label} 端口必须在 1-65535 之间")
    # Reject backslashes in authority/path tricks early (urlsplit treats them as path).
    if "\\" in parsed.netloc:
        raise NetworkPolicyError(f"{label} 主机部分包含非法字符")
    path = parsed.path or ""
    normalized = _origin_text(scheme, host, port) + path
    if parsed.query:
        normalized += f"?{parsed.query}"
    return ParsedHttpUrl(scheme=scheme, host=host, port=port, path=path, normalized=normalized.rstrip("/"))


def _ip_category(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    if ip.is_unspecified:
        return "unspecified"
    if ip.is_multicast:
        return "multicast"
    if ip.is_link_local:
        return "link_local"
    if ip.is_loopback:
        return "loopback"
    if ip.is_reserved:
        return "reserved"
    if ip.is_private:
        return "private"
    return "global"


def classify_ip(value: str) -> tuple[str, str]:
    """Return (canonical IP, category)."""
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        mapped = ip.ipv4_mapped
        return str(mapped), _ip_category(mapped)
    return str(ip), _ip_category(ip)


def resolve_host_ips(host: str, port: int) -> list[str]:
    """Resolve a host/port to canonical unique IP strings (IPv4 + IPv6)."""
    candidate = host.strip().strip("[]")
    try:
        return [classify_ip(candidate)[0]]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(candidate, int(port), type=socket.SOCK_STREAM)
    except (socket.gaierror, OSError) as exc:
        raise NetworkPolicyError(f"无法解析目标主机 {candidate}：{exc}") from exc
    ips: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            canonical, _ = classify_ip(str(sockaddr[0]))
        except ValueError:
            continue
        ips.add(canonical)
    if not ips:
        raise NetworkPolicyError(f"目标主机 {candidate} 未解析到任何 IP 地址")
    return sorted(ips)


def validate_resolved_ips(ips: Iterable[str], *, allow_special: bool = False, label: str = "目标") -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for raw in ips:
        canonical, category = classify_ip(str(raw))
        if category in {"unspecified", "multicast", "link_local", "reserved"} and not allow_special:
            raise NetworkPolicyError(f"{label} 解析到受限地址 {canonical}（{category}），已拒绝访问")
        rows.append({"ip": canonical, "category": category})
    if not rows:
        raise NetworkPolicyError(f"{label} 未解析到可用地址")
    return rows


def inspect_url(url: str, *, allow_special: bool = False, label: str = "URL") -> tuple[ParsedHttpUrl, list[dict[str, str]]]:
    parsed = parse_http_url(url, label=label)
    ips = resolve_host_ips(parsed.host, parsed.port)
    rows = validate_resolved_ips(ips, allow_special=allow_special, label=label)
    return parsed, rows


def build_scope(url: str, *, allow_special: bool = False) -> dict[str, Any]:
    """Pin scheme, host, port and currently resolved IPs for an authorized target."""
    parsed, rows = inspect_url(url, allow_special=allow_special, label="base_url")
    return {
        "scheme": parsed.scheme,
        "host": parsed.host,
        "port": parsed.port,
        "resolved_ips": sorted({row["ip"] for row in rows}),
        "resolved": rows,
        "redirect_policy": "deny",
    }


def scope_matches_url(scope: dict[str, Any] | None, url: str, *, allow_special: bool = False) -> tuple[bool, str]:
    """Re-validate URL origin and DNS resolution against a pinned authorization scope."""
    if not isinstance(scope, dict) or not scope.get("resolved_ips"):
        return False, "目标缺少授权范围（Resolved IP），请重新确认授权"
    try:
        parsed, rows = inspect_url(url, allow_special=allow_special, label="base_url")
    except NetworkPolicyError as exc:
        return False, str(exc)
    expected_origin = (str(scope.get("scheme") or ""), str(scope.get("host") or ""), int(scope.get("port") or 0))
    if parsed.origin != expected_origin:
        return False, "目标地址与授权范围（Scheme/Host/Port）不一致，请重新确认授权"
    pinned = {str(ip) for ip in (scope.get("resolved_ips") or [])}
    current = {row["ip"] for row in rows}
    unexpected = sorted(current - pinned)
    if unexpected:
        return False, f"目标 DNS 解析结果超出授权范围：{', '.join(unexpected)}；请重新确认授权"
    return True, "目标地址在授权范围内"


def _origin_text(scheme: str, host: str, port: int) -> str:
    host_text = f"[{host}]" if ":" in host else host
    default = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    return f"{scheme}://{host_text}{'' if default else ':' + str(port)}"


def host_entry_matches(entry: str, url: ParsedHttpUrl) -> bool:
    """Match a configured allowlist entry against a parsed URL.

    Supported forms:
    - ``127.0.0.1`` / ``localhost``: exact host, any port (legacy behaviour)
    - ``host:port``: exact host + port
    - ``scheme://host[:port]``: exact scheme + host + port
    Wildcards and CIDR ranges are intentionally not supported.
    """
    raw = str(entry or "").strip().lower().rstrip("/")
    if not raw:
        return False
    if "://" in raw:
        try:
            p = urlsplit(raw)
        except ValueError:
            return False
        if (p.scheme or "").lower() != url.scheme:
            return False
        host = (p.hostname or "").strip("[]").rstrip(".").lower()
        if host != url.host:
            return False
        try:
            port = p.port
        except ValueError:
            return False
        expected_port = int(port if port is not None else (443 if p.scheme == "https" else 80))
        return expected_port == url.port
    if ":" in raw and raw.count(":") == 1:
        host_part, port_part = raw.rsplit(":", 1)
        if host_part and port_part.isdigit():
            return host_part.strip("[]").rstrip(".").lower() == url.host and int(port_part) == url.port
    return raw.strip("[]").rstrip(".").lower() == url.host


def host_in_allowlist(parsed: ParsedHttpUrl, allowed_hosts: Iterable[str]) -> bool:
    return any(host_entry_matches(entry, parsed) for entry in allowed_hosts)