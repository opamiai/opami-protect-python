"""R-19 (TS-19): transport errors and non-JSON 2xx bodies through detect() on both clients."""

import socket
import time
import traceback
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpamiProtect,
    OpamiProtect,
    OpamiProtectError,
)

SECRET_TEXT = "SECRET-" + "TEXT"
API_KEY = "opk_" + "test"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
NOT_RUN = "The request was not sent."
MAY_RUN = "The call may have run."

TRANSPORT_CASES = [
    (
        httpx.ConnectError,
        APIConnectionError,
        f"Could not connect to Opami Protect (ConnectError). {NOT_RUN}",
        False,
    ),
    (
        httpx.ConnectTimeout,
        APITimeoutError,
        f"Timed out connecting to Opami Protect (ConnectTimeout). {NOT_RUN}",
        False,
    ),
    (
        httpx.ProxyError,
        APIConnectionError,
        f"Could not connect to Opami Protect (ProxyError). {NOT_RUN}",
        False,
    ),
    (
        httpx.ReadTimeout,
        APITimeoutError,
        f"Timed out waiting for Opami Protect (ReadTimeout). {MAY_RUN}",
        True,
    ),
    (
        httpx.ReadError,
        APIConnectionError,
        f"The connection to Opami Protect failed (ReadError). {MAY_RUN}",
        True,
    ),
    (
        httpx.RemoteProtocolError,
        APIConnectionError,
        f"The connection to Opami Protect failed (RemoteProtocolError). {MAY_RUN}",
        True,
    ),
]
PROXY_VARS = ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"]


def build(cls: Any, handler: Callable[[httpx.Request], httpx.Response]) -> Any:
    return cls(api_key=API_KEY, max_retries=0, _transport=httpx.MockTransport(handler))


async def run_detect(client: Any, text: str) -> Any:
    result = client.detect(text)
    if hasattr(result, "__await__"):
        return await result
    return result


async def capture(client: Any, text: str = SECRET_TEXT) -> OpamiProtectError:
    try:
        await run_detect(client, text)
    except OpamiProtectError as err:
        return err
    raise AssertionError("detect did not raise")


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("exc_cls", "err_cls", "message", "may_have_run"),
    TRANSPORT_CASES,
    ids=[c[0].__name__ for c in TRANSPORT_CASES],
)
async def test_transport_error(
    cls: Any, exc_cls: type, err_cls: type, message: str, may_have_run: bool
) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise exc_cls("SECRET-MSG-4b1d", request=request)

    err = await capture(build(cls, handler))
    assert type(err) is err_cls
    assert str(err) == message
    assert isinstance(err, APIConnectionError)
    assert err.may_have_run is may_have_run
    assert str(err).count(MAY_RUN) == (1 if may_have_run else 0)
    assert len(calls) == 1
    assert err.__cause__ is None
    assert err.__suppress_context__ is True
    trace = "".join(traceback.format_exception(err))
    for marker in ("SECRET-MSG-4b1d", "SECRET-" + "TEXT", "opk_" + "test"):
        assert marker not in trace


@pytest.mark.anyio
async def test_transport_sync_async_equal() -> None:
    for exc_cls, _, _, _ in TRANSPORT_CASES:

        def handler(request: httpx.Request, exc_cls: type = exc_cls) -> httpx.Response:
            raise exc_cls("SECRET-MSG-4b1d", request=request)

        seen = []
        for cls in CLIENTS:
            err = await capture(build(cls, handler))
            seen.append((type(err), str(err)))
        assert seen[0] == seen[1]


def clear_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_real_refused_connection(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_proxy_env(monkeypatch)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    client = cls(api_key=API_KEY, max_retries=0, base_url=f"http://127.0.0.1:{port}")
    err = await capture(client, "x")
    assert type(err) is APIConnectionError
    assert (
        str(err) == "Could not connect to Opami Protect (ConnectError). The request was not sent."
    )
    assert err.may_have_run is False


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_real_read_timeout(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_proxy_env(monkeypatch)
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        client = cls(
            api_key=API_KEY, max_retries=0, timeout=0.2, base_url=f"http://127.0.0.1:{port}"
        )
        start = time.monotonic()
        err = await capture(client, "x")
        assert time.monotonic() - start < 5
    finally:
        sock.close()
    assert type(err) is APITimeoutError
    assert str(err) == f"Timed out waiting for Opami Protect (ReadTimeout). {MAY_RUN}"
    assert err.may_have_run is True


BAD_BODIES = [
    (200, b"<html>SECRET-HTML-7f3a</html>"),
    (200, b""),
    (204, b""),
    (200, b"\xff\xfe\x00"),
    (200, b"[" * 100_000),
]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("status", "content"), BAD_BODIES, ids=["html", "empty", "204", "bytes", "deep"]
)
async def test_non_json_2xx(cls: Any, status: int, content: bytes) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status, content=content)

    err = await capture(build(cls, handler))
    assert type(err) is OpamiProtectError
    assert str(err) == "invalid detect response: body"
    assert err.__cause__ is None
    assert err.__context__ is None
    assert "SECRET-HTML-7f3a" not in str(err) + repr(err)
    assert len(calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "content"), BAD_BODIES, ids=["html", "empty", "204", "bytes", "deep"]
)
async def test_non_json_sync_async_equal(status: int, content: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=content)

    seen = []
    for cls in CLIENTS:
        err = await capture(build(cls, handler))
        seen.append((type(err), str(err)))
    assert seen[0] == seen[1]
