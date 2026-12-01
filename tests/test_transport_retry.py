"""P-47/P-68 (TS-21 §3): sent transport failures are never retried; connect-phase ones are, with the same key.

Each httpx failure raised by the MockTransport handler becomes TS-19's error with
``may_have_run == _request_errors.was_sent(exc)``; the note comes only from the
``__str__`` suffix. The rows run with ``max_retries=0`` so the four connect-phase
classes (``was_sent`` False) make one attempt; the retry rows are at the end of the file (T-68).
``FakeClock`` comes from ``tests/conftest.py``.
"""

import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpamiProtect,
    OpamiProtect,
    _core,
    _request_errors,
    _retry,
)
from opami_protect._errors import MAY_HAVE_RUN_NOTE, APIError
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
JITTER = 0.3


class Novel(httpx.TransportError):
    """A transport error httpx may add later: treated as sent."""


CONNECT = "Could not connect to Opami Protect ({name}). The request was not sent."
CONNECT_TIMEOUT = "Timed out connecting to Opami Protect ({name}). The request was not sent."
WAIT_TIMEOUT = "Timed out waiting for Opami Protect ({name}). The call may have run."
FAILED = "The connection to Opami Protect failed ({name}). The call may have run."

# (httpx class, TS-19 error class, expected str(err) template, may_have_run)
CASES: list[tuple[type[httpx.RequestError], type[APIConnectionError], str, bool]] = [
    (httpx.ConnectError, APIConnectionError, CONNECT, False),
    (httpx.ConnectTimeout, APITimeoutError, CONNECT_TIMEOUT, False),
    (httpx.PoolTimeout, APITimeoutError, CONNECT_TIMEOUT, False),
    (httpx.ProxyError, APIConnectionError, CONNECT, False),
    (httpx.LocalProtocolError, APIConnectionError, FAILED, True),
    (httpx.UnsupportedProtocol, APIConnectionError, FAILED, True),
    (httpx.ReadTimeout, APITimeoutError, WAIT_TIMEOUT, True),
    (httpx.WriteTimeout, APITimeoutError, WAIT_TIMEOUT, True),
    (httpx.ReadError, APIConnectionError, FAILED, True),
    (httpx.WriteError, APIConnectionError, FAILED, True),
    (httpx.RemoteProtocolError, APIConnectionError, FAILED, True),
    (httpx.CloseError, APIConnectionError, FAILED, True),
    (httpx.DecodingError, APIConnectionError, FAILED, True),
    (Novel, APIConnectionError, FAILED, True),
]
CASE_IDS = [c[0].__name__ for c in CASES]

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def fixed_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: JITTER)


async def run(cls: Any, handler: Handler, **client_kw: Any) -> APIError:
    """Run one detect() and return the error it raised."""
    client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler), **client_kw)
    try:
        result = client.detect("x")
        if inspect.isawaitable(result):
            await result
    except APIError as err:
        return err
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()
    raise AssertionError("detect did not raise")


def raising(exc_cls: type[httpx.RequestError], raised: list[httpx.RequestError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        exc = exc_cls("boom", request=request)
        raised.append(exc)
        raise exc

    return handler


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(("exc_cls", "err_cls", "template", "sent"), CASES, ids=CASE_IDS)
async def test_transport_error_one_attempt(
    cls: Any,
    exc_cls: type[httpx.RequestError],
    err_cls: type[APIConnectionError],
    template: str,
    sent: bool,
    clock: FakeClock,
) -> None:
    raised: list[httpx.RequestError] = []
    err = await run(cls, raising(exc_cls, raised), max_retries=0)

    assert len(raised) == 1
    assert type(err) is err_cls
    assert err.may_have_run is sent
    assert err.may_have_run == _request_errors.was_sent(raised[0])

    expected = template.format(name=exc_cls.__name__)
    assert str(err) == expected
    suffix = " " + MAY_HAVE_RUN_NOTE
    assert err.message == (expected[: -len(suffix)] if sent else expected)
    assert MAY_HAVE_RUN_NOTE not in err.message
    assert str(err).count(MAY_HAVE_RUN_NOTE) == (1 if sent else 0)
    assert str(err).endswith(MAY_HAVE_RUN_NOTE) is sent

    assert clock.sleeps == []


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_408_then_read_timeout(cls: Any, clock: FakeClock) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                408,
                json={
                    "error": {"code": "request_timeout", "message": "m-0"},
                    "request_id": "req-0",
                },
            )
        raise httpx.ReadTimeout("boom", request=request)

    err = await run(cls, handler)

    assert type(err) is APITimeoutError
    assert err.status is None
    assert err.may_have_run is True
    assert str(err) == WAIT_TIMEOUT.format(name="ReadTimeout")
    assert str(err).count(MAY_HAVE_RUN_NOTE) == 1
    assert err.__cause__ is None
    assert len(calls) == 2
    assert calls[0].headers["Idempotency-Key"] == calls[1].headers["Idempotency-Key"]
    assert clock.sleeps == [_retry.backoff_delay(0)]


@pytest.mark.anyio
async def test_sync_async_same(clock: FakeClock) -> None:
    for exc_cls, *_ in CASES:
        seen = []
        for cls in CLIENTS:
            err = await run(cls, raising(exc_cls, []), max_retries=0)
            seen.append((type(err), str(err), err.may_have_run))
        assert seen[0] == seen[1], exc_cls.__name__
    assert clock.sleeps == []


NOT_SENT = [c for c in CASES if not c[3]]
SENT = [c for c in CASES if c[3]]


def failing_then_ok(
    exc_cls: type[httpx.RequestError], failures: int, calls: list[httpx.Request]
) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) <= failures:
            raise exc_cls("boom", request=request)
        return httpx.Response(
            200,
            json={
                "request_id": "r-ok",
                "model": "protect-v1",
                "detections": [],
                "usage": {"characters": 1, "cost_eur": "0.0001"},
            },
        )

    return handler


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("case", NOT_SENT, ids=[c[0].__name__ for c in NOT_SENT])
async def test_connect_failure_retried_with_same_key(
    cls: Any, case: tuple[Any, ...], clock: FakeClock
) -> None:
    calls: list[httpx.Request] = []
    client = cls(
        api_key="opk_test",
        _transport=httpx.MockTransport(failing_then_ok(case[0], 2, calls)),
    )
    try:
        result = client.detect("x")
        if inspect.isawaitable(result):
            result = await result
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()

    assert result.request_id == "r-ok"  # type: ignore[union-attr]
    assert len(calls) == 3
    assert len({c.headers["Idempotency-Key"] for c in calls}) == 1
    assert len({c.content for c in calls}) == 1
    assert clock.sleeps == [_retry.backoff_delay(0), _retry.backoff_delay(1)]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("case", NOT_SENT, ids=[c[0].__name__ for c in NOT_SENT])
async def test_connect_failure_budget_used_up(
    cls: Any, case: tuple[Any, ...], clock: FakeClock
) -> None:
    raised: list[httpx.RequestError] = []
    err = await run(cls, raising(case[0], raised), max_retries=2)

    assert len(raised) == 3
    assert type(err) is case[1]
    assert err.may_have_run is False
    assert str(err) == case[2].format(name=case[0].__name__)
    assert clock.sleeps == [_retry.backoff_delay(0), _retry.backoff_delay(1)]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("case", SENT, ids=[c[0].__name__ for c in SENT])
async def test_sent_failure_never_retried(
    cls: Any, case: tuple[Any, ...], clock: FakeClock
) -> None:
    raised: list[httpx.RequestError] = []
    err = await run(cls, raising(case[0], raised), max_retries=2)

    assert len(raised) == 1
    assert err.may_have_run is True
    assert clock.sleeps == []


def status_reply(status: int, code: str) -> httpx.Response:
    return httpx.Response(
        status,
        json={"error": {"code": code, "message": "m"}, "request_id": f"req-{status}"},
    )


def scripted(steps: list[Any], calls: list[httpx.Request]) -> Handler:
    """Each step is an exception class to raise or a Response to return."""

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        step = steps[len(calls) - 1]
        if isinstance(step, httpx.Response):
            return step
        raise step("boom", request=request)

    return handler


def ok_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "request_id": "r-ok",
            "model": "protect-v1",
            "detections": [],
            "usage": {"characters": 1, "cost_eur": "0.0001"},
        },
    )


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_connect_then_408_then_200_shares_counter(cls: Any, clock: FakeClock) -> None:
    calls: list[httpx.Request] = []
    steps = [httpx.ConnectError, status_reply(408, "request_timeout"), ok_response()]
    client = cls(api_key="opk_test", _transport=httpx.MockTransport(scripted(steps, calls)))
    try:
        result = client.detect("x")
        if inspect.isawaitable(result):
            result = await result
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()

    assert result.request_id == "r-ok"
    assert len(calls) == 3
    assert len({c.headers["Idempotency-Key"] for c in calls}) == 1
    assert clock.sleeps == [_retry.backoff_delay(0), _retry.backoff_delay(1)]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_connect_then_408_budget_one_raises_408(cls: Any, clock: FakeClock) -> None:
    calls: list[httpx.Request] = []
    steps = [httpx.ConnectError, status_reply(408, "request_timeout"), ok_response()]
    err = await run(cls, scripted(steps, calls), max_retries=1)

    assert isinstance(err, APIStatusError)
    assert err.status == 408
    assert len(calls) == 2
    assert clock.sleeps == [_retry.backoff_delay(0)]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_connect_then_409_is_first_attempt_409(cls: Any, clock: FakeClock) -> None:
    calls: list[httpx.Request] = []
    steps = [httpx.ConnectError, status_reply(409, "idempotency_key_reused")]
    err = await run(cls, scripted(steps, calls))

    assert isinstance(err, APIStatusError)
    assert err.status == 409
    assert err.code == "idempotency_key_reused"
    assert err.__cause__ is None
    assert err.may_have_run is False
    assert MAY_HAVE_RUN_NOTE not in str(err)
    assert len(calls) == 2
