"""Map transport errors from httpx to the SDK's connection errors."""

from __future__ import annotations

from typing import Final

import httpx

from opami_protect._errors import APIConnectionError, APITimeoutError

_NOT_SENT_NOTE: Final = "The request was not sent."

# Errors raised before any byte of the request left the machine.
_NOT_SENT: Final = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
)


def was_sent(exc: httpx.RequestError) -> bool:
    """False only when the request certainly was not sent."""
    return not isinstance(exc, _NOT_SENT)


def error_from_request_error(exc: httpx.RequestError) -> APIConnectionError:
    """Build the error for a transport failure. Returns it and never raises.

    Only the class name of ``exc`` is used: its message and request may hold
    the key or the text.
    """
    sent = was_sent(exc)
    name = type(exc).__name__
    if isinstance(exc, httpx.TimeoutException):
        if sent:
            message = f"Timed out waiting for Opami Protect ({name})."
        else:
            message = f"Timed out connecting to Opami Protect ({name}). {_NOT_SENT_NOTE}"
        return APITimeoutError(message, may_have_run=sent)
    if sent:
        message = f"The connection to Opami Protect failed ({name})."
    else:
        message = f"Could not connect to Opami Protect ({name}). {_NOT_SENT_NOTE}"
    return APIConnectionError(message, may_have_run=sent)
