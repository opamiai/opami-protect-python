"""R-17 (TS-17): JSON round trip of the placeholder list through protect() on both clients."""

import dataclasses
import json
import socket
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, Protected

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
TEXT = "José Silva (jose@example.pt) asked about the order."
ANSWER = "Dear [PERSON_1], we wrote to [EMAIL_1]. Thanks, [PERSON_1]!"
EXPECTED = "Dear José Silva, we wrote to jose@example.pt. Thanks, José Silva!"
BODY_PROTECT: dict[str, Any] = {
    "request_id": "r1",
    "model": "protect-v1",
    "usage": {"characters": len(TEXT), "cost_eur": "0.00005400"},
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
TEXT_TEL = "Llama al +34 600 000 000."
BODY_TEL: dict[str, Any] = {
    "request_id": "r2",
    "model": "protect-v1",
    "usage": {"characters": len(TEXT_TEL), "cost_eur": "0.00001000"},
    "detections": [
        {
            "text": "+34 600 000 000",
            "type": "contact.phone",
            "start": 9,
            "end": 24,
            "entity_id": "contact.phone#1",
        },
    ],
    "placeholder_text": "Llama al [TELÉFONO_1].",
    "placeholders": [
        {
            "placeholder": "[TELÉFONO_1]",
            "entity_id": "contact.phone#1",
            "type": "contact.phone",
            "text": "+34 600 000 000",
        },
    ],
}


def block_network(m: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("network used")

    m.setattr(httpx.Client, "send", boom)
    m.setattr(httpx.AsyncClient, "send", boom)
    m.setattr(httpx.MockTransport, "handle_request", boom)
    m.setattr(httpx.MockTransport, "handle_async_request", boom)
    m.setattr(httpx.HTTPTransport, "handle_request", boom)
    m.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    m.setattr(socket.socket, "connect", boom)
    m.setattr(socket, "create_connection", boom)
    m.setattr(socket, "getaddrinfo", boom)


async def protect_and_close(cls: Any, body: dict[str, Any], text: str) -> tuple[Protected, int]:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=body)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is AsyncOpamiProtect:
        p = await client.protect(text)
        await client.aclose()
    else:
        p = client.protect(text)
        client.close()
    return p, len(calls)


def dump(p: Protected, *, ensure_ascii: bool = True) -> str:
    return json.dumps([dataclasses.asdict(x) for x in p.placeholders], ensure_ascii=ensure_ascii)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_json_round_trip(cls: Any) -> None:
    p, count = await protect_and_close(cls, BODY_PROTECT, TEXT)
    stored = dump(p)
    later = Protected.from_placeholders(json.loads(stored))
    assert later.restore(ANSWER) == p.restore(ANSWER) == EXPECTED
    assert later.restore("No details here.") == "No details here."
    assert later.restore("[PERSON_9]") == "[PERSON_9]"
    assert count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_objects_without_json(cls: Any) -> None:
    p, count = await protect_and_close(cls, BODY_PROTECT, TEXT)
    later = Protected.from_placeholders(p.placeholders)
    assert later.restore(ANSWER) == p.restore(ANSWER) == EXPECTED
    assert later.restore("No details here.") == "No details here."
    assert later.restore("[PERSON_9]") == "[PERSON_9]"
    assert count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_no_network_after_close(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    p, count = await protect_and_close(cls, BODY_PROTECT, TEXT)
    stored = dump(p)
    with monkeypatch.context() as m:
        block_network(m)
        later = Protected.from_placeholders(json.loads(stored))
        assert later.restore(ANSWER) == EXPECTED
        assert p.restore(ANSWER) == EXPECTED
    assert count == 1


@pytest.mark.anyio
async def test_sync_and_async_rebuilds_equal() -> None:
    rebuilt = []
    for cls in CLIENTS:
        p, _ = await protect_and_close(cls, BODY_PROTECT, TEXT)
        rebuilt.append(Protected.from_placeholders(json.loads(dump(p))))
    sync_p, async_p = rebuilt
    assert sync_p == async_p
    assert sync_p.restore(ANSWER) == async_p.restore(ANSWER) == EXPECTED


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("ensure_ascii", [True, False])
async def test_non_ascii_round_trip(cls: Any, ensure_ascii: bool) -> None:
    p, count = await protect_and_close(cls, BODY_TEL, TEXT_TEL)
    assert p.text == "Llama al [TELÉFONO_1]."
    stored = dump(p, ensure_ascii=ensure_ascii)
    later = Protected.from_placeholders(json.loads(stored))
    assert later.restore("Call [TELÉFONO_1].") == "Call +34 600 000 000."
    assert count == 1
