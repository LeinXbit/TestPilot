"""Feature flags for defects intentionally injected into the mock system under test."""
from __future__ import annotations

import os


def bug_mode() -> bool:
    """Read environment on every call so demos/tests can toggle without restarting."""
    return os.getenv("MOCK_BUG_MODE", "0").strip().lower() in {"1", "true", "yes", "on"}


# The two seeded defects (enabled only when bug_mode() is True):
# BUG-01: GET /api/orders/{id} skips ownership check -> another user's order is returned (should be 403)
# BUG-02: POST /api/orders/{id}/cancel allows cancelling a SHIPPED order (should be 409 ORDER_NOT_CANCELABLE)
BUG_01_BROKEN_OBJECT_AUTHZ = "BUG-01"
BUG_02_SHIPPED_ORDER_CANCELABLE = "BUG-02"