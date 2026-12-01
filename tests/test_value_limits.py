"""R-9 / TS-9: value limits belong to the API; the SDK passes values through."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    BadRequestError,
    OpamiProtect,
    OpamiProtectError,
    PayloadTooLargeError,
)

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
REQUEST_ID = "req_test_r9"

# API messages copied verbatim as test data from api/src/detect.rs and
# api/src/error.rs, read on 20 Nov 2026. They are mock answers, not SDK logic.
MSG_EXCLUDE = '"exclude" takes at most 50 entries.'
MSG_SEED = '"seed" must be a string of 1 to 128 UTF-8 bytes.'
MSG_LOCALE = (
    '"locale" must be "auto" or one of en, pt, fr, es, de, it, nl '
    "(a region such as pt-BR is accepted)."
)
MSG_MODEL = "The model is not available. Name one of the published model versions."
MSG_SEED_ONLY = '"seed" and "locale" are only valid with "output": "replace".'
MSG_OUTPUT = '"output" must be "detections", "placeholders" or "replace".'
MSG_TOO_LONG = "The text is too long."

# mypy reports a literal ["health", 1] as list-item, so the call passes a list[object].
MIXED: list[object] = ["health", 1]
EXCLUDE_51 = [f"E{i}" for i in range(51)]

# (id, kwargs, status, code, message)
ROWS: list[tuple[str, dict[str, Any], int, str, str]] = [
    ("exclude-51", {"exclude": EXCLUDE_51}, 400, "invalid_request", MSG_EXCLUDE),
    (
        "exclude-51-duplicates",
        {"exclude": ["PERSON"] * 51},
        400,
        "invalid_request",
        MSG_EXCLUDE,
    ),
    (
        "seed-129-ascii",
        {"output": "replace", "seed": "s" * 129},
        400,
        "invalid_request",
        MSG_SEED,
    ),
    (
        "seed-129-bytes-multibyte",
        {"output": "replace", "seed": "é" * 64 + "a"},
        400,
        "invalid_request",
        MSG_SEED,
    ),
    (
        "locale-xx",
        {"output": "replace", "locale": "xx"},
        400,
        "invalid_request",
        MSG_LOCALE,
    ),
    ("model-unknown", {"model": "protect-v999"}, 400, "unknown_model", MSG_MODEL),
    ("model-empty", {"model": ""}, 400, "unknown_model", MSG_MODEL),
]


SyncFn = Callable[[OpamiProtect], object]
AsyncFn = Callable[[AsyncOpamiProtect], Awaitable[object]]


def kw_calls(text: str, kwargs: dict[str, Any]) -> tuple[SyncFn, AsyncFn]:
    def sync_fn(client: OpamiProtect) -> object:
        return client.detect(text, **kwargs)

    async def async_fn(client: AsyncOpamiProtect) -> object:
        return await client.detect(text, **kwargs)

    return sync_fn, async_fn


def mock(seen: list[httpx.Request], status: int, code: str, message: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            status,
            headers={"Content-Type": "application/json"},
            content=json.dumps(
                {"error": {"code": code, "message": message}, "request_id": REQUEST_ID}
            ).encode(),
        )

    return httpx.MockTransport(handler)


async def call(
    cls: type[OpamiProtect] | type[AsyncOpamiProtect],
    status: int,
    code: str,
    message: str,
    fns: tuple[SyncFn, AsyncFn],
) -> tuple[list[httpx.Request], BaseException | None]:
    seen: list[httpx.Request] = []
    error: BaseException | None = None
    transport = mock(seen, status, code, message)
    try:
        if cls is OpamiProtect:
            with OpamiProtect(KEY, _transport=transport) as client:
                fns[0](client)
        else:
            async with AsyncOpamiProtect(KEY, _transport=transport) as aclient:
                await fns[1](aclient)
    except (OpamiProtectError, TypeError) as exc:
        error = exc
    return seen, error


def check_bad_request(
    seen: list[httpx.Request],
    error: BaseException | None,
    code: str,
    message: str,
    sent: dict[str, Any],
) -> None:
    assert isinstance(error, BadRequestError)
    assert isinstance(error, APIStatusError)
    assert isinstance(error, OpamiProtectError)
    assert error.status == 400
    assert error.code == code
    assert error.message == message
    assert error.request_id == REQUEST_ID
    assert len(seen) == 1
    body = json.loads(seen[0].content)
    assert body == {"model": "protect-v1", "text": "x", **sent}


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("kwargs", "status", "code", "message"), [r[1:] for r in ROWS], ids=[r[0] for r in ROWS]
)
async def test_out_of_limit_value_reaches_api(
    cls: Any, kwargs: dict[str, Any], status: int, code: str, message: str
) -> None:
    seen, error = await call(cls, status, code, message, kw_calls("x", kwargs))
    check_bad_request(seen, error, code, message, kwargs)
    body = json.loads(seen[0].content)
    for key, value in kwargs.items():
        assert body[key] == value


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_seed_without_replace_is_sent(cls: Any) -> None:
    seen, error = await call(
        cls, 400, "invalid_request", MSG_SEED_ONLY, kw_calls("x", {"seed": "x"})
    )
    check_bad_request(seen, error, "invalid_request", MSG_SEED_ONLY, {"seed": "x"})


def bogus_sync(client: OpamiProtect) -> object:
    return client.detect("x", output="bogus")  # type: ignore[arg-type]


async def bogus_async(client: AsyncOpamiProtect) -> object:
    return await client.detect("x", output="bogus")  # type: ignore[arg-type]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_unknown_output_is_sent(cls: Any) -> None:
    seen, error = await call(cls, 400, "invalid_request", MSG_OUTPUT, (bogus_sync, bogus_async))
    check_bad_request(seen, error, "invalid_request", MSG_OUTPUT, {"output": "bogus"})


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_long_text_is_sent_in_full(cls: Any) -> None:
    text = "a" * 20_001
    seen, error = await call(cls, 413, "text_too_long", MSG_TOO_LONG, kw_calls(text, {}))
    assert isinstance(error, PayloadTooLargeError)
    assert error.code == "text_too_long"
    assert error.message == MSG_TOO_LONG
    assert len(seen) == 1
    assert len(json.loads(seen[0].content)["text"]) == 20_001


def str_sync(client: OpamiProtect) -> object:
    return client.detect("x", exclude="health")


async def str_async(client: AsyncOpamiProtect) -> object:
    return await client.detect("x", exclude="health")


def mixed_sync(client: OpamiProtect) -> object:
    return client.detect("x", exclude=MIXED)  # type: ignore[arg-type]


async def mixed_async(client: AsyncOpamiProtect) -> object:
    return await client.detect("x", exclude=MIXED)  # type: ignore[arg-type]


def seed_sync(client: OpamiProtect) -> object:
    return client.detect("x", seed=128)  # type: ignore[arg-type]


async def seed_async(client: AsyncOpamiProtect) -> object:
    return await client.detect("x", seed=128)  # type: ignore[arg-type]


TYPE_CASES = [
    ((str_sync, str_async), "exclude must be a sequence of str"),
    ((mixed_sync, mixed_async), "exclude must be a sequence of str"),
    ((seed_sync, seed_async), "seed must be a str"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("fns", "message"), TYPE_CASES, ids=["exclude-str", "exclude-mixed", "seed-int"]
)
async def test_wrong_python_type_raises_before_request(
    cls: Any, fns: tuple[SyncFn, AsyncFn], message: str
) -> None:
    seen, error = await call(cls, 400, "invalid_request", "unused", fns)
    assert isinstance(error, TypeError)
    assert str(error) == message
    assert seen == []


@pytest.mark.parametrize("doc", [OpamiProtect.detect.__doc__, AsyncOpamiProtect.detect.__doc__])
def test_docstrings_state_the_split(doc: str | None) -> None:
    assert doc is not None
    assert "Python types" in doc
    assert "BadRequestError" in doc
    assert "50" not in doc
    assert "128" not in doc
