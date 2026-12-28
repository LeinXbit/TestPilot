from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.config import Settings
from backend.executor.api_catalog import API_OPERATIONS, ERROR_CODES
from backend.executor.fixtures import (
    allowed_placeholder_keys,
    build_placeholder_map,
    placeholder_catalog,
)
from backend.targets.base import TargetAdapter

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class MockShopAdapter(TargetAdapter):
    key = "mock_shop"
    name = "Mock Shop API"
    description = "内置电商验收夹具（商品 / 购物车 / 下单 / 查单 / 取消 / 管理员），支持 Bug 模式用于缺陷归因回归。"
    auth_scheme = "bearer"
    auth_header = "Authorization"

    @property
    def default_base_url(self) -> str:
        from backend.config import get_settings

        return get_settings().mock_api_base_url

    def endpoints(self, settings: Settings) -> list[dict[str, Any]]:
        return API_OPERATIONS

    def error_codes(self, settings: Settings) -> list[str]:
        return ERROR_CODES

    def placeholder_catalog(self, settings: Settings) -> list[dict[str, str]]:
        return placeholder_catalog()

    def allowed_placeholder_keys(self, settings: Settings) -> set[str]:
        return allowed_placeholder_keys()

    def prepare_fixtures(self, base_url: str, settings: Settings) -> dict[str, str]:
        return build_placeholder_map(settings, reset_state=True, base_url=base_url)

    def reset_before_case_url(self, settings: Settings) -> str | None:
        # Every Mock Shop case is independent: reset seeded orders/tokens before each request
        # so one case cancelling an order cannot pollute the next case.
        return "/api/admin/reset"

    def idempotency_header(self, settings: Settings) -> str | None:
        return "Idempotency-Key"

    def discover(self, settings: Settings) -> dict[str, Any]:
        return {
            "supported": False,
            "mode": "static_catalog",
            "operations": len(API_OPERATIONS),
            "selected": [f"{item['method']} {item['path']}" for item in API_OPERATIONS],
        }

    def sample_requirement(self, settings: Settings) -> str:
        path = PROJECT_ROOT / "sample_docs" / "order_requirement.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""