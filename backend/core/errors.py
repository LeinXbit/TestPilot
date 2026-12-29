"""Typed core errors with stable codes for MCP/REST adapters."""
from __future__ import annotations


class CoreError(Exception):
    code = "core_error"
    status_code = 400

    def __init__(self, message: str, *, code: str | None = None):
        if code:
            self.code = code
        super().__init__(message)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


class ProjectNotFound(CoreError):
    code = "project_not_found"
    status_code = 404


class InvalidOperation(CoreError):
    code = "invalid_operation"
    status_code = 409


class CoreValidationError(CoreError):
    code = "validation_error"
    status_code = 400


class ConfirmationRequired(CoreError):
    code = "confirmation_required"
    status_code = 400


class ApprovalRequired(CoreError):
    code = "approval_required"
    status_code = 409


class ApprovalConflict(CoreError):
    code = "approval_conflict"
    status_code = 409