import inspect
import sys
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from opami_protect._config import (
    BASE_URL_ENV,
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
)

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]


async def maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def close(client: Any) -> None:
    if isinstance(client, AsyncOpamiProtect):
        await client.aclose()
    else:
        client.close()


OK = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 2, "cost_eur": "0.0001"},
}


async def send(cls: Any, handler: Any, **kwargs: Any) -> list[Any]:
    """Build a client on a mock transport and call detect twice; return results."""
    client = cls(KEY, _transport=httpx.MockTransport(handler), **kwargs)
    if cls is OpamiProtect:
        try:
            return [client.detect("hi") for _ in range(2)]
        finally:
            client.close()
    try:
        return [await client.detect("hi") for _ in range(2)]
    finally:
        await client.aclose()


async def record(cls: Any, **kwargs: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK)

    await send(cls, handler, **kwargs)
    return seen


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BASE_URL_ENV, raising=False)


pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("cls", CLIENTS)
async def test_default_url(cls: Any) -> None:
    seen = await record(cls)
    assert seen[0].method == "POST"
    assert str(seen[0].url) == "https://api-protect.opami.ai/v1/detect"


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("https://x.example", "https://x.example/v1/detect"),
        ("https://x.example/", "https://x.example/v1/detect"),
        ("https://x.example/proxy/", "https://x.example/proxy/v1/detect"),
    ],
)
async def test_base_url_argument(cls: Any, base: str, expected: str) -> None:
    seen = await record(cls, base_url=base)
    assert str(seen[0].url) == expected


@pytest.mark.parametrize("cls", CLIENTS)
async def test_env_base_url(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BASE_URL_ENV, "https://y.example")
    seen = await record(cls)
    assert str(seen[0].url) == "https://y.example/v1/detect"
    seen = await record(cls, base_url="https://x.example")
    assert str(seen[0].url) == "https://x.example/v1/detect"


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("value", ["", "   "])
async def test_empty_env_base_url(cls: Any, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(BASE_URL_ENV, value)
    seen = await record(cls)
    assert str(seen[0].url) == f"{DEFAULT_BASE_URL}/v1/detect"
    client = cls(KEY)
    try:
        assert client.base_url == DEFAULT_BASE_URL
    finally:
        await close(client)


@pytest.mark.parametrize("cls", CLIENTS)
async def test_headers(cls: Any) -> None:
    seen = await record(cls)
    assert len(seen) == 2
    for request in seen:
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert request.headers["Content-Type"] == "application/json"
        agents = request.headers.get_list("User-Agent")
        assert agents == [f"opami-protect-python/{opami_protect.__version__}"]


@pytest.mark.parametrize("cls", CLIENTS)
async def test_timeout(cls: Any) -> None:
    assert inspect.signature(cls).parameters["timeout"].default == DEFAULT_TIMEOUT
    assert DEFAULT_TIMEOUT == 65.0
    seen = await record(cls)
    assert seen[0].extensions["timeout"] == {
        "connect": 65.0,
        "read": 65.0,
        "write": 65.0,
        "pool": 65.0,
    }
    seen = await record(cls, timeout=5)
    assert set(seen[0].extensions["timeout"].values()) == {5.0}


@pytest.mark.parametrize("cls", CLIENTS)
async def test_redirect_not_followed(cls: Any) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(307, headers={"Location": "https://evil.example/v1/detect"})

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(OpamiProtectError):
            await maybe_await(client.detect("hi"))
    finally:
        await close(client)
    assert len(seen) == 1  # not followed
    assert seen[0].url.host == "api-protect.opami.ai"


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("bad", "secrets"),
    [
        ("https://secretuser:secretpass@x.example", ["secretuser", "secretpass"]),
        ("ftp://secrethost.example", ["secrethost"]),
        ("https://secrethost.example?secretq=1", ["secrethost", "secretq"]),
    ],
)
def test_invalid_base_url(cls: Any, bad: str, secrets: list[str]) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200)

    with pytest.raises(OpamiProtectError) as exc:
        cls(KEY, base_url=bad, _transport=httpx.MockTransport(handler))
    err = exc.value
    for text in (str(err), repr(err)):
        assert bad not in text
        for secret in secrets:
            assert secret not in text
    assert err.__cause__ is None
    assert err.__context__ is None
    assert calls == []


@pytest.mark.parametrize("cls", CLIENTS)
async def test_base_url_property(cls: Any) -> None:
    client = cls(KEY, base_url="https://x.example/proxy/")
    try:
        assert client.base_url == "https://x.example/proxy"
        with pytest.raises(AttributeError):
            client.base_url = "https://z.example"
    finally:
        await close(client)


@pytest.mark.parametrize("cls", CLIENTS)
async def test_repr(cls: Any) -> None:
    client = cls(KEY, base_url="https://x.example")
    sync = OpamiProtect(KEY, base_url="https://x.example")
    try:
        text = repr(client)
        assert "base_url='https://x.example'" in text
        assert KEY not in text
        assert text.startswith(f"{cls.__name__}(")
        if cls is AsyncOpamiProtect:
            assert text == "Async" + repr(sync)
    finally:
        await close(client)
        await close(sync)


@pytest.mark.parametrize("cls", CLIENTS)
def test_no_post_helper(cls: Any) -> None:
    assert not hasattr(cls, "_post")
    for name in ("_client", "_async_client"):
        module = sys.modules.get(f"opami_protect.{name}")
        if module is not None:
            assert not hasattr(module, "json")


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    "bad", ["http://secrethost.example", "http://10.0.0.5", "http://[::ffff:127.0.0.1]"]
)
async def test_http_non_local_refused_in_constructor(cls: Any, bad: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=OK)

    with pytest.raises(OpamiProtectError) as ei:
        cls(api_key=KEY, base_url=bad, _transport=httpx.MockTransport(handler))
    assert "secrethost" not in str(ei.value) + repr(ei.value)
    assert calls == []


@pytest.mark.parametrize("cls", CLIENTS)
async def test_http_loopback_constructs(cls: Any) -> None:
    client = cls(api_key=KEY, base_url="http://127.0.0.1:1")
    assert client.base_url == "http://127.0.0.1:1"
    await close(client)
