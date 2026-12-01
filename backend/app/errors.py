from __future__ import annotations


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"


class InvalidTransition(Conflict):
    code = "invalid_state_transition"


class ApprovalGateError(AppError):
    """Raised whenever an action would publish/upload without a valid, exact-version approval."""
    status_code = 403
    code = "approval_required"


class DestinationMismatch(AppError):
    status_code = 409
    code = "destination_channel_mismatch"


class SystemPaused(AppError):
    status_code = 423
    code = "system_paused"


class IntegrationNotConfigured(AppError):
    status_code = 503
    code = "integration_not_configured"


class ValidationFailed(AppError):
    status_code = 422
    code = "validation_error"
