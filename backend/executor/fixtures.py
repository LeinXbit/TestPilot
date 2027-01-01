"""Test fixtures: placeholder catalogue, pre-login and placeholder resolution."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings, get_settings

PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z0-9_]+:[a-zA-Z0-9_]+)\}\}")
_DUPLICATE_AUTH_SCHEME_RE = re.compile(r"^(\s*)(bearer|basic)\s+\2\s+", re.IGNORECASE)
FIXTURES_PATH = Path(__file__).resolve().parents[2] / "mock_api" / "fixtures.json"


class FixtureError(RuntimeError):
    pass


def load_fixture_file() -> dict[str, Any]:
    return json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))


def placeholder_catalog() -> list[dict[str, str]]:
    """Human-readable catalogue (no secrets / runtime values) injected into the prompt."""
    data = load_fixture_file()
    items: list[dict[str, str]] = []
    for user_key, user in data["users"].items():
        items.append({"placeholder": "{{token:%s}}" % user_key, "meaning": f"{user_key} 登录后获得的令牌（执行器预登录）"})
        items.append({"placeholder": "{{username:%s}}" % user_key, "meaning": f"{user_key} 的用户名"})
        items.append({"placeholder": "{{password:%s}}" % user_key, "meaning": f"{user_key} 的正确密码"})
    items.append({"placeholder": "{{token:invalid}}", "meaning": "无效令牌"})
    items.append({"placeholder": "{{password:wrong}}", "meaning": "错误密码"})
    items.append({"placeholder": "{{username:notexist}}", "meaning": "不存在的用户名（用于不存在用户登录负例）"})
    meanings = {
        "alice_paid": "alice 名下状态 PAID 的订单（可取消）",
        "alice_shipped": "alice 名下状态 SHIPPED 的订单（不可取消）",
        "alice_cancelled": "alice 名下状态 CANCELLED 的订单（不可重复取消）",
        "bob_paid": "bob 名下状态 PAID 的订单（alice 访问应被拒绝）",
        "not_exist": "不存在的订单编号",
    }
    product_meanings = {
        "keyboard": "机械键盘商品（product_id）",
        "mouse": "无线鼠标商品（product_id）",
        "monitor": "27 英寸显示器商品（product_id）",
    }
    for product_key in data.get("products", {}):
        items.append({"placeholder": "{{product:%s}}" % product_key, "meaning": product_meanings.get(product_key, product_key)})
    for order_key in data["orders"]:
        items.append({"placeholder": "{{order:%s}}" % order_key, "meaning": meanings.get(order_key, order_key)})
    return items


def allowed_placeholder_keys() -> set[str]:
    return {item["placeholder"][2:-2] for item in placeholder_catalog()}


def reset_mock_state(settings: Settings, base_url: str | None = None) -> None:
    base = (base_url or settings.mock_api_base_url).rstrip("/")
    try:
        with httpx.Client(base_url=base, timeout=settings.request_timeout_s, follow_redirects=False) as client:
            response = client.post("/api/admin/reset")
            if response.status_code >= 400:
                raise FixtureError(f"mock reset failed: HTTP {response.status_code}")
    except FixtureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FixtureError(f"mock API unreachable at {settings.mock_api_base_url}: {exc}") from exc


def _login(settings: Settings, username: str, password: str, base_url: str | None = None) -> str:
    base = (base_url or settings.mock_api_base_url).rstrip("/")
    with httpx.Client(base_url=base, timeout=settings.request_timeout_s, follow_redirects=False) as client:
        response = client.post("/api/login", json={"username": username, "password": password})
        if response.status_code != 200:
            raise FixtureError(f"pre-login failed for {username}: HTTP {response.status_code} {response.text[:200]}")
        token = response.json().get("token")
        if not token:
            raise FixtureError(f"pre-login returned no token for {username}")
        return token


def build_placeholder_map(
    settings: Settings | None = None,
    reset_state: bool = True,
    base_url: str | None = None,
) -> dict[str, str]:
    settings = settings or get_settings()
    data = load_fixture_file()
    base = (base_url or settings.mock_api_base_url).rstrip("/")
    if reset_state:
        reset_mock_state(settings, base_url=base)

    mapping: dict[str, str] = {}
    for user_key, user in data["users"].items():
        mapping[f"username:{user_key}"] = user["username"]
        mapping[f"password:{user_key}"] = user["password"]
        mapping[f"token:{user_key}"] = _login(settings, user["username"], user["password"], base_url=base)
    mapping["password:wrong"] = data["wrong_password"]
    mapping["username:notexist"] = "nonexistent_user"
    mapping["token:invalid"] = data["invalid_token"]
    for product_key, product_id in (data.get("products") or {}).items():
        mapping[f"product:{product_key}"] = str(product_id)
    for order_key, order_id in data["orders"].items():
        mapping[f"order:{order_key}"] = str(order_id)
    return mapping


def resolve_placeholders(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, str):
        def _replace(match: re.Match) -> str:
            key = match.group(1)
            if key not in mapping:
                raise FixtureError(f"unknown or unavailable placeholder: {{{{{key}}}}}")
            return mapping[key]

        resolved = PLACEHOLDER_RE.sub(_replace, value)
        if "{{" in value:
            # Some targets expose token fixtures already prefixed with ``Bearer ``
            # while generated cases commonly write ``Authorization: Bearer {{token:valid}}``.
            # Collapse the resulting duplicate auth scheme instead of sending
            # ``Bearer Bearer <token>`` to the target.
            resolved = _DUPLICATE_AUTH_SCHEME_RE.sub(
                lambda match: f"{match.group(1)}{match.group(2)} ",
                resolved,
            )
        return resolved
    if isinstance(value, dict):
        return {k: resolve_placeholders(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_placeholders(item, mapping) for item in value]
    return value