"""Exceptions raised by the Opami Protect client."""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

if TYPE_CHECKING:
    import httpx


MAY_HAVE_RUN_NOTE: Final = "The call may have run."


class OpamiProtectError(Exception):
    """Base class for every error raised by this package."""


def _rebuild_error(
    cls: type[APIError],
    message: str,
    status: int | None,
    code: str | None,
    request_id: str | None,
    retry_after: int | None,
    may_have_run: bool = False,
) -> APIError:
    """Rebuild a pickled API error through its ``__init__``."""
    return cls(
        message,
        status=status,
        code=code,
        request_id=request_id,
        retry_after=retry_after,
        may_have_run=may_have_run,
    )


class APIError(OpamiProtectError):
    """An error reported by, or on the way to, the Opami Protect API.

    Only the five parsed fields are kept: never the request text, the request
    body, the API key or the raw response body.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        request_id: str | None = None,
        retry_after: int | None = None,
        may_have_run: bool = False,
    ) -> None:
        self._message = message
        self._status = status
        self._code = code
        self._request_id = request_id
        self._retry_after = retry_after
        self._may_have_run = may_have_run
        super().__init__(str(self))

    @property
    def status(self) -> int | None:
        """The HTTP status, or None when the API gave no answer."""
        return self._status

    @property
    def code(self) -> str | None:
        """The API error code, such as ``"key_expired"``, or None."""
        return self._code

    @property
    def message(self) -> str:
        """The API's message, unchanged."""
        return self._message

    @property
    def request_id(self) -> str | None:
        """The API's request id, to quote to support."""
        return self._request_id

    @property
    def retry_after(self) -> int | None:
        """The ``Retry-After`` header in whole seconds, as sent (not capped)."""
        return self._retry_after

    @property
    def may_have_run(self) -> bool:
        """True when the SDK knows the call may have run on the API.

        That is a 503 `model_unavailable`, a dropped connection or a timeout after the request
        was sent, or a retry answered 409 `idempotency_key_reused`. False means the SDK saw no
        sign of it. A 408 or 503 `service_unavailable` raised after the last retry can still come
        from a call the API had admitted (SB-7).
        """
        return self._may_have_run

    def __str__(self) -> str:
        if self._status is None:
            text = self._message
        elif self._code is None:
            text = f"{self._status}: {self._message}"
        else:
            text = f"{self._status} {self._code}: {self._message}"
        if self._request_id is not None:
            text += f" (request_id {self._request_id})"
        if self._may_have_run:
            text += " " + MAY_HAVE_RUN_NOTE
        return text

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(status={self._status!r}, code={self._code!r}, "
            f"message={self._message!r}, request_id={self._request_id!r}, "
            f"retry_after={self._retry_after!r}, may_have_run={self._may_have_run!r})"
        )

    def __reduce__(self) -> tuple[Any, ...]:
        return (
            _rebuild_error,
            (
                type(self),
                self._message,
                self._status,
                self._code,
                self._request_id,
                self._retry_after,
                self._may_have_run,
            ),
        )


class APIStatusError(APIError):
    """The API answered with a non-2xx HTTP status."""

    _status: int

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: str | None = None,
        request_id: str | None = None,
        retry_after: int | None = None,
        may_have_run: bool = False,
    ) -> None:
        super().__init__(
            message,
            status=status,
            code=code,
            request_id=request_id,
            retry_after=retry_after,
            may_have_run=may_have_run,
        )

    @property
    def status(self) -> int:
        """The HTTP status of the answer."""
        return self._status


class APIConnectionError(APIError):
    """The request failed before the API gave an answer (no HTTP status)."""


class APITimeoutError(APIConnectionError):
    """The request timed out before the API gave an answer."""


_E = TypeVar("_E", bound=APIError)


def with_may_have_run(err: _E) -> _E:
    """Return a copy of ``err`` with ``may_have_run`` set; ``err`` is unchanged."""
    return cast(
        "_E",
        _rebuild_error(
            type(err),
            err.message,
            err.status,
            err.code,
            err.request_id,
            err.retry_after,
            True,
        ),
    )


# Status-group classes (SB-6).


class BadRequestError(APIStatusError):
    """HTTP 400."""


class AuthenticationError(APIStatusError):
    """HTTP 401."""


class InsufficientCreditError(APIStatusError):
    """HTTP 402, code ``insufficient_credit``."""


class PermissionDeniedError(APIStatusError):
    """HTTP 403."""


class RequestTimeoutError(APIStatusError):
    """HTTP 408, code ``request_timeout``."""


class ConflictError(APIStatusError):
    """HTTP 409."""


class PayloadTooLargeError(APIStatusError):
    """HTTP 413."""


class RateLimitedError(APIStatusError):
    """HTTP 429; also the class for code ``rate_limited``."""


class ServiceUnavailableError(APIStatusError):
    """HTTP 503; also the class for code ``service_unavailable``."""


# One class per API code, under its status group (TS-18).


class InvalidRequestError(BadRequestError):
    """HTTP 400, code ``invalid_request``."""


class UnknownModelError(BadRequestError):
    """HTTP 400, code ``unknown_model``."""


class InvalidTextError(BadRequestError):
    """HTTP 400, code ``invalid_text``."""


class UnknownCategoryError(BadRequestError):
    """HTTP 400, code ``unknown_category``."""


class UnauthorizedError(AuthenticationError):
    """HTTP 401, code ``unauthorized``."""


class KeyExpiredError(AuthenticationError):
    """HTTP 401, code ``key_expired``."""


class ForbiddenError(PermissionDeniedError):
    """HTTP 403, code ``forbidden``."""


class NotAdmittedError(PermissionDeniedError):
    """HTTP 403, code ``not_admitted``."""


class AccountBlockedError(PermissionDeniedError):
    """HTTP 403, code ``account_blocked``."""


class AccountNotActiveError(PermissionDeniedError):
    """HTTP 403, code ``account_not_active``."""


class ProfileRequiredError(PermissionDeniedError):
    """HTTP 403, code ``profile_required``."""


class MfaRequiredError(PermissionDeniedError):
    """HTTP 403, code ``mfa_required``."""


class EvaluationCapReachedError(PermissionDeniedError):
    """HTTP 403, code ``evaluation_cap_reached``."""


class IdempotencyKeyReusedError(ConflictError):
    """A call that charged, or is still running, used this Idempotency-Key in the
    last 24 hours, so the API did not run the call again. (A key from a call that
    ended with nothing charged is freed and does not raise this.) Raised after one request and never retried. Use
    a new key for each new request. The SDK raises this only when the first
    attempt of a call gets this answer. When a retry gets it, an earlier attempt
    of the same call was admitted, so the SDK raises that attempt's error
    instead, with `may_have_run` set to True.
    """


class TextTooLongError(PayloadTooLargeError):
    """HTTP 413, code ``text_too_long``."""


class RequestTooLargeError(PayloadTooLargeError):
    """HTTP 413, code ``request_too_large``."""


class ModelBusyError(RateLimitedError):
    """HTTP 429, code ``model_busy``."""


class ModelUnavailableError(ServiceUnavailableError):
    """HTTP 503, code ``model_unavailable``."""


class AccessCheckUnavailableError(ServiceUnavailableError):
    """HTTP 503, code ``access_check_unavailable``."""


class LeaseExpiredError(ServiceUnavailableError):
    """HTTP 503, code ``lease_expired`` (on-premise runtime)."""


class LicenceStoppedError(ServiceUnavailableError):
    """HTTP 503, code ``licence_stopped`` (on-premise runtime)."""


class CapacityReachedError(ServiceUnavailableError):
    """HTTP 503, code ``capacity_reached`` (on-premise runtime)."""


class RuntimeRefusedError(ServiceUnavailableError):
    """HTTP 503, code ``runtime_refused`` (on-premise runtime)."""


class AgentStartingError(ServiceUnavailableError):
    """HTTP 503, code ``agent_starting`` (on-premise runtime)."""


class BuildNotAllowedError(ServiceUnavailableError):
    """HTTP 503, code ``build_not_allowed`` (on-premise runtime)."""


class LeaseInvalidError(ServiceUnavailableError):
    """HTTP 503, code ``lease_invalid`` (on-premise runtime)."""


class PackageInvalidError(ServiceUnavailableError):
    """HTTP 503, code ``package_invalid`` (on-premise runtime)."""


_STATUS_CLASSES: Final[Mapping[int, type[APIStatusError]]] = MappingProxyType(
    {
        400: BadRequestError,
        401: AuthenticationError,
        402: InsufficientCreditError,
        403: PermissionDeniedError,
        408: RequestTimeoutError,
        409: ConflictError,
        413: PayloadTooLargeError,
        429: RateLimitedError,
        503: ServiceUnavailableError,
    }
)

_CODE_CLASSES: Final[Mapping[tuple[int, str], type[APIStatusError]]] = MappingProxyType(
    {
        (400, "invalid_request"): InvalidRequestError,
        (400, "unknown_model"): UnknownModelError,
        (400, "invalid_text"): InvalidTextError,
        (400, "unknown_category"): UnknownCategoryError,
        (401, "unauthorized"): UnauthorizedError,
        (401, "key_expired"): KeyExpiredError,
        (402, "insufficient_credit"): InsufficientCreditError,
        (403, "forbidden"): ForbiddenError,
        (403, "not_admitted"): NotAdmittedError,
        (403, "account_blocked"): AccountBlockedError,
        (403, "account_not_active"): AccountNotActiveError,
        (403, "profile_required"): ProfileRequiredError,
        (403, "mfa_required"): MfaRequiredError,
        (403, "evaluation_cap_reached"): EvaluationCapReachedError,
        (408, "request_timeout"): RequestTimeoutError,
        (409, "idempotency_key_reused"): IdempotencyKeyReusedError,
        (413, "text_too_long"): TextTooLongError,
        (413, "request_too_large"): RequestTooLargeError,
        (429, "rate_limited"): RateLimitedError,
        (429, "model_busy"): ModelBusyError,
        (503, "service_unavailable"): ServiceUnavailableError,
        (503, "model_unavailable"): ModelUnavailableError,
        (503, "access_check_unavailable"): AccessCheckUnavailableError,
        (503, "lease_expired"): LeaseExpiredError,
        (503, "licence_stopped"): LicenceStoppedError,
        (503, "capacity_reached"): CapacityReachedError,
        (503, "runtime_refused"): RuntimeRefusedError,
        (503, "agent_starting"): AgentStartingError,
        (503, "build_not_allowed"): BuildNotAllowedError,
        (503, "lease_invalid"): LeaseInvalidError,
        (503, "package_invalid"): PackageInvalidError,
    }
)


def _parse_retry_after(value: str | None) -> int | None:
    """Whole seconds from 1 to 10 ASCII digits; anything else is None."""
    if value is None:
        return None
    value = value.strip()
    if 1 <= len(value) <= 10 and value.isascii() and value.isdigit():
        return int(value)
    return None


def error_from_response(response: httpx.Response) -> APIStatusError:
    """Build the error for a non-2xx answer. Returns it and never raises.

    Only the parsed fields are used; the raw body is never put in the error.
    """
    status = response.status_code
    body: object
    try:
        body = json.loads(response.content)
    except (ValueError, RecursionError):
        body = None

    code: str | None = None
    message: str | None = None
    request_id: str | None = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            raw_code = error.get("code")
            if isinstance(raw_code, str):
                code = raw_code
            raw_message = error.get("message")
            if isinstance(raw_message, str):
                message = raw_message
        raw_id = body.get("request_id")
        if isinstance(raw_id, str) and raw_id:
            request_id = raw_id
    if request_id is None:
        header_id = response.headers.get("x-request-id")
        if header_id:
            request_id = header_id

    retry_after = _parse_retry_after(response.headers.get("retry-after"))

    cls: type[APIStatusError] = APIStatusError
    if code is not None:
        cls = _CODE_CLASSES.get((status, code), cls)
    if cls is APIStatusError:
        cls = _STATUS_CLASSES.get(status, APIStatusError)
    return cls(
        message if message is not None else f"HTTP {status}",
        status=status,
        code=code,
        request_id=request_id,
        retry_after=retry_after,
    )
