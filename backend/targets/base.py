"""Target adapters: one contract per system under test (API catalogue, fixtures, discovery)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from backend.config import Settings


class FixturePreparationError(RuntimeError):
    pass


class TargetAdapter(ABC):
    key: str
    name: str
    description: str
    auth_scheme: str = "bearer"
    auth_header: str = "Authorization"
    auth_location: str = "header"
    auth_name: str = ""

    @property
    @abstractmethod
    def default_base_url(self) -> str: ...

    @abstractmethod
    def endpoints(self, settings: Settings) -> list[dict[str, Any]]: ...

    @abstractmethod
    def error_codes(self, settings: Settings) -> list[str]: ...

    @abstractmethod
    def placeholder_catalog(self, settings: Settings) -> list[dict[str, str]]: ...

    def allowed_placeholder_keys(self, settings: Settings) -> set[str]:
        return {item["placeholder"][2:-2] for item in self.placeholder_catalog(settings)}

    def placeholder_aliases(self, settings: Settings) -> dict[str, str]:
        """Short natural placeholders a small LLM may invent -> canonical placeholder keys."""
        return {}

    @abstractmethod
    def prepare_fixtures(self, base_url: str, settings: Settings) -> dict[str, str]: ...

    def discover(self, settings: Settings) -> dict[str, Any]:
        return {"supported": False, "summary": "static API catalogue"}

    def default_headers(self, settings: Settings) -> dict[str, str]:
        """Static headers merged into every executed request (target-level defaults)."""
        return {}

    def reset_before_case_url(self, settings: Settings) -> str | None:
        """Optional target reset endpoint called before each executed case for isolation."""
        return None

    def idempotency_header(self, settings: Settings) -> str | None:
        """Header name accepted by the target for idempotent retries, if supported."""
        return None

    def allows_request(self, method: str, path: str, settings: Settings) -> bool:
        """Hard execution-side safety check (e.g. read-only configured targets)."""
        return True

    def sample_requirement(self, settings: Settings) -> str:
        return ""

    def profile(self, settings: Settings) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "default_base_url": self.default_base_url,
            "auth_scheme": self.auth_scheme,
            "auth_header": self.auth_header,
            "auth_location": getattr(self, "auth_location", "header"),
            "auth_name": getattr(self, "auth_name", "") or self.auth_header,
            "endpoints": self.endpoints(settings),
            "error_codes": self.error_codes(settings),
            "fixtures": self.placeholder_catalog(settings),
            "sample_requirement": self.sample_requirement(settings),
            "discovery": self.discover(settings),
        }


_adapter_registry: dict[str, TargetAdapter] = {}


def register_adapter(adapter: TargetAdapter) -> None:
    _adapter_registry[adapter.key] = adapter


def get_adapter(key: str | None, settings: Settings | None = None) -> TargetAdapter:
    from backend.config import get_settings

    settings = settings or get_settings()
    if not key or key == "auto":
        return _adapter_registry["gin_vue_admin" if settings.gin_vue_admin_base_url else "mock_shop"]
    if key in _adapter_registry:
        return _adapter_registry[key]
    if key.startswith("tgt:"):
        from backend.services.targets import resolve_configured_adapter

        configured = resolve_configured_adapter(key, settings)
        if configured is not None:
            return configured
        raise ValueError(f"configured target not found: {key}")
    raise ValueError(f"unknown target adapter: {key}")


def list_adapters(settings: Settings | None = None) -> list[dict[str, Any]]:
    return [adapter.profile(settings) for adapter in _adapter_registry.values()]


# Register built-in adapters at import time.
from backend.targets.mock_shop import MockShopAdapter  # noqa: E402
from backend.targets.gin_vue_admin import GinVueAdminAdapter  # noqa: E402

register_adapter(MockShopAdapter())
register_adapter(GinVueAdminAdapter())