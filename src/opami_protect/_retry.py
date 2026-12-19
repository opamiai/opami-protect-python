"""Sans-IO retry policy for SB-7.

Decisions are made on ``(status, code)``, never ``isinstance`` (TS-18).
Transport-error logic lives in ``_request_errors.py``, not here.
"""

from typing import Final

from . import _core
from ._errors import APIStatusError

MAX_RETRY_AFTER: Final = 60
BACKOFF_INITIAL: Final = 0.5
BACKOFF_MAX: Final = 8.0
BACKOFF_JITTER: Final = 0.25
_RATE_LIMIT_CODES: Final = frozenset({(429, "rate_limited"), (429, "model_busy")})
_BACKOFF_503_CODES: Final = frozenset({"service_unavailable", "access_check_unavailable"})


def backoff_delay(retries_done: int) -> float:
    """Return the backoff wait in seconds before the next retry.

    ``retries_done`` is 0-based: the number of retries already done, so the
    first retry is ``backoff_delay(0)`` (0.5 s base).
    """
    base: float = min(BACKOFF_INITIAL * 2 ** min(retries_done, 4), BACKOFF_MAX)
    jitter: float = _core._jitter()
    return base * (1.0 - BACKOFF_JITTER * jitter)


def retry_delay(
    err: APIStatusError, *, retries_done: int, max_retries: int, keyed: bool = True
) -> float | None:
    """Return the seconds to wait before retrying ``err``, or None to raise it.

    ``keyed`` is False for a call sent without an Idempotency-Key (a call with
    ``labels``). Only a 429 is retried then: a 408 or a 503 can come after the API
    accepted the call, and a retry without a key could be charged twice.
    """
    if retries_done >= max_retries:
        return None
    if (err.status, err.code) in _RATE_LIMIT_CODES:
        if err.retry_after is None:
            return backoff_delay(retries_done)
        if err.retry_after > MAX_RETRY_AFTER:
            return None
        return float(err.retry_after)
    if not keyed:
        return None
    # TS-21: errors the API answers before or without running the model (SB-7).
    # A 408 with any code; Retry-After is not used for these.
    if err.status == 408 or (err.status == 503 and err.code in _BACKOFF_503_CODES):
        return backoff_delay(retries_done)
    return None
