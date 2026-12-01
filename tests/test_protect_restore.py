"""R-15 (TS-15): Protected.restore through protect() on both clients."""

import inspect
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect
from tests._modes import _base

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
TEXT = "José Silva (jose@example.pt) asked about the order."
ANSWER = "Dear [PERSON_1], we wrote to [EMAIL_1]. Thanks, [PERSON_1]!"
RESTORED = "Dear José Silva, we wrote to jose@example.pt. Thanks, José Silva!"
BODY = _base(
    placeholder_text="[PERSON_1] ([EMAIL_1]) asked about the order.",
    placeholders=[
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
)


async def protect_once(cls: Any) -> tuple[Any, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=BODY)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is AsyncOpamiProtect:
        p = await client.protect(TEXT)
        await client.aclose()
    else:
        p = client.protect(TEXT)
        client.close()
    return p, seen


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_restore_answer(cls: Any) -> None:
    p, seen = await protect_once(cls)
    assert p.restore(ANSWER) == RESTORED
    assert len(seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_restore_unchanged_and_unknown(cls: Any) -> None:
    p, seen = await protect_once(cls)
    assert p.restore("No details here.") == "No details here."
    assert p.restore("[PERSON_9]") == "[PERSON_9]"
    assert len(seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_restore_is_plain_method(cls: Any) -> None:
    p, seen = await protect_once(cls)
    assert inspect.iscoroutinefunction(type(p).restore) is False
    assert not inspect.isawaitable(p.restore(ANSWER))
    assert len(seen) == 1


@pytest.mark.anyio
async def test_restore_sync_async_equal() -> None:
    ps, _ = await protect_once(OpamiProtect)
    pa, _ = await protect_once(AsyncOpamiProtect)
    assert ps.restore(ANSWER) == pa.restore(ANSWER) == RESTORED


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_restore_none_raises(cls: Any) -> None:
    p, seen = await protect_once(cls)
    with pytest.raises(TypeError):
        p.restore(None)
    assert len(seen) == 1
