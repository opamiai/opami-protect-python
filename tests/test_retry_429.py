"""R-20 (TS-20): a 429 is retried after Retry-After, through detect() and protect().

Nothing really sleeps: ``FakeClock`` (``tests/conftest.py``) replaces ``time.sleep``
and ``anyio.sleep``, so the clients' real ``_sleep`` runs and only moves ``clock.now``.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    ModelBusyError,
    OpamiProtect,
    RateLimitedError,
    _core,
)
from opami_protect._protect import Protected
from tests._modes import BODY_PLACEHOLDERS
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
FIXED_KEY = "k-fixed-T-44"

# TS-7's minimal valid response (detections mode).
OK = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}

Reply = Callable[[int], httpx.Response]


@pytest.fixture
def fixed_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the generated Idempotency-Key so sync and async requests can be compared."""
    monkeypatch.setattr(_core, "new_idempotency_key", lambda: FIXED_KEY)


def r429(code: str, retry_after: str | None = None) -> Reply:
    def reply(i: int) -> httpx.Response:
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        return httpx.Response(
            429,
            json={"error": {"code": code, "message": "m"}, "request_id": f"req-{i}"},
            headers=headers,
        )

    return reply


def html429(i: int) -> httpx.Response:
    return httpx.Response(429, content=b"<html>slow down</html>")


def ok(i: int) -> httpx.Response:
    return httpx.Response(200, json=OK)


def ok_placeholders(i: int) -> httpx.Response:
    return httpx.Response(200, json=BODY_PLACEHOLDERS)


@dataclass
class Outcome:
    requests: list[httpx.Request] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)
    result: Any = None
    error: APIStatusError | None = None
    elapsed: float = 0.0

    def fingerprint(self) -> tuple[Any, ...]:
        reqs = [(r.method, str(r.url), list(r.headers.raw), r.content) for r in self.requests]
        err = None if self.error is None else (type(self.error), str(self.error))
        return (reqs, self.sleeps, self.result, err)


async def run(
    cls: Any,
    clock: FakeClock,
    replies: list[Reply],
    *,
    method: str = "detect",
    client_kw: dict[str, Any] | None = None,
) -> Outcome:
    out = Outcome()
    start_sleeps = len(clock.sleeps)
    clock.now = 0.0

    def handler(request: httpx.Request) -> httpx.Response:
        i = len(out.requests)
        assert i < len(replies), "more requests than scripted replies"
        out.requests.append(request)
        out.times.append(clock.now)
        return replies[i](i)

    kw: dict[str, Any] = {"api_key": "opk_test", **(client_kw or {})}
    started = time.perf_counter()
    if cls is OpamiProtect:
        client = cls(_transport=httpx.MockTransport(handler), **kw)
        try:
            out.result = getattr(client, method)("x")
        except APIStatusError as exc:
            out.error = exc
        finally:
            client.close()
    else:
        aclient = cls(_transport=httpx.MockTransport(handler), **kw)
        try:
            out.result = await getattr(aclient, method)("x")
        except APIStatusError as exc:
            out.error = exc
        finally:
            await aclient.aclose()
    out.elapsed = time.perf_counter() - started
    out.sleeps = clock.sleeps[start_sleeps:]
    return out


@dataclass(frozen=True)
class Row:
    id: str
    replies: tuple[Reply, ...]
    sleeps: tuple[float, ...]
    requests: int
    error: type[APIStatusError] | None = None
    retry_after: int | None = None
    request_id: str | None = None
    max_retries: int | None = None
    jitter: float | None = None
    method: str = "detect"


def rl(ra: str | None = None) -> Reply:
    return r429("rate_limited", ra)


def mb(ra: str | None = None) -> Reply:
    return r429("model_busy", ra)


ROWS = [
    Row("core-rate_limited", (rl("2"), ok), (2.0,), 2),
    Row("core-model_busy", (mb("2"), ok), (2.0,), 2),
    Row(
        "three-rate_limited",
        (rl("1"), rl("1"), rl("1"), ok),
        (1.0, 1.0),
        3,
        RateLimitedError,
        retry_after=1,
        request_id="req-2",
    ),
    Row(
        "three-model_busy",
        (mb("1"), mb("1"), mb("1"), ok),
        (1.0, 1.0),
        3,
        ModelBusyError,
        retry_after=1,
        request_id="req-2",
    ),
    Row("ra-60", (rl("60"), ok), (60.0,), 2),
    Row("ra-61", (rl("61"), ok), (), 1, RateLimitedError, retry_after=61, request_id="req-0"),
    Row("ra-120", (rl("120"), ok), (), 1, RateLimitedError, retry_after=120, request_id="req-0"),
    Row(
        "ra-120-model_busy",
        (mb("120"), ok),
        (),
        1,
        ModelBusyError,
        retry_after=120,
        request_id="req-0",
    ),
    Row(
        "no-ra-jitter-0",
        (rl(), rl(), rl(), ok),
        (0.5, 1.0),
        3,
        RateLimitedError,
        request_id="req-2",
        jitter=0.0,
    ),
    Row(
        "no-ra-jitter-0.5",
        (rl(), rl(), rl(), ok),
        (0.4375, 0.875),
        3,
        RateLimitedError,
        request_id="req-2",
        jitter=0.5,
    ),
    Row(
        "ra-http-date",
        (rl("Wed, 21 Oct 2026 07:28:00 GMT"), ok),
        (0.5,),
        2,
        jitter=0.0,
    ),
    Row("ra-fraction", (rl("1.5"), ok), (0.5,), 2, jitter=0.0),
    Row("ra-then-none", (rl("2"), rl(), ok), (2.0, 1.0), 3, jitter=0.0),
    Row(
        "max-retries-5",
        (rl(), rl(), rl(), rl(), rl(), rl(), ok),
        (0.5, 1.0, 2.0, 4.0, 8.0),
        6,
        RateLimitedError,
        request_id="req-5",
        max_retries=5,
        jitter=0.0,
    ),
    Row(
        "max-retries-1",
        (rl("1"), rl("1"), ok),
        (1.0,),
        2,
        RateLimitedError,
        retry_after=1,
        request_id="req-1",
        max_retries=1,
    ),
    Row(
        "max-retries-0-ra",
        (rl("2"), ok),
        (),
        1,
        RateLimitedError,
        retry_after=2,
        request_id="req-0",
        max_retries=0,
    ),
    Row(
        "max-retries-0-no-ra",
        (rl(), ok),
        (),
        1,
        RateLimitedError,
        request_id="req-0",
        max_retries=0,
        jitter=0.0,
    ),
    Row(
        "unknown-code",
        (r429("unknown_thing", "2"), ok),
        (),
        1,
        RateLimitedError,
        retry_after=2,
        request_id="req-0",
    ),
    Row("non-json", (html429, ok), (), 1, RateLimitedError),
    Row("protect", (mb("2"), ok_placeholders), (2.0,), 2, method="protect"),
]
ROW_IDS = [r.id for r in ROWS]


def setup_row(row: Row, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    if row.jitter is not None:
        jitter = row.jitter
        monkeypatch.setattr(_core, "_jitter", lambda: jitter)
    return {} if row.max_retries is None else {"max_retries": row.max_retries}


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
@pytest.mark.usefixtures("fixed_key")
async def test_row(cls: Any, row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> None:
    kw = setup_row(row, monkeypatch)
    out = await run(cls, clock, list(row.replies), method=row.method, client_kw=kw)

    assert len(out.requests) == row.requests
    assert out.sleeps == list(row.sleeps)
    assert all(type(s) is float for s in out.sleeps)
    # Each request is sent once the previous sleeps have passed on the fake clock.
    assert out.times == [0.0, *accumulate(out.sleeps)][: row.requests]
    # Nothing really slept.
    assert out.elapsed < 5.0
    # Every attempt carries the same key and the same body.
    assert {r.headers["Idempotency-Key"] for r in out.requests} == {FIXED_KEY}
    assert len({r.content for r in out.requests}) == 1

    if row.error is None:
        assert out.error is None
        final = row.replies[row.requests - 1]
        plain = await run(cls, clock, [final], method=row.method)
        assert plain.error is None
        assert out.result == plain.result
        if row.method == "protect":
            assert isinstance(out.result, Protected)
    else:
        err = out.error
        assert err is not None
        assert type(err) is row.error
        assert err.status == 429
        assert err.retry_after == row.retry_after
        assert err.request_id == row.request_id
        assert err.__cause__ is None
        assert err.__context__ is None


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_core_row_default_client(cls: Any, clock: FakeClock) -> None:
    """R-20 core: built without max_retries; the second request is at least 2 s later."""
    out = await run(cls, clock, [rl("2"), ok])
    plain = await run(cls, clock, [ok])
    assert len(out.requests) == 2
    assert clock.sleeps == [2.0]
    assert out.times[1] >= 2
    assert out.result == plain.result
    first, second = out.requests
    assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
    assert first.content == second.content


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_caller_key_kept_on_retry(cls: Any, clock: FakeClock) -> None:
    seen: list[httpx.Request] = []
    replies = [rl("2"), ok]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return replies[len(seen) - 1](len(seen) - 1)

    client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        client.detect("x", idempotency_key="caller-key")
        client.close()
    else:
        await client.detect("x", idempotency_key="caller-key")
        await client.aclose()
    assert [r.headers["Idempotency-Key"] for r in seen] == ["caller-key", "caller-key"]
    assert clock.sleeps == [2.0]


@pytest.mark.anyio
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
@pytest.mark.usefixtures("fixed_key")
async def test_sync_and_async_agree(
    row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    kw = setup_row(row, monkeypatch)
    seen = [
        (await run(cls, clock, list(row.replies), method=row.method, client_kw=kw)).fingerprint()
        for cls in CLIENTS
    ]
    assert seen[0] == seen[1]


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("value", "exc_type", "message"),
    [
        (-1, ValueError, "max_retries must be 0 or more"),
        (True, TypeError, "max_retries must be an int"),
        ("2", TypeError, "max_retries must be an int"),
    ],
)
def test_constructor_checks_max_retries(
    cls: Any, value: object, exc_type: type[Exception], message: str
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=OK)

    with pytest.raises(exc_type) as info:
        cls(api_key="opk_test", max_retries=value, _transport=httpx.MockTransport(handler))
    assert type(info.value) is exc_type
    assert str(info.value) == message
    assert calls == []


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_constructor_stores_max_retries(cls: Any) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=OK))
    clients = [
        cls(api_key="opk_test", max_retries=5, _transport=transport),
        cls(api_key="opk_test", _transport=transport),
    ]
    assert [c._max_retries for c in clients] == [5, 2]
    for c in clients:
        if cls is OpamiProtect:
            c.close()
        else:
            await c.aclose()
