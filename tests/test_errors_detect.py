"""R-18 (TS-18): each API error code raises its class through detect() and protect()."""

from collections.abc import Callable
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
from tests._error_table import ERROR_ROWS

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
ROW_IDS = [r[1] for r in ERROR_ROWS]


def make_handler(
    status: int, code: str, calls: list[int]
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        headers = {"Retry-After": "7"} if status in (429, 503) else {}
        return httpx.Response(
            status,
            json={"error": {"code": code, "message": f"m-{code}"}, "request_id": f"req-{code}"},
            headers=headers,
        )

    return handler


def build(cls: Any, handler: Callable[[httpx.Request], httpx.Response]) -> Any:
    return cls(api_key="opk_test", max_retries=0, _transport=httpx.MockTransport(handler))


async def call(client: Any, method: str) -> None:
    result = getattr(client, method)("x")
    if hasattr(result, "__await__"):
        await result


def check(err: BaseException, status: int, code: str, cls_name: str) -> None:
    assert type(err) is getattr(opami_protect, cls_name)
    assert isinstance(err, APIStatusError)
    assert isinstance(err, OpamiProtectError)
    assert err.status == status
    assert err.code == code
    assert err.message == f"m-{code}"
    assert err.request_id == f"req-{code}"
    assert err.retry_after == (7 if status in (429, 503) else None)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(("status", "code", "group", "cls_name"), ERROR_ROWS, ids=ROW_IDS)
async def test_detect_raises_code_class(
    cls: Any, status: int, code: str, group: str, cls_name: str
) -> None:
    calls: list[int] = []
    client = build(cls, make_handler(status, code, calls))
    with pytest.raises(APIStatusError) as info:
        await call(client, "detect")
    check(info.value, status, code, cls_name)
    assert len(calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("status", "code", "cls_name"),
    [(401, "key_expired", "KeyExpiredError"), (429, "model_busy", "ModelBusyError")],
)
async def test_protect_raises_code_class(cls: Any, status: int, code: str, cls_name: str) -> None:
    calls: list[int] = []
    client = build(cls, make_handler(status, code, calls))
    with pytest.raises(APIStatusError) as info:
        await call(client, "protect")
    check(info.value, status, code, cls_name)
    assert len(calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("status", "code", "group", "cls_name"), ERROR_ROWS, ids=ROW_IDS)
async def test_sync_and_async_agree(status: int, code: str, group: str, cls_name: str) -> None:
    seen = []
    for cls in CLIENTS:
        client = build(cls, make_handler(status, code, []))
        with pytest.raises(APIStatusError) as info:
            await call(client, "detect")
        seen.append((type(info.value), str(info.value)))
    assert seen[0] == seen[1]


def test_stub_message_gone() -> None:
    import pathlib

    root = pathlib.Path(opami_protect.__file__).parent
    for path in root.rglob("*.py"):
        assert "unexpected HTTP status" not in path.read_text()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_evaluation_cap_reached_not_retried(cls: Any) -> None:
    calls: list[int] = []
    handler = make_handler(403, "evaluation_cap_reached", calls)
    client = cls(api_key="opk_test", max_retries=2, _transport=httpx.MockTransport(handler))
    with pytest.raises(opami_protect.EvaluationCapReachedError) as info:
        await call(client, "detect")
    err = info.value
    assert isinstance(err, opami_protect.PermissionDeniedError)
    assert err.may_have_run is False
    assert err.message == "m-evaluation_cap_reached"
    assert len(calls) == 1
