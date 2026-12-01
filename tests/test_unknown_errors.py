"""R-19 (TS-19): the fallback matrix for unknown codes and broken error bodies.

Every row runs on ``error_from_response`` directly and through ``detect()`` on both clients.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    OpamiProtect,
    OpamiProtectError,
)
from opami_protect._errors import error_from_response

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
HTML = b"<html><body>Bad gateway SECRET-HTML-7f3a</body></html>"
BAD_BYTES = b"\xff\xfe\x00"
LOCATION = "https://evil.example/v1/detect"


@dataclass(frozen=True)
class Row:
    id: str
    status: int
    body: bytes
    cls_name: str
    code: str | None
    message: str
    headers: dict[str, str] = field(default_factory=dict)
    request_id: str | None = None
    retry_after: int | None = None
    forbidden: tuple[str, ...] = ()


def api_json(code: str, status: int, cls_name: str, *, id: str | None = None) -> Row:
    body = {"error": {"code": code, "message": "m"}, "request_id": "r"}
    return Row(
        id=id or f"{status}-{code}",
        status=status,
        body=json.dumps(body).encode(),
        cls_name=cls_name,
        code=code,
        message="m",
        request_id="r",
    )


def broken_json(raw: bytes, label: str) -> Row:
    return Row(f"400-json-{label}", 400, raw, "BadRequestError", None, "HTTP 400")


ROWS: list[Row] = [
    api_json("brand_new_code", 400, "BadRequestError"),
    api_json("brand_new_code", 401, "AuthenticationError"),
    api_json("brand_new_code", 402, "InsufficientCreditError"),
    api_json("brand_new_code", 403, "PermissionDeniedError"),
    api_json("brand_new_code", 408, "RequestTimeoutError"),
    api_json("brand_new_code", 409, "ConflictError"),
    api_json("brand_new_code", 413, "PayloadTooLargeError"),
    api_json("brand_new_code", 429, "RateLimitedError"),
    api_json("brand_new_code", 503, "ServiceUnavailableError"),
    api_json("cannot_block_self", 400, "BadRequestError"),
    api_json("email_in_use", 409, "ConflictError"),
    api_json("key_limit_reached", 409, "ConflictError"),
    api_json("resource_not_found", 404, "APIStatusError"),
    api_json("brand_new_code", 500, "APIStatusError"),
    api_json("brand_new_code", 418, "APIStatusError"),
    Row(
        "502-html",
        502,
        HTML,
        "APIStatusError",
        None,
        "HTTP 502",
        headers={"Content-Type": "text/html"},
        forbidden=("SECRET-HTML-7f3a", HTML.decode(), "Bad gateway"),
    ),
    Row(
        "502-html-request-id-header",
        502,
        HTML,
        "APIStatusError",
        None,
        "HTTP 502",
        headers={"Content-Type": "text/html", "x-request-id": "req_h"},
        request_id="req_h",
        forbidden=("SECRET-HTML-7f3a", HTML.decode(), "Bad gateway"),
    ),
    Row("503-empty", 503, b"", "ServiceUnavailableError", None, "HTTP 503"),
    Row(
        "500-bad-bytes",
        500,
        BAD_BYTES,
        "APIStatusError",
        None,
        "HTTP 500",
        forbidden=(BAD_BYTES.decode(errors="replace"),),
    ),
    broken_json(b"[]", "list"),
    broken_json(b'"x"', "string"),
    broken_json(b"null", "null"),
    broken_json(b'{"error":"x"}', "error-string"),
    broken_json(b'{"error":{"code":5,"message":7}}', "wrong-types"),
    Row(
        "400-no-message",
        400,
        b'{"error":{"code":"brand_new_code"}}',
        "BadRequestError",
        "brand_new_code",
        "HTTP 400",
    ),
    Row(
        "307-location",
        307,
        b"",
        "APIStatusError",
        None,
        "HTTP 307",
        headers={"Location": LOCATION},
        forbidden=("evil.example", LOCATION),
    ),
    Row(
        "429-retry-after",
        429,
        json.dumps({"error": {"code": "brand_new_code", "message": "m"}}).encode(),
        "RateLimitedError",
        "brand_new_code",
        "m",
        headers={"Retry-After": "3"},
        retry_after=3,
    ),
]
ROW_IDS = [r.id for r in ROWS]


def make_response(row: Row) -> httpx.Response:
    return httpx.Response(row.status, content=row.body, headers=row.headers)


def check(err: BaseException, row: Row) -> None:
    expected = getattr(opami_protect, row.cls_name)
    assert type(err) is expected
    assert isinstance(err, APIStatusError)
    assert isinstance(err, OpamiProtectError)
    assert err.status == row.status
    assert err.code == row.code
    assert err.message == row.message
    assert err.request_id == row.request_id
    assert err.retry_after == row.retry_after
    assert err.may_have_run is False
    assert err.__cause__ is None
    assert err.__context__ is None
    shown = (str(err), repr(err), *(str(a) for a in err.args))
    for fragment in row.forbidden:
        for text in shown:
            assert fragment not in text


@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
def test_error_from_response(row: Row) -> None:
    check(error_from_response(make_response(row)), row)


def make_client(cls: Any, handler: Callable[[httpx.Request], httpx.Response]) -> Any:
    return cls(api_key="opk_test", max_retries=0, _transport=httpx.MockTransport(handler))


async def raised_by_detect(cls: Any, row: Row) -> tuple[APIStatusError, int]:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return make_response(row)

    client = make_client(cls, handler)
    with pytest.raises(APIStatusError) as info:
        result = client.detect("x")
        if hasattr(result, "__await__"):
            await result
    return info.value, len(calls)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_detect_raises_fallback_class(cls: Any, row: Row) -> None:
    err, calls = await raised_by_detect(cls, row)
    check(err, row)
    assert calls == 1


@pytest.mark.anyio
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_sync_and_async_agree(row: Row) -> None:
    seen = []
    for cls in CLIENTS:
        err, _ = await raised_by_detect(cls, row)
        seen.append((type(err), str(err)))
    assert seen[0] == seen[1]
