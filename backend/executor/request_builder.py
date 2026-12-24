"""Deterministic HTTP request construction helpers.

LLM agents only design cases; all URL/header/body assembly happens here with
plain Python so path parameters, query encoding and auth headers are never left
to model guesswork.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

_PATH_PARAM_RE = None  # set lazily below to keep imports tiny


class RequestBuildError(ValueError):
    """Raised when a stored test case cannot be deterministically converted to a request."""

    def __init__(self, message: str, case_key: str = "") -> None:
        super().__init__(message)
        self.case_key = case_key


def path_param_names(path: str) -> list[str]:
    import re

    return re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", path or "")


def render_path(path: str, path_params: dict[str, Any] | None = None, *, case_key: str = "") -> str:
    """Replace ``{name}`` segments using explicit path params and fail on leftovers.

    Inline ``{{fixture:key}}`` placeholders must already have been normalized to
    ``path_params`` (or resolved) before calling this function.
    """
    params = {str(k): v for k, v in (path_params or {}).items() if v is not None and str(v) != ""}
    template = str(path or "")
    if not template.startswith("/"):
        template = "/" + template
    if "{{" in template:
        raise RequestBuildError(f"unresolved fixture placeholder in path: {template}", case_key=case_key)
    missing = [name for name in path_param_names(template) if name not in params]
    if missing:
        raise RequestBuildError(f"unresolved path parameter(s): {', '.join(missing)} in {template}", case_key=case_key)
    rendered = template
    for name in path_param_names(template):
        rendered = rendered.replace("{" + name + "}", quote(str(params[name]), safe=""))
    if "{" in rendered or "}" in rendered:
        raise RequestBuildError(f"unresolved path parameter braces remain in {rendered}", case_key=case_key)
    return rendered