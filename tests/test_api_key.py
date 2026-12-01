import asyncio
import inspect
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from opami_protect._config import (
    API_KEY_ENV,
    DEFAULT_TIMEOUT,
    mask_api_key,
    resolve_api_key,
)


def test_exported() -> None:
    assert "OpamiProtectError" in opami_protect.__all__
    assert API_KEY_ENV == "OPAMI_API_KEY"


def test_argument_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert resolve_api_key("opk_a") == "opk_a"


def test_env_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert resolve_api_key(None) == "opk_b"


def test_env_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "  opk_b\n")
    assert resolve_api_key(None) == "opk_b"


@pytest.mark.parametrize("value", [None, "", "   \n"])
def test_env_missing(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("OPAMI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPAMI_API_KEY", value)
    with pytest.raises(OpamiProtectError) as exc:
        resolve_api_key(None)
    assert "OPAMI_API_KEY" in str(exc.value)
    assert "api_key" in str(exc.value)


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_argument(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    with pytest.raises(OpamiProtectError, match="api_key is empty"):
        resolve_api_key(value)


@pytest.mark.parametrize("value", [123, b"opk_a", ["opk_a"]])
def test_non_string(value: object) -> None:
    with pytest.raises(OpamiProtectError, match="api_key must be a string"):
        resolve_api_key(value)


@pytest.mark.parametrize("value", ["opk_a b", "opk_a\nb", "opk_a\x00b", "opk_a\x7fb", "opk_é1"])
def test_bad_characters(value: str) -> None:
    with pytest.raises(OpamiProtectError) as exc:
        resolve_api_key(value)
    assert "header" in str(exc.value)
    assert value not in str(exc.value)
    assert value not in repr(exc.value)
    assert exc.value.__cause__ is None
    assert exc.value.__context__ is None


def test_bad_env_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_a b")
    with pytest.raises(OpamiProtectError, match="header"):
        resolve_api_key(None)


def test_no_prefix_or_length_check() -> None:
    assert resolve_api_key("abc") == "abc"


def test_env_read_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_1")
    assert resolve_api_key(None) == "opk_1"
    monkeypatch.setenv("OPAMI_API_KEY", "opk_2")
    assert resolve_api_key(None) == "opk_2"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("opk_ab12cd34ef", "opk_ab12…"),
        ("abcdefghij", "abcdefgh…"),
        ("opk_ab12", "…"),
        ("abc", "…"),
        ("", "…"),
    ],
)
def test_mask(key: str, expected: str) -> None:
    assert mask_api_key(key) == expected


# --- T-5: client constructors -------------------------------------------------

CLIENTS = [OpamiProtect, AsyncOpamiProtect]


def _recorder() -> tuple[list[str], httpx.MockTransport]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={})

    return seen, httpx.MockTransport(handler)


def _sync_auth(api_key: str | None) -> str:
    seen, transport = _recorder()
    client = OpamiProtect(api_key, _transport=transport)
    try:
        client._client.get("/x")
    finally:
        client.close()
    return seen[0]


async def _async_auth(api_key: str | None) -> str:
    seen, transport = _recorder()
    client = AsyncOpamiProtect(api_key, _transport=transport)
    try:
        await client._client.get("/x")
    finally:
        await client.aclose()
    return seen[0]


def test_sync_client_argument_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert _sync_auth("opk_a") == "Bearer opk_a"


def test_sync_client_env_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert _sync_auth(None) == "Bearer opk_b"


@pytest.mark.anyio
async def test_async_client_argument_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert await _async_auth("opk_a") == "Bearer opk_a"


@pytest.mark.anyio
async def test_async_client_env_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    assert await _async_auth(None) == "Bearer opk_b"


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_no_key_raises_before_httpx(monkeypatch: pytest.MonkeyPatch, cls: Any) -> None:
    monkeypatch.delenv("OPAMI_API_KEY", raising=False)
    calls: list[str] = []

    def fail(*a: object, **k: object) -> None:
        calls.append("httpx")
        raise AssertionError("httpx client must not be built")

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append("handler")
        return httpx.Response(200)

    monkeypatch.setattr(httpx.Client, "__init__", fail)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", fail)
    with pytest.raises(OpamiProtectError, match="OPAMI_API_KEY"):
        cls(_transport=httpx.MockTransport(handler))
    assert calls == []


@pytest.mark.anyio
async def test_async_client_env_change_after_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={})

    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    client = AsyncOpamiProtect(_transport=httpx.MockTransport(handler))
    monkeypatch.setenv("OPAMI_API_KEY", "opk_c")
    try:
        await client._client.get("/x")
    finally:
        await client.aclose()
    assert seen == ["Bearer opk_b"]


def test_sync_client_env_change_after_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={})

    monkeypatch.setenv("OPAMI_API_KEY", "opk_b")
    client = OpamiProtect(_transport=httpx.MockTransport(handler))
    monkeypatch.setenv("OPAMI_API_KEY", "opk_c")
    try:
        client._client.get("/x")
    finally:
        client.close()
    assert seen == ["Bearer opk_b"]


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_repr_masked(cls: Any) -> None:
    key = "opk_abcdefghijklmnop"
    client = cls(key)
    try:
        text = repr(client)
        assert key not in text
        assert mask_api_key(key) in text
        assert not hasattr(client, "api_key")
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            asyncio.run(client.aclose())


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_timeout_default(cls: Any) -> None:
    assert DEFAULT_TIMEOUT == 65.0
    default = inspect.signature(cls).parameters["timeout"].default
    assert default == DEFAULT_TIMEOUT


def test_clients_exported() -> None:
    for name in ("OpamiProtect", "AsyncOpamiProtect", "OpamiProtectError"):
        assert name in opami_protect.__all__
