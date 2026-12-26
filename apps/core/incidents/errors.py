"""Domain errors mapped to RFC 7807 `application/problem+json` HTTP responses."""

from typing import Any


class CareOpsDomainError(Exception):
    """Base error carrying RFC 7807 problem metadata."""

    status_code: int = 400
    error_type: str = "https://careops.local/errors/domain-error"
    title: str = "Domain Error"

    def __init__(self, detail: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra or {}


class ResourceNotFoundError(CareOpsDomainError):
    status_code = 404
    error_type = "https://careops.local/errors/not-found"
    title = "Resource Not Found"


class IllegalTransitionError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/illegal-transition"
    title = "Illegal Incident State Transition"


class OptimisticLockError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/version-conflict"
    title = "Optimistic Lock Conflict"


class DuplicateOpenIncidentError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/duplicate-open-incident"
    title = "Open Incident Already Exists"


class ApprovalError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/approval-error"
    title = "Approval Validation Failed"

    def __init__(
        self,
        detail: str,
        *,
        status_code: int = 409,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail, extra=extra)
        self.status_code = status_code


class InventoryInsufficientError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/inventory-insufficient"
    title = "Insufficient Spare Parts Inventory"


class RecoveryNotVerifiedError(CareOpsDomainError):
    status_code = 409
    error_type = "https://careops.local/errors/recovery-not-verified"
    title = "Recovery Verification Gate Blocked Closure"

