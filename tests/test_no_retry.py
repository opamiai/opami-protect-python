"""R-22 (TS-22 §2): other errors are never retried, end to end on both clients.

Every row runs through ``detect("x")`` with ``max_retries=5`` (unless it says
otherwise), once with a generated Idempotency-Key and once with a caller key.
``FakeClock`` comes from ``tests/conftest.py``; ``_core._jitter`` is a constant
and expected waits are computed with ``_retry.backoff_delay``.
"""

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    ConflictError,
    IdempotencyKeyReusedError,
    OpamiProtect,
    _core,
    _retry,
)
from opami_protect._errors import MAY_HAVE_RUN_NOTE
from tests._error_table import ERROR_ROWS
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
GENERATED_KEY = "00000000-0000-4000-8000-000000000001"
CALLER_KEY = "k-1"
REUSED_MESSAGE = "This Idempotency-Key was used by a charged or still-running call. Use a new key for a new request."
SENTENCE = (
    "Every other error is raised at once and never retried, whatever the "
    "Idempotency-Key: for example a 400, 401, 402, 403, 404, 409, 413 or 500, "
    "a 429 with another code, or a 503 with another code."
)

OK = {
    "request_id": "r-ok",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}

Reply = Callable[[int], httpx.Response]


def api(
    status: int,
    code: str,
    retry_after: str | None = None,
    message: str | None = None,
) -> Reply:
    """A JSON error answer: message ``m-<i>`` (unless given), request id ``req-<i>``."""

    def reply(i: int) -> httpx.Response:
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        return httpx.Response(
            status,
            json={
                "error": {"code": code, "message": message or f"m-{i}"},
                "request_id": f"req-{i}",
            },
            headers=headers,
        )

    return reply


def html(status: int) -> Reply:
    def reply(i: int) -> httpx.Response:
        return httpx.Response(status, content=b"<html>proxy error</html>")

    return reply


def bare(status: int, headers: dict[str, str] | None = None) -> Reply:
    def reply(i: int) -> httpx.Response:
        return httpx.Response(status, headers=headers or {})

    return reply


@dataclass(frozen=True)
class B:
    """Expected wait ``_retry.backoff_delay(n)``, computed under the patched jitter."""

    n: int


Sleep = B | float


@dataclass(frozen=True)
class Row:
    id: str
    replies: tuple[Reply, ...]
    error: str
    status: int
    code: str | None
    sleeps: tuple[Sleep, ...] = ()
    requests: int = 1
    # True when the body is not the API's JSON: no code, no request id, "HTTP <status>".
    unparsed: bool = False
    message: str | None = None
    retry_after: int | None = None
    max_retries: int = 5
    caller_key: str = CALLER_KEY
    caller_only: bool = False

    @property
    def expected_message(self) -> str:
        if self.unparsed:
            return f"HTTP {self.status}"
        return self.message or f"m-{self.requests - 1}"


def _table_rows() -> list[Row]:
    rows = []
    for status, code, _group, name in ERROR_ROWS:
        if status in (400, 401, 402, 403, 409, 413):
            message = REUSED_MESSAGE if code == "idempotency_key_reused" else None
            rows.append(
                Row(
                    f"table-{status}-{code}",
                    (api(status, code, message=message), api(200, "unused")),
                    name,
                    status,
                    code,
                    message=message,
                )
            )
    return rows


REUSED = api(409, "idempotency_key_reused", message=REUSED_MESSAGE)

ROWS: list[Row] = [
    *_table_rows(),
    Row(
        "409-reused-max-retries-0",
        (REUSED,),
        "IdempotencyKeyReusedError",
        409,
        "idempotency_key_reused",
        message=REUSED_MESSAGE,
        max_retries=0,
    ),
    Row(
        "404-resource_not_found",
        (api(404, "resource_not_found"),),
        "APIStatusError",
        404,
        "resource_not_found",
    ),
    Row("404-html", (html(404),), "APIStatusError", 404, None, unparsed=True),
    Row("409-email_in_use", (api(409, "email_in_use"),), "ConflictError", 409, "email_in_use"),
    Row(
        "409-brand_new_code",
        (api(409, "brand_new_code"),),
        "ConflictError",
        409,
        "brand_new_code",
    ),
    Row("409-html", (html(409),), "ConflictError", 409, None, unparsed=True),
    Row(
        "400-invalid_request-retry-after",
        (api(400, "invalid_request", "1"),),
        "InvalidRequestError",
        400,
        "invalid_request",
        retry_after=1,
    ),
    Row(
        "401-unauthorized-retry-after",
        (api(401, "unauthorized", "1"),),
        "UnauthorizedError",
        401,
        "unauthorized",
        retry_after=1,
    ),
    Row("413-html", (html(413),), "PayloadTooLargeError", 413, None, unparsed=True),
    Row("500-no-body", (bare(500),), "APIStatusError", 500, None, unparsed=True),
    Row(
        "500-brand_new_code", (api(500, "brand_new_code"),), "APIStatusError", 500, "brand_new_code"
    ),
    Row("502-html", (html(502),), "APIStatusError", 502, None, unparsed=True),
    Row("504-html", (html(504),), "APIStatusError", 504, None, unparsed=True),
    Row(
        "418-brand_new_code", (api(418, "brand_new_code"),), "APIStatusError", 418, "brand_new_code"
    ),
    Row(
        "422-brand_new_code", (api(422, "brand_new_code"),), "APIStatusError", 422, "brand_new_code"
    ),
    Row(
        "503-brand_new_code-retry-after",
        (api(503, "brand_new_code", "1"),),
        "ServiceUnavailableError",
        503,
        "brand_new_code",
        retry_after=1,
    ),
    Row("503-html", (html(503),), "ServiceUnavailableError", 503, None, unparsed=True),
    Row(
        "307-location",
        (bare(307, {"Location": "https://elsewhere.example/v1/detect"}),),
        "APIStatusError",
        307,
        None,
        unparsed=True,
    ),
    Row(
        "empty-key-400",
        (api(400, "invalid_request"),),
        "InvalidRequestError",
        400,
        "invalid_request",
        caller_key="",
        caller_only=True,
    ),
    Row(
        "429-then-401",
        (api(429, "rate_limited", "1"), api(401, "unauthorized")),
        "UnauthorizedError",
        401,
        "unauthorized",
        sleeps=(1.0,),
        requests=2,
    ),
    Row(
        "408-then-402",
        (api(408, "request_timeout"), api(402, "insufficient_credit")),
        "InsufficientCreditError",
        402,
        "insufficient_credit",
        sleeps=(B(0),),
        requests=2,
    ),
    Row(
        "503-then-413",
        (api(503, "service_unavailable"), api(413, "text_too_long")),
        "TextTooLongError",
        413,
        "text_too_long",
        sleeps=(B(0),),
        requests=2,
    ),
]
ROW_IDS = [r.id for r in ROWS]
assert len(set(ROW_IDS)) == len(ROW_IDS)


@dataclass
class Outcome:
    requests: list[httpx.Request] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)
    error: APIStatusError | None = None

    def fingerprint(self) -> tuple[Any, ...]:
        assert self.error is not None
        return (
            [(r.method, str(r.url), list(r.headers.items()), r.content) for r in self.requests],
            self.sleeps,
            (type(self.error), str(self.error), self.error.may_have_run),
        )


async def run(
    cls: Any,
    clock: FakeClock,
    replies: list[Reply],
    *,
    max_retries: int | None = 5,
    method: str = "detect",
    call_kw: dict[str, Any] | None = None,
    calls: int = 1,
) -> list[Outcome]:
    """Run ``calls`` calls on one client; the replies are consumed in order."""
    seen: list[httpx.Request] = []
    outcomes: list[Outcome] = []

    def handler(request: httpx.Request) -> httpx.Response:
        i = len(seen)
        assert i < len(replies), "more requests than scripted replies"
        seen.append(request)
        return replies[i](i)

    kw: dict[str, Any] = {"api_key": "opk_test"}
    if max_retries is not None:
        kw["max_retries"] = max_retries
    client = cls(_transport=httpx.MockTransport(handler), **kw)
    try:
        for _ in range(calls):
            out = Outcome()
            first_request, first_sleep = len(seen), len(clock.sleeps)
            try:
                result = getattr(client, method)("x", **(call_kw or {}))
                if inspect.isawaitable(result):
                    result = await result
                raise AssertionError(f"expected an error, got {result!r}")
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
    monkeypatch.setattr(_core, "_jitter", lambda: 0)


def check_error(
    err: APIStatusError | None,
    *,
    cls: type[APIStatusError],
    status: int,
    code: str | None,
    message: str,
    request_id: str | None,
    retry_after: int | None,
) -> None:
    assert err is not None
    assert type(err) is cls
    assert err.status == status
    assert err.code == code
    assert err.message == message
    assert err.request_id == request_id
    assert err.retry_after == retry_after
    assert err.may_have_run is False
    assert MAY_HAVE_RUN_NOTE not in str(err)
    assert err.__cause__ is None
    assert err.__context__ is None


def check_row(row: Row, out: Outcome) -> None:
    assert len(out.requests) == row.requests
    assert out.sleeps == expected_sleeps(row)
    check_error(
        out.error,
        cls=getattr(opami_protect, row.error),
        status=row.status,
        code=row.code,
        message=row.expected_message,
        request_id=None if row.unparsed else f"req-{row.requests - 1}",
        retry_after=row.retry_after,
    )
    if row.code == "idempotency_key_reused":
        assert isinstance(out.error, ConflictError)
    hosts = {r.url.host for r in out.requests}
    assert hosts == {"api-protect.opami.ai"}
    assert {r.url.path for r in out.requests} == {"/v1/detect"}


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", [r for r in ROWS if not r.caller_only], ids=lambda r: r.id)
async def test_row_generated_key(
    cls: Any, row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated = count_generator(monkeypatch)
    [out] = await run(cls, clock, list(row.replies), max_retries=row.max_retries)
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
        max_retries=row.max_retries,
        call_kw={"idempotency_key": row.caller_key},
    )
    check_row(row, out)
    assert generated == []
    assert [r.headers["Idempotency-Key"] for r in out.requests] == [row.caller_key] * row.requests


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_409_reused_with_default_max_retries(
    cls: Any, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    count_generator(monkeypatch)
    [out] = await run(cls, clock, [REUSED, api(200, "unused")], max_retries=None)
    assert len(out.requests) == 1
    assert out.sleeps == []
    check_error(
        out.error,
        cls=IdempotencyKeyReusedError,
        status=409,
        code="idempotency_key_reused",
        message=REUSED_MESSAGE,
        request_id="req-0",
        retry_after=None,
    )
    assert isinstance(out.error, ConflictError)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_307_location_is_never_requested(cls: Any, clock: FakeClock) -> None:
    row = next(r for r in ROWS if r.id == "307-location")
    [out] = await run(cls, clock, list(row.replies))
    assert len(out.requests) == 1
    assert all(r.url.host != "elsewhere.example" for r in out.requests)


PROTECT_ROWS = [
    (400, "invalid_request", "InvalidRequestError"),
    (401, "key_expired", "KeyExpiredError"),
    (402, "insufficient_credit", "InsufficientCreditError"),
    (403, "forbidden", "ForbiddenError"),
    (404, "resource_not_found", "APIStatusError"),
    (409, "idempotency_key_reused", "IdempotencyKeyReusedError"),
    (413, "text_too_long", "TextTooLongError"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("status,code,name", PROTECT_ROWS, ids=[r[1] for r in PROTECT_ROWS])
async def test_protect_raises_after_one_request(
    cls: Any,
    status: int,
    code: str,
    name: str,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    count_generator(monkeypatch)
    [out] = await run(cls, clock, [api(status, code), api(200, "unused")], method="protect")
    assert len(out.requests) == 1
    assert out.sleeps == []
    check_error(
        out.error,
        cls=getattr(opami_protect, name),
        status=status,
        code=code,
        message="m-0",
        request_id="req-0",
        retry_after=None,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_two_calls_in_a_row_share_no_state(
    cls: Any, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated = count_generator(monkeypatch)
    outs = await run(cls, clock, [REUSED, REUSED, api(200, "unused")], calls=2)
    assert generated == [1, 1]
    for i, out in enumerate(outs):
        assert len(out.requests) == 1
        assert out.sleeps == []
        check_error(
            out.error,
            cls=IdempotencyKeyReusedError,
            status=409,
            code="idempotency_key_reused",
            message=REUSED_MESSAGE,
            request_id=f"req-{i}",
            retry_after=None,
        )


def _flat(doc: str | None) -> str:
    assert doc is not None
    return " ".join(doc.split())


@pytest.mark.parametrize("cls", CLIENTS)
def test_max_retries_docstring_ends_with_sentence(cls: Any) -> None:
    assert _flat(cls.__init__.__doc__).endswith(SENTENCE)


def test_max_retries_docstrings_are_identical() -> None:
    sync_doc, async_doc = (_flat(c.__init__.__doc__) for c in CLIENTS)
    assert sync_doc.endswith(SENTENCE)
    assert (
        sync_doc[sync_doc.index("max_retries:") :] == async_doc[async_doc.index("max_retries:") :]
    )


def test_idempotency_key_reused_docstring() -> None:
    doc = _flat(IdempotencyKeyReusedError.__doc__)
    assert "never retried" in doc
    assert "may_have_run" in doc


@pytest.mark.parametrize("text", [SENTENCE, _flat(IdempotencyKeyReusedError.__doc__)])
def test_docstrings_name_no_key_or_url(text: str) -> None:
    for banned in ("opk_", "http", "k-1"):
        assert banned not in text.lower()


@pytest.mark.anyio
@pytest.mark.parametrize("row", ROWS, ids=ROW_IDS)
async def test_sync_and_async_agree(
    row: Row, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    count_generator(monkeypatch)
    kw = {"idempotency_key": row.caller_key} if row.caller_only else None
    seen = []
    for cls in CLIENTS:
        [out] = await run(cls, clock, list(row.replies), max_retries=row.max_retries, call_kw=kw)
        seen.append(out.fingerprint())
    assert seen[0] == seen[1]
