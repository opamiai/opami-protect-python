"""R-11 through detect() on both clients (TS-11)."""

from decimal import Decimal
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from opami_protect._results import DetectResult

CLIENTS = [OpamiProtect, AsyncOpamiProtect]


def body(usage: str) -> bytes:
    return (
        '{"request_id":"req_1","model":"protect-v1","detections":[],"usage":' + usage + "}"
    ).encode()


async def call(cls: Any, usage: str) -> tuple[DetectResult, int]:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=body(usage))

    client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        try:
            result = client.detect("x")
        finally:
            client.close()
    else:
        try:
            result = await client.detect("x")
        finally:
            await client.aclose()
    return result, calls


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_cost_is_decimal(cls: Any) -> None:
    result, calls = await call(cls, '{"characters":18,"cost_eur":"0.00001800"}')
    assert calls == 1
    cost = result.usage.cost_eur
    assert cost == Decimal("0.00001800")
    assert type(cost) is Decimal
    assert str(cost) == "0.00001800"
    assert type(result.usage.characters) is int
    assert result.usage.characters == 18


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_numeric_cost_refused_without_retry(cls: Any) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=body('{"characters":18,"cost_eur":0.000018}'))

    client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
    with pytest.raises(OpamiProtectError) as info:
        if cls is OpamiProtect:
            try:
                client.detect("x")
            finally:
                client.close()
        else:
            try:
                await client.detect("x")
            finally:
                await client.aclose()
    assert str(info.value) == "invalid detect response: usage.cost_eur"
    assert calls == 1
