"""R-37 (TS-37): on-premise 503 codes are not retried, may_have_run is False, message kept.

Messages are the API's own (``api/src/error.rs`` @ b9e1ec8, lines 325-387).
"""

import logging
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    LeaseExpiredError,
    OpamiProtect,
    ServiceUnavailableError,
    _core,
    _retry,
)
from tests._error_table import ERROR_ROWS, ONPREM_CODES
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
END = "Do not send this text elsewhere."

MESSAGES = {
    "lease_expired": f"The runtime has no live lease, so it processed nothing. {END}",
    "licence_stopped": f"The licence of this runtime is stopped, so it processed nothing. {END}",
    "capacity_reached": (
        f"The licence has no free runtime capacity, so this runtime processed nothing. {END}"
    ),
    "runtime_refused": f"This runtime version is refused, so it processed nothing. {END}",
    "agent_starting": (f"The licence agent is starting, so the runtime processed nothing. {END}"),
    "build_not_allowed": (
        "The licence does not allow this model build, so the runtime processed nothing. " + END
    ),
    "lease_invalid": f"The runtime's lease failed a check, so it processed nothing. {END}",
    "package_invalid": (
        f"The model package failed its check, so the runtime processed nothing. {END}"
    ),
}
assert set(MESSAGES) == ONPREM_CODES

CLASS_NAMES = {code: name for status, code, _g, name in ERROR_ROWS if code in ONPREM_CODES}
CODES = sorted(ONPREM_CODES)

OK = {
    "request_id": "r-ok",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}


def answer(code: str, message: str, i: int) -> httpx.Response:
    return httpx.Response(
        503,
        json={"error": {"code": code, "message": message}, "request_id": f"req-{i}"},
        headers={"Retry-After": "1"},
    )


async def call(
    cls: Any, replies: list[tuple[str, str]], method: str = "detect"
) -> tuple[APIStatusError, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        i = len(seen)
        assert i < len(replies), "more requests than scripted replies"
        seen.append(request)
        return answer(replies[i][0], replies[i][1], i)

    client = cls(api_key="opk_test", max_retries=5, _transport=httpx.MockTransport(handler))
    try:
        result = getattr(client, method)("x")
        if hasattr(result, "__await__"):
            result = await result
        raise AssertionError(f"expected an error, got {result!r}")
    except APIStatusError as exc:
        return exc, seen
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()


@pytest.fixture(autouse=True)
def fixed_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: 0)


def check(err: APIStatusError, code: str, request_id: str = "req-0") -> None:
    assert type(err) is getattr(opami_protect, CLASS_NAMES[code])
    assert isinstance(err, ServiceUnavailableError)
    assert err.status == 503
    assert err.code == code
    assert err.request_id == request_id
    assert err.may_have_run is False
    assert err.message == MESSAGES[code]
    assert "The call may have run." not in str(err)
    text = str(err)
    assert text == f"503 {code}: {MESSAGES[code]} (request_id {request_id})"
    assert text.removesuffix(f" (request_id {request_id})").endswith(END)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("code", CODES)
async def test_single_503_is_not_retried(
    cls: Any, code: str, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="opami_protect"):
        err, seen = await call(cls, [(code, MESSAGES[code]), ("unused", "unused")])
    assert len(seen) == 1
    assert clock.sleeps == []
    check(err, code)
    assert err.retry_after == 1
    assert [r for r in caplog.records if r.name.startswith("opami_protect")] == []


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_through_protect(cls: Any, clock: FakeClock) -> None:
    code = "lease_expired"
    err, seen = await call(cls, [(code, MESSAGES[code]), ("unused", "unused")], method="protect")
    assert len(seen) == 1
    assert clock.sleeps == []
    check(err, code)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_after_a_retry(cls: Any, clock: FakeClock) -> None:
    err, seen = await call(
        cls,
        [
            ("service_unavailable", "m-0"),
            ("lease_expired", MESSAGES["lease_expired"]),
            ("unused", "unused"),
        ],
    )
    assert len(seen) == 2
    keys = {r.headers["Idempotency-Key"] for r in seen}
    assert len(keys) == 1
    assert isinstance(err, LeaseExpiredError)
    check(err, "lease_expired", request_id="req-1")


@pytest.mark.parametrize("code", CODES)
def test_retry_delay_is_none(code: str) -> None:
    cls = getattr(opami_protect, CLASS_NAMES[code])
    err = cls(MESSAGES[code], status=503, code=code, request_id="r", retry_after=1)
    assert _retry.retry_delay(err, retries_done=0, max_retries=5) is None
