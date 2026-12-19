"""R-21 (TS-21 §2): 408 and 503 retries reuse the Idempotency-Key, through detect().

Every non-transport row of TS-21's error-case table runs on both clients, once with
a generated key and once with ``idempotency_key="k-1"``. ``FakeClock`` comes from
``tests/conftest.py``; ``_core._jitter`` is a constant and expected waits are
computed with ``_retry.backoff_delay``.
"""

import ast
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    ConflictError,
    IdempotencyKeyReusedError,
    ModelBusyError,
    ModelUnavailableError,
    OpamiProtect,
    RequestTimeoutError,
    ServiceUnavailableError,
    _core,
    _retry,
)
from opami_protect._detect import DetectCall
from opami_protect._errors import MAY_HAVE_RUN_NOTE
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
GENERATED_KEY = "6f1c2b9e-4d1a-4c2e-9b8f-0a1b2c3d4e5f"
CALLER_KEY = "k-1"
JITTER = 0.3
TESTS_DIR = Path(__file__).resolve().parent

OK = {
    "request_id": "r-ok",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}

Reply = Callable[[int], httpx.Response]


def api(status: int, code: str, retry_after: str | None = None) -> Reply:
    """A JSON error answer: message ``m-<i>`` and request id ``req-<i>``."""

    def reply(i: int) -> httpx.Response:
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        return httpx.Response(
            status,
            json={"error": {"code": code, "message": f"m-{i}"}, "request_id": f"req-{i}"},
            headers=headers,
        )

    return reply


def html(status: int) -> Reply:
    def reply(i: int) -> httpx.Response:
        return httpx.Response(status, content=b"<html>proxy error</html>")

    return reply


def ok(i: int) -> httpx.Response:
    return httpx.Response(200, json=OK)


R408 = api(408, "request_timeout")
SVC = api(503, "service_unavailable")
ACU = api(503, "access_check_unavailable")
REUSED = api(409, "idempotency_key_reused")


@dataclass(frozen=True)
class B:
    """Expected wait ``_retry.backoff_delay(n)``, computed under the patched jitter."""

    n: int


Sleep = B | float


@dataclass(frozen=True)
class Row:
    id: str
    replies: tuple[Reply, ...]
    sleeps: tuple[Sleep, ...]
    requests: int
    error: type[APIStatusError] | None = None
    # Index of the answer the raised error was built from (its request_id is req-<i>).
    source: int | None = None
    status: int | None = None
    code: str | None = None
    html: bool = False
    may_have_run: bool = False
    # Index of the 409 chained as __cause__, or None.
    cause: int | None = None
    retry_after: int | None = None
    max_retries: int | None = None


ROWS = [
    Row("408-200", (R408, ok), (B(0),), 2),
    Row("503-service_unavailable-200", (SVC, ok), (B(0),), 2),
    Row("503-access_check_unavailable-200", (ACU, ok), (B(0),), 2),
    Row("408-503-200", (R408, SVC, ok), (B(0), B(1)), 3),
    Row(
        "408-408-408",
        (R408, R408, R408, ok),
        (B(0), B(1)),
        3,
        RequestTimeoutError,
        source=2,
        status=408,
        code="request_timeout",
    ),
    Row("408-html-200", (html(408), ok), (B(0),), 2),
    Row("503-retry-after-30-200", (api(503, "service_unavailable", "30"), ok), (B(0),), 2),
    Row("429-408-200", (api(429, "rate_limited", "2"), R408, ok), (2.0, B(1)), 3),
    Row(
        "408-max-retries-0",
        (R408, ok),
        (),
        1,
        RequestTimeoutError,
        source=0,
        status=408,
        code="request_timeout",
        max_retries=0,
    ),
    Row(
        "408-408-max-retries-1",
        (R408, R408, ok),
        (B(0),),
        2,
        RequestTimeoutError,
        source=1,
        status=408,
        code="request_timeout",
        max_retries=1,
    ),
    Row(
        "503-model_unavailable",
        (api(503, "model_unavailable"), ok),
        (),
        1,
        ModelUnavailableError,
        source=0,
        status=503,
        code="model_unavailable",
        may_have_run=True,
    ),
    Row(
        "503-model_unavailable-max-retries-5",
        (api(503, "model_unavailable"), ok),
        (),
        1,
        ModelUnavailableError,
        source=0,
        status=503,
        code="model_unavailable",
        may_have_run=True,
        max_retries=5,
    ),
    Row(
        "503-unknown-code",
        (api(503, "brand_new_code"), ok),
        (),
        1,
        ServiceUnavailableError,
        source=0,
        status=503,
        code="brand_new_code",
    ),
    Row(
        "503-html",
        (html(503), ok),
        (),
        1,
        ServiceUnavailableError,
        source=0,
        status=503,
        html=True,
    ),
    Row(
        "408-409",
        (R408, REUSED),
        (B(0),),
        2,
        RequestTimeoutError,
        source=0,
        status=408,
        code="request_timeout",
        may_have_run=True,
        cause=1,
    ),
    Row(
        "503-service_unavailable-409",
        (SVC, REUSED),
        (B(0),),
        2,
        ServiceUnavailableError,
        source=0,
        status=503,
        code="service_unavailable",
        may_have_run=True,
        cause=1,
    ),
    Row(
        "408-408-409",
        (R408, R408, REUSED),
        (B(0), B(1)),
        3,
        RequestTimeoutError,
        source=1,
        status=408,
        code="request_timeout",
        may_have_run=True,
        cause=2,
    ),
    Row(
        "429-model_busy-409",
        (api(429, "model_busy", "1"), REUSED),
        (1.0,),
        2,
        ModelBusyError,
        source=0,
        status=429,
        code="model_busy",
        may_have_run=True,
        cause=1,
        retry_after=1,
    ),
    Row(
        "408-409-other-code",
        (R408, api(409, "some_other_conflict"), ok),
        (B(0),),
        2,
        ConflictError,
        source=1,
        status=409,
        code="some_other_conflict",
    ),
    Row(
        "409-first-attempt",
        (REUSED, ok),
        (),
        1,
        IdempotencyKeyReusedError,
        source=0,
        status=409,
        code="idempotency_key_reused",
    ),
]
ROW_IDS = [r.id for r in ROWS]


@dataclass
class Outcome:
    requests: list[httpx.Request] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)
    result: Any = None
    error: APIStatusError | None = None

    def fingerprint(self) -> tuple[Any, ...]:
        err = (
            None
            if self.error is None
            else (type(self.error), str(self.error), self.error.may_have_run)
        )
        return (len(self.requests), self.sleeps, self.result, err)


async def run(
    cls: Any,
    clock: FakeClock,
    replies: list[Reply],
    *,
    client_kw: dict[str, Any] | None = None,
    detect_kw: dict[str, Any] | None = None,
    calls: int = 1,
) -> list[Outcome]:
    """Run ``calls`` detect() calls on one client; the replies are consumed in order."""
    seen: list[httpx.Request] = []
    outcomes: list[Outcome] = []

    def handler(request: httpx.Request) -> httpx.Response:
        i = len(seen)
        assert i < len(replies), "more requests than scripted replies"
        seen.append(request)
        return replies[i](i)

    kw: dict[str, Any] = {"api_key": "opk_test", **(client_kw or {})}
    client = cls(_transport=httpx.MockTransport(handler), **kw)
    try:
        for _ in range(calls):
            out = Outcome()
            first_request, first_sleep = len(seen), len(clock.sleeps)
            try:
                result = client.detect("x", **(detect_kw or {}))
                if inspect.isawaitable(result):
                    result = await result
                out.result = result
            except APIStatusError as exc:
                out.error = exc
            out.requests = seen[first_request:]
            out.sleeps = clock.sleeps[first_sleep:]
            outcomes.append(out)
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()
    return outcomes


def expected_sleeps(row: Row) -> list[float]:
    return [_retry.backoff_delay(s.n) if isinstance(s, B) else s for s in row.sleeps]


def count_generator(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    generated: list[int] = []

    def gen() -> str:
        generated.append(1)
        return GENERATED_KEY

    monkeypatch.setattr(_core, "new_idempotency_key", gen)
    return generated


@pytest.fixture(autouse=True)
def fixed_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: JITTER)


def check_row(row: Row, out: Outcome) -> None:
    assert len(out.requests) == row.requests
    assert out.sleeps == expected_sleeps(row)
    assert len({r.content for r in out.requests}) == 1

    if row.error is None:
        assert out.error is None
        assert out.result is not None
        return

    err = out.error
    assert err is not None
    assert type(err) is row.error
    assert err.status == row.status
    assert err.code == (None if row.html else row.code)
    assert err.retry_after == row.retry_after
    if row.html:
        assert err.request_id is None
        assert err.message == f"HTTP {row.status}"
    else:
        assert err.request_id == f"req-{row.source}"
        # The API's message, unchanged: the note is only in str(err).
        assert err.message == f"m-{row.source}"
    assert err.may_have_run is row.may_have_run
    text = str(err)
    assert text.endswith(MAY_HAVE_RUN_NOTE) is row.may_have_run
    assert text.count(MAY_HAVE_RUN_NOTE) == (1 if row.may_have_run else 0)
    assert MAY_HAVE_RUN_NOTE not in err.message
    if row.cause is None:
        assert err.__cause__ is None
    else:
        cause = err.__cause__
        assert type(cause) is IdempotencyKeyReusedError
        assert cause.request_id == f"req-{row.cause}"
        assert cause.may_have_run is False
    assert err.__context__ is None


def client_kw(row: Row) -> dict[str, Any]:
    return {} if row.max_retries is None else {"max_retries": row.max_retries}


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_row_generated_key(
    cls: Any, row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated = count_generator(monkeypatch)
    [out] = await run(cls, clock, list(row.replies), client_kw=client_kw(row))
    check_row(row, out)
    assert generated == [1]
    assert [r.headers["Idempotency-Key"] for r in out.requests] == [GENERATED_KEY] * row.requests


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_row_caller_key(
    cls: Any, row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated = count_generator(monkeypatch)
    [out] = await run(
        cls,
        clock,
        list(row.replies),
        client_kw=client_kw(row),
        detect_kw={"idempotency_key": CALLER_KEY},
    )
    check_row(row, out)
    assert generated == []
    assert [r.headers["Idempotency-Key"] for r in out.requests] == [CALLER_KEY] * row.requests


@pytest.mark.anyio
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_sync_and_async_agree(
    row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    count_generator(monkeypatch)
    seen = []
    for cls in CLIENTS:
        [out] = await run(cls, clock, list(row.replies), client_kw=client_kw(row))
        seen.append(out.fingerprint())
    assert seen[0] == seen[1]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_success_matches_plain_call(cls: Any, clock: FakeClock) -> None:
    [retried] = await run(cls, clock, [R408, SVC, ok])
    [plain] = await run(cls, clock, [ok])
    assert retried.error is None
    assert retried.result == plain.result


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_no_state_shared_between_calls(
    cls: Any, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 409 on the first attempt of a new detect() after a retried one is raised as is."""
    generated = count_generator(monkeypatch)
    first, second = await run(cls, clock, [R408, ok, REUSED], calls=2)
    assert first.error is None
    assert len(first.requests) == 2
    assert first.sleeps == [_retry.backoff_delay(0)]
    err = second.error
    assert type(err) is IdempotencyKeyReusedError
    assert err.request_id == "req-2"
    assert err.may_have_run is False
    assert not str(err).endswith(MAY_HAVE_RUN_NOTE)
    assert err.__cause__ is None
    assert len(second.requests) == 1
    assert second.sleeps == []
    assert generated == [1, 1]


def test_new_call_starts_clean() -> None:
    call = DetectCall("x", model="protect-v1", max_retries=2)
    assert call._previous_error is None
    assert call._retries_done == 0


# max_retries docstring (TS-20 text, then TS-21's sentence, the same in both clients).

TS20_TEXT = (
    "Extra attempts after an error that is safe to retry, such as a 429. Default 2 "
    "(3 attempts in all); 0 turns retries off. A 429 waits for the ``Retry-After`` "
    "seconds the API sends (at most 60; a longer wait raises at once), otherwise 0.5, "
    "1, 2 s and so on with jitter, up to 8 s."
)
TS21_TEXT = (
    "A 408, or a 503 `service_unavailable` or `access_check_unavailable`, is retried "
    "with the same 0.5, 1, 2 s backoff, and every attempt sends the same "
    "Idempotency-Key. A 503 `model_unavailable`, a connection dropped after the "
    "request was sent, and a read or write timeout are not retried: the error is "
    "raised at once; `may_have_run` is True when the request may have reached the "
    'API, and then `str(err)` ends with "The call may have run." A refused '
    "connection, a failed TLS handshake, a connect timeout or a pool timeout "
    "(nothing was sent) is retried the same way, up to `max_retries` times, with the "
    "same key; if the last attempt still fails, the error is raised with "
    "`may_have_run` False."
)


def max_retries_doc(cls: Any) -> str:
    doc = cls.__init__.__doc__
    assert isinstance(doc, str)
    return doc[doc.index("max_retries:") :]


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("cls", CLIENTS)
def test_max_retries_docstring(cls: Any) -> None:
    doc = max_retries_doc(cls)
    assert TS20_TEXT + " " + TS21_TEXT in flat(doc)
    assert '`str(err)` ends with "The call may have run."' in doc
    flat_doc = flat(doc)
    assert "a connect timeout" in flat_doc
    for phrase in (
        "a read or write timeout",
        "a connection dropped after the request was sent",
        "a pool timeout",
        "a failed TLS handshake",
    ):
        assert phrase in flat_doc
    assert "a dropped connection and a timeout" not in flat_doc
    assert "its message ends with" not in doc
    assert "set to True" not in doc


def test_detect_module_text_matches_rules() -> None:
    import opami_protect._detect as detect_module

    assert detect_module.__doc__ is not None
    assert "randomness" not in detect_module.__doc__
    assert "UUID4" in detect_module.__doc__
    source = Path(detect_module.__file__ or "").read_text()
    assert "key used up" not in source
    assert "deferred to a later minor release" in source


def test_max_retries_docstring_same_in_both() -> None:
    sync_doc, async_doc = (flat(max_retries_doc(cls)) for cls in CLIENTS)
    assert sync_doc == async_doc


def test_fake_clock_defined_only_in_conftest() -> None:
    owners = []
    for path in sorted(TESTS_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "FakeClock":
                owners.append(path.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "clock":
                owners.append(path.name)
    assert owners == ["conftest.py", "conftest.py"]
