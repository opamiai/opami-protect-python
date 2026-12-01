"""Client configuration helpers."""

import ipaddress
import os
from typing import Final

import httpx

from opami_protect._errors import OpamiProtectError
from opami_protect._version import __version__

API_KEY_ENV: Final = "OPAMI_API_KEY"
DEFAULT_BASE_URL: Final = "https://api-protect.opami.ai"
BASE_URL_ENV: Final = "OPAMI_BASE_URL"
DETECT_PATH: Final = "/v1/detect"
DEFAULT_MODEL: Final = "protect-v1"
USER_AGENT: Final = f"opami-protect-python/{__version__}"
DEFAULT_TIMEOUT: Final = 65.0  # seconds per attempt; decision #4789 on SB-7
DEFAULT_MAX_RETRIES: Final = 2

_HTTP_LOCAL_ONLY: Final = "base_url must use https, or http only for localhost, 127.0.0.0/8 or ::1"
_LOOPBACK_V4: Final = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_V6: Final = ipaddress.IPv6Address("::1")

_ELLIPSIS: Final = "…"
_MASK_VISIBLE: Final = 8


def resolve_api_key(api_key: object) -> str:
    """Return the API key: the argument if not None, else ``OPAMI_API_KEY``.

    The environment is read at call time. Messages never contain the key.
    """
    if api_key is None:
        env_value = os.environ.get(API_KEY_ENV, "").strip()
        if not env_value:
            raise OpamiProtectError(
                f"No api_key given and the environment variable {API_KEY_ENV} "
                "is unset or empty. Pass api_key or set "
                f"{API_KEY_ENV}."
            )
        key = env_value
    elif not isinstance(api_key, str):
        raise OpamiProtectError("api_key must be a string")
    else:
        key = api_key.strip()
        if not key:
            raise OpamiProtectError("api_key is empty")

    if not all("!" <= ch <= "~" for ch in key):
        raise OpamiProtectError(
            "api_key contains characters that are not allowed in an HTTP "
            "header (spaces, control or non-ASCII characters)"
        )
    return key


def mask_api_key(key: str) -> str:
    """Return a safe-to-display form of ``key``: first 8 characters and an ellipsis."""
    if len(key) > _MASK_VISIBLE:
        return key[:_MASK_VISIBLE] + _ELLIPSIS
    return _ELLIPSIS


def _is_local_host(host: str) -> bool:
    """True only for ``localhost``, an IPv4 address in 127.0.0.0/8, or ``::1``."""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return ip in _LOOPBACK_V4
    return ip == _LOOPBACK_V6


def normalize_base_url(base_url: object) -> str:
    """Return ``base_url`` stripped of whitespace and trailing slashes.

    Raises ``OpamiProtectError`` for anything that is not an http(s) URL with a
    host and no user info, query or fragment. Messages never echo the value.
    """
    if not isinstance(base_url, str):
        raise OpamiProtectError("base_url must be a string")
    stripped = base_url.strip().rstrip("/")
    valid = False
    scheme = ""
    host = ""
    has_host = False
    userinfo = b""
    try:
        parsed = httpx.URL(stripped)
        scheme = parsed.scheme
        host = parsed.host.lower()
        has_host = bool(host)  # may raise IDNAError (a ValueError)
        userinfo = parsed.userinfo
        valid = True
    except (httpx.InvalidURL, ValueError):
        valid = False
    if not valid:
        raise OpamiProtectError("base_url is not a valid URL")
    authority = stripped.partition("//")[2].split("/", 1)[0]
    if (
        scheme not in ("http", "https")
        or not has_host
        or userinfo
        or "@" in authority
        or "?" in stripped
        or "#" in stripped
    ):
        raise OpamiProtectError(
            "base_url must be an http or https URL with a host, and no user info, query or fragment"
        )
    if scheme == "http" and not _is_local_host(host):
        raise OpamiProtectError(_HTTP_LOCAL_ONLY)
    return stripped


def resolve_base_url(base_url: object) -> str:
    """Return the base URL: the argument, else ``OPAMI_BASE_URL``, else the default."""
    if base_url is not None:
        return normalize_base_url(base_url)
    env_value = os.environ.get(BASE_URL_ENV, "").strip()
    if env_value:
        return normalize_base_url(env_value)
    return DEFAULT_BASE_URL


def build_headers(api_key: str) -> dict[str, str]:
    """Return the fixed request headers for ``api_key``."""
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }


def check_max_retries(value: object) -> int:
    """Return ``value`` as an int of 0 or more, else raise."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("max_retries must be an int")
    if value < 0:
        raise ValueError("max_retries must be 0 or more")
    return int(value)
