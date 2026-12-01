import sys
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from tests._calls import FakeCall

KEY = "opk_testkey123456"


class CountingTransport(httpx.MockTransport):
    def __init__(self, handler: Any) -> None:
        super().__init__(handler)
        self.closes = 0

    def close(self) -> None:
        self.closes += 1

    async def aclose(self) -> None:
        self.closes += 1


def make(cls: Any) -> tuple[Any, CountingTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    transport = CountingTransport(handler)
    return cls(KEY, _transport=transport), transport, seen


def test_sync_enter_returns_self_and_closes_once() -> None:
    c, t, _ = make(OpamiProtect)
    with c as x:
        assert x is c
    assert t.closes == 1


def test_sync_exception_propagates_and_closes_once() -> None:
    c, t, _ = make(OpamiProtect)
    err = ValueError("boom")
    with pytest.raises(ValueError) as info:
        with c:
            raise err
    assert info.value is err
    assert t.closes == 1


def test_sync_close_twice() -> None:
    c, t, _ = make(OpamiProtect)
    c.close()
    c.close()
    assert t.closes == 1


def test_sync_use_after_close() -> None:
    c, _, seen = make(OpamiProtect)
    c.close()
    with pytest.raises(OpamiProtectError, match="client is closed"):
        c._send(FakeCall())
    assert seen == []


def test_sync_enter_after_close() -> None:
    c, _, _ = make(OpamiProtect)
    c.close()
    with pytest.raises(OpamiProtectError, match="client is closed"):
        with c:
            pass


def test_sync_nested_with() -> None:
    c, t, _ = make(OpamiProtect)
    with c:
        with c as inner:
            assert inner is c
        assert t.closes == 1
        assert c._closed
    assert t.closes == 1


@pytest.mark.anyio
async def test_async_enter_returns_self_and_closes_once() -> None:
    c, t, _ = make(AsyncOpamiProtect)
    async with c as x:
        assert x is c
    assert t.closes == 1


@pytest.mark.anyio
async def test_async_exception_propagates_and_closes_once() -> None:
    c, t, _ = make(AsyncOpamiProtect)
    err = ValueError("boom")
    with pytest.raises(ValueError) as info:
        async with c:
            raise err
    assert info.value is err
    assert t.closes == 1


@pytest.mark.anyio
async def test_async_aclose_twice() -> None:
    c, t, _ = make(AsyncOpamiProtect)
    await c.aclose()
    await c.aclose()
    assert t.closes == 1


@pytest.mark.anyio
async def test_async_use_after_close() -> None:
    c, _, seen = make(AsyncOpamiProtect)
    await c.aclose()
    with pytest.raises(OpamiProtectError, match="client is closed"):
        await c._send(FakeCall())
    assert seen == []


@pytest.mark.anyio
async def test_async_enter_after_close() -> None:
    c, _, _ = make(AsyncOpamiProtect)
    await c.aclose()
    with pytest.raises(OpamiProtectError, match="client is closed"):
        async with c:
            pass


@pytest.mark.anyio
async def test_async_nested_with() -> None:
    c, t, _ = make(AsyncOpamiProtect)
    async with c:
        async with c as inner:
            assert inner is c
        assert t.closes == 1
        assert c._closed
    assert t.closes == 1


def test_async_client_is_not_a_sync_context_manager() -> None:
    expected = TypeError if sys.version_info >= (3, 11) else AttributeError
    with pytest.raises(expected):
        with AsyncOpamiProtect(api_key="opk_x"):  # type: ignore[attr-defined]
            pass
