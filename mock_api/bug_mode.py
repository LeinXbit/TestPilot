"""Feature flags for defects intentionally injected into the mock system under test."""
from __future__ import annotations

import os


def bug_mode() -> bool:
    """Read environment on every call so demos/tests can toggle without restarting."""
    return os.getenv("MOCK_BUG_MODE", "0").strip().lower() in {"1", "true", "yes", "on"}


# The five seeded defects (enabled only when bug_mode() is True):
# BUG-01: GET /api/orders/{id} skips ownership check -> another user's order is returned (should be 403)
# BUG-02: POST /api/orders/{id}/cancel allows cancelling a SHIPPED order (should be 409 ORDER_NOT_CANCELABLE)
# BUG-03: GET /api/orders/{id} accepts missing/invalid token as alice (should be 401 UNAUTHORIZED)
# BUG-04: POST /api/orders accepts negative quantity (should be 400 INVALID_QUANTITY)
# BUG-05: GET /api/admin/users allows regular users (should be 403 FORBIDDEN)
BUG_01_BROKEN_OBJECT_AUTHZ = "BUG-01"
BUG_02_SHIPPED_ORDER_CANCELABLE = "BUG-02"
BUG_03_UNAUTHENTICATED_ORDER_READ = "BUG-03"
BUG_04_NEGATIVE_ORDER_QUANTITY = "BUG-04"
BUG_05_USER_ADMIN_ACCESS = "BUG-05"