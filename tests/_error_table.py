"""The test copy of the SB-6 errors table.

Source: SB-6 "Typed errors" (one class per code under
its status group) and the codes in ``api/src/error.rs`` (commit 305341c), read
20 Nov 2026, and the on-premise group B codes in `api/src/error.rs` (b9e1ec8),
read 2 Dec 2026. Rows are ``(status, code, group class name, code class name)``.
"""

from __future__ import annotations

ERROR_ROWS: list[tuple[int, str, str, str]] = [
    (400, "invalid_request", "BadRequestError", "InvalidRequestError"),
    (400, "unknown_model", "BadRequestError", "UnknownModelError"),
    (400, "invalid_text", "BadRequestError", "InvalidTextError"),
    (400, "unknown_category", "BadRequestError", "UnknownCategoryError"),
    (401, "unauthorized", "AuthenticationError", "UnauthorizedError"),
    (401, "key_expired", "AuthenticationError", "KeyExpiredError"),
    (402, "insufficient_credit", "InsufficientCreditError", "InsufficientCreditError"),
    (403, "forbidden", "PermissionDeniedError", "ForbiddenError"),
    (403, "not_admitted", "PermissionDeniedError", "NotAdmittedError"),
    (403, "account_blocked", "PermissionDeniedError", "AccountBlockedError"),
    (403, "account_not_active", "PermissionDeniedError", "AccountNotActiveError"),
    (403, "profile_required", "PermissionDeniedError", "ProfileRequiredError"),
    (403, "mfa_required", "PermissionDeniedError", "MfaRequiredError"),
    (
        403,
        "evaluation_cap_reached",
        "PermissionDeniedError",
        "EvaluationCapReachedError",
    ),
    (408, "request_timeout", "RequestTimeoutError", "RequestTimeoutError"),
    (409, "idempotency_key_reused", "ConflictError", "IdempotencyKeyReusedError"),
    (413, "text_too_long", "PayloadTooLargeError", "TextTooLongError"),
    (413, "request_too_large", "PayloadTooLargeError", "RequestTooLargeError"),
    (429, "rate_limited", "RateLimitedError", "RateLimitedError"),
    (429, "model_busy", "RateLimitedError", "ModelBusyError"),
    (503, "service_unavailable", "ServiceUnavailableError", "ServiceUnavailableError"),
    (503, "model_unavailable", "ServiceUnavailableError", "ModelUnavailableError"),
    (
        503,
        "access_check_unavailable",
        "ServiceUnavailableError",
        "AccessCheckUnavailableError",
    ),
    (503, "lease_expired", "ServiceUnavailableError", "LeaseExpiredError"),
    (503, "licence_stopped", "ServiceUnavailableError", "LicenceStoppedError"),
    (503, "capacity_reached", "ServiceUnavailableError", "CapacityReachedError"),
    (503, "runtime_refused", "ServiceUnavailableError", "RuntimeRefusedError"),
    (503, "agent_starting", "ServiceUnavailableError", "AgentStartingError"),
    (503, "build_not_allowed", "ServiceUnavailableError", "BuildNotAllowedError"),
    (503, "lease_invalid", "ServiceUnavailableError", "LeaseInvalidError"),
    (503, "package_invalid", "ServiceUnavailableError", "PackageInvalidError"),
]

ONPREM_CODES: frozenset[str] = frozenset(
    {
        "lease_expired",
        "licence_stopped",
        "capacity_reached",
        "runtime_refused",
        "agent_starting",
        "build_not_allowed",
        "lease_invalid",
        "package_invalid",
    }
)

GROUP_CODES: frozenset[str] = frozenset(
    {"insufficient_credit", "request_timeout", "rate_limited", "service_unavailable"}
)
