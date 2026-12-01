"""R-16 (TS-16 §2): Protected.restore is local, works after close, holds no client."""

import asyncio
import gc
import inspect
import pickle
import socket
import weakref
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from opami_protect._protect import Protected

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
TEXT = "José Silva (jose@example.pt) asked about the order."
ANSWER = "Dear [PERSON_1], we wrote to [EMAIL_1]. Thanks, [PERSON_1]!"
EXPECTED = "Dear José Silva, we wrote to jose@example.pt. Thanks, José Silva!"
SINGLE_ANSWER = "Hi [PERSON_1], mail [EMAIL_1]."
SINGLE_EXPECTED = "Hi [EMAIL_1], mail ana@example.pt."

_COMMON: dict[str, Any] = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [
        {
            "text": "José Silva",
            "type": "person.name.full",
            "start": 0,
            "end": 10,
            "entity_id": "person.name#1",
        },
        {
            "text": "jose@example.pt",
            "type": "contact.email",
            "start": 12,
            "end": 27,
            "entity_id": "contact.email#1",
        },
    ],
    "usage": {"characters": 51, "cost_eur": "0.00010200"},
}
BODY_PROTECT: dict[str, Any] = {
    **_COMMON,
    "placeholder_text": "[PERSON_1] ([EMAIL_1]) asked about the order.",
    "placeholders": [
        {
            "placeholder": "[PERSON_1]",
            "entity_id": "person.name#1",
            "type": "person.name.full",
            "text": "José Silva",
        },
        {
            "placeholder": "[EMAIL_1]",
            "entity_id": "contact.email#1",
            "type": "contact.email",
            "text": "jose@example.pt",
        },
    ],
}
BODY_SINGLE_PASS: dict[str, Any] = {
    **_COMMON,
    "placeholder_text": "Hi [PERSON_1], mail [EMAIL_1].",
    "placeholders": [
        {
            "placeholder": "[PERSON_1]",
            "entity_id": "person.name#1",
            "type": "person.name.full",
            "text": "[EMAIL_1]",
        },
        {
            "placeholder": "[EMAIL_1]",
            "entity_id": "contact.email#1",
            "type": "contact.email",
            "text": "ana@example.pt",
        },
    ],
}


def make_client(cls: Any, body: dict[str, Any], seen: list[httpx.Request]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    return cls(KEY, _transport=httpx.MockTransport(handler))


async def protect_and_close(cls: Any, body: dict[str, Any], seen: list[httpx.Request]) -> Any:
    client = make_client(cls, body, seen)
    if cls is AsyncOpamiProtect:
        p = await client.protect(TEXT)
        await client.aclose()
    else:
        p = client.protect(TEXT)
        client.close()
    return p


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l1_restore_after_with_block(cls: Any) -> None:
    seen: list[httpx.Request] = []
    client = make_client(cls, BODY_PROTECT, seen)
    if cls is AsyncOpamiProtect:
        async with client:
            p = await client.protect(TEXT)
        assert p.restore(ANSWER) == EXPECTED
        with pytest.raises(OpamiProtectError, match="client is closed"):
            await client.protect(TEXT)
    else:
        with client:
            p = client.protect(TEXT)
        assert p.restore(ANSWER) == EXPECTED
        with pytest.raises(OpamiProtectError, match="client is closed"):
            client.protect(TEXT)
    assert len(seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l2_restore_after_close(cls: Any) -> None:
    seen: list[httpx.Request] = []
    client = make_client(cls, BODY_PROTECT, seen)
    if cls is AsyncOpamiProtect:
        p = await client.protect(TEXT)
        await client.aclose()
        assert p.restore(ANSWER) == EXPECTED
        with pytest.raises(OpamiProtectError, match="client is closed"):
            await client.protect(TEXT)
    else:
        p = client.protect(TEXT)
        client.close()
        assert p.restore(ANSWER) == EXPECTED
        with pytest.raises(OpamiProtectError, match="client is closed"):
            client.protect(TEXT)
    assert len(seen) == 1


def _boom(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("network used")


async def _aboom(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("network used")


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l3_restore_uses_no_network(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    p = await protect_and_close(cls, BODY_PROTECT, seen)
    q = await protect_and_close(cls, BODY_SINGLE_PASS, [])
    with monkeypatch.context() as m:
        m.setattr(httpx.Client, "send", _boom)
        m.setattr(httpx.AsyncClient, "send", _aboom)
        m.setattr(httpx.MockTransport, "handle_request", _boom)
        m.setattr(httpx.MockTransport, "handle_async_request", _aboom)
        m.setattr(httpx.HTTPTransport, "handle_request", _boom)
        m.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _aboom)
        m.setattr(socket.socket, "connect", _boom)
        m.setattr(socket, "create_connection", _boom)
        m.setattr(socket, "getaddrinfo", _boom)
        assert p.restore(ANSWER) == EXPECTED
        assert q.restore(SINGLE_ANSWER) == SINGLE_EXPECTED
    assert len(seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l4_result_does_not_hold_client(cls: Any) -> None:
    async def helper() -> tuple[Any, Any]:
        client = make_client(cls, BODY_PROTECT, [])
        if cls is AsyncOpamiProtect:
            p = await client.protect(TEXT)
            await client.aclose()
        else:
            p = client.protect(TEXT)
            client.close()
        return p, weakref.ref(client)

    p, ref = await helper()
    gc.collect()
    assert ref() is None
    assert p.restore(ANSWER) == EXPECTED


def test_l5_async_result_restores_outside_loop() -> None:
    async def make() -> Any:
        client = make_client(AsyncOpamiProtect, BODY_PROTECT, [])
        p = await client.protect(TEXT)
        await client.aclose()
        return p

    p = asyncio.run(make())
    assert p.restore(ANSWER) == EXPECTED
    assert inspect.iscoroutine(p.restore(ANSWER)) is False


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l6_pickled_copy_restores(cls: Any) -> None:
    p = await protect_and_close(cls, BODY_PROTECT, [])
    assert pickle.loads(pickle.dumps(p)).restore(ANSWER) == EXPECTED


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_l7_single_pass_through_protect(cls: Any) -> None:
    p = await protect_and_close(cls, BODY_SINGLE_PASS, [])
    assert p.restore(SINGLE_ANSWER) == SINGLE_EXPECTED
    assert p.restore("[PERSON_10]") == "[PERSON_10]"


def test_restore_docstring_promises() -> None:
    doc = Protected.restore.__doc__ or ""
    assert "no network call" in doc
    assert "after the client is closed" in doc
