import ast
import importlib.metadata
import re
import time
import uuid
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError, _core
from opami_protect._config import DEFAULT_BASE_URL, DETECT_PATH, USER_AGENT
from opami_protect._core import Done, Retry
from tests._calls import FakeCall

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
SRC = Path(__file__).resolve().parent.parent / "src" / "opami_protect"

pytestmark = pytest.mark.anyio


def make(cls: Any, handler: Any, **kw: Any) -> Any:
    return cls(KEY, _transport=httpx.MockTransport(handler), **kw)


async def send(client: Any, call: Any) -> Any:
    if isinstance(client, AsyncOpamiProtect):
        return await client._send(call)
    return client._send(call)


def record_sleeps(client: Any) -> list[float]:
    sleeps: list[float] = []
    if isinstance(client, AsyncOpamiProtect):

        async def asleep(seconds: float) -> None:
            sleeps.append(seconds)

        client._sleep = asleep
    else:
        client._sleep = sleeps.append
    return sleeps


@pytest.mark.parametrize("cls", CLIENTS)
async def test_requests_and_retry(cls: Any) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    client = make(cls, handler)
    sleeps = record_sleeps(client)
    call = FakeCall([Retry(0.5), Done("ok")], content=b'{"a":1}')
    assert await send(client, call) == "ok"
    assert sleeps == [0.5]
    assert call.requests == 2
    assert len(seen) == 2
    for r in seen:
        assert r.method == "POST"
        assert str(r.url) == DEFAULT_BASE_URL + DETECT_PATH
        assert r.content == b'{"a":1}'
        assert r.headers["idempotency-key"] == "k-1"
        assert r.headers["authorization"] == f"Bearer {KEY}"
        assert r.headers["content-type"] == "application/json"
        assert r.headers["user-agent"] == USER_AGENT


@pytest.mark.parametrize("cls", CLIENTS)
async def test_call_error_propagates_unchanged(cls: Any) -> None:
    err = OpamiProtectError("boom")
    client = make(cls, lambda r: httpx.Response(200))
    with pytest.raises(OpamiProtectError) as info:
        await send(client, FakeCall([err]))
    assert info.value is err


@pytest.mark.parametrize("cls", CLIENTS)
async def test_connect_error_reaches_on_request_error(cls: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("x", request=request)

    client = make(cls, handler)
    call = FakeCall([Done("after-error")])
    assert await send(client, call) == "after-error"
    assert len(call.errors) == 1
    assert isinstance(call.errors[0], httpx.ConnectError)
    assert call.responses == []


@pytest.mark.parametrize("cls", CLIENTS)
async def test_value_error_propagates(cls: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise ValueError("bug")

    client = make(cls, handler)
    call = FakeCall([Done("x")])
    with pytest.raises(ValueError, match="bug"):
        await send(client, call)
    assert call.errors == []
    assert call.responses == []


async def test_async_cancel_during_sleep() -> None:
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200)

    client = make(AsyncOpamiProtect, handler)
    call = FakeCall([Retry(100.0), Done("never")])
    with anyio.move_on_after(0.05) as scope:
        await client._send(call)
    assert scope.cancelled_caught
    assert requests == 1
    assert call.requests == 1


def test_sync_sleep_uses_time_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []
    monkeypatch.setattr(time, "sleep", calls.append)
    OpamiProtect(KEY)._sleep(1.5)
    assert calls == [1.5]


async def test_async_sleep_uses_anyio_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        calls.append(seconds)

    monkeypatch.setattr(anyio, "sleep", fake_sleep)
    await AsyncOpamiProtect(KEY)._sleep(2.5)
    assert calls == [2.5]


@pytest.mark.parametrize("cls", CLIENTS)
async def test_closed_client_raises_without_request(cls: Any) -> None:
    handled = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal handled
        handled += 1
        return httpx.Response(200)

    client = make(cls, handler)
    client._closed = True
    call = FakeCall()
    with pytest.raises(OpamiProtectError, match="^client is closed$"):
        await send(client, call)
    assert handled == 0
    assert call.requests == 0


@pytest.mark.parametrize("cls", CLIENTS)
def test_max_retries_stored(cls: Any) -> None:
    assert cls(KEY)._max_retries == 2
    assert cls(KEY, max_retries=5)._max_retries == 5
    assert cls(KEY)._closed is False


def test_new_idempotency_key_is_uuid4() -> None:
    key = _core.new_idempotency_key()
    assert str(uuid.UUID(key)) == key
    assert uuid.UUID(key).version == 4


def test_jitter_patch_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    assert 0 <= _core._jitter() < 1
    monkeypatch.setattr(_core, "_jitter", lambda: 0.25)
    assert _core._jitter() == 0.25


def test_no_from_import_of_hooks() -> None:
    bad: list[str] = []
    for path in SRC.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                is_core = (node.level == 1 and node.module == "_core") or (
                    node.level == 0 and node.module == "opami_protect._core"
                )
                if is_core:
                    names = {a.name for a in node.names}
                    if names & {"_jitter", "new_idempotency_key"}:
                        bad.append(f"{path.name}:{node.lineno}")
    assert bad == []


@pytest.mark.parametrize("cls", CLIENTS)
def test_no_post_attribute(cls: Any) -> None:
    assert not hasattr(cls, "_post")


@pytest.mark.parametrize("name", ["_client.py", "_async_client.py"])
def test_client_modules_do_not_import_json_uuid_random(name: str) -> None:
    tree = ast.parse((SRC / name).read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    assert not imported & {"json", "uuid", "random"}


def test_httpx_requires_anyio() -> None:
    requirements = importlib.metadata.requires("httpx") or []
    names = {re.split(r"[ ;<>=!~\[(]", r, maxsplit=1)[0].lower() for r in requirements}
    assert "anyio" in names
