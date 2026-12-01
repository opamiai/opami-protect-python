import ast
import json
import uuid
from pathlib import Path
from typing import Any

import h11
import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, _core
from opami_protect._core import Retry
from opami_protect._detect import IDEMPOTENCY_KEY_HEADER, DetectCall, check_idempotency_key

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
OK = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}
TYPE_MSG = "idempotency_key must be a str"
VALUE_MSG = "idempotency_key cannot be sent as an HTTP header: use visible ASCII characters"
KEY1 = "00000000-0000-4000-8000-000000000001"
KEY2 = "00000000-0000-4000-8000-000000000002"


class StrSub(str):
    pass


PASS_VALUES: list[str] = ["k-1", "", "a b", "a\tb", "a\x7f", "a\x01b", "\x1f", "k" * 300]
BAD_ASCII = ["a\r\nX-Evil: 1", "a\x00", "a\x0bb", "a\x0cb", " k", "k ", "\t"]
BAD_TYPES: list[Any] = [b"k", 1, uuid.uuid4()]


def h11_ok(key: str) -> bool:
    try:
        h11.Request(
            method="POST",
            target="/",
            headers=[(b"Host", b"x"), (b"Idempotency-Key", key.encode("ascii"))],
        )
    except h11.LocalProtocolError:
        return False
    return True


class Recorder:
    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return httpx.Response(200, json=OK)

    def keys(self) -> list[str]:
        return [r.headers[IDEMPOTENCY_KEY_HEADER] for r in self.seen]


async def call(cls: Any, rec: Recorder, *args: Any, **kwargs: Any) -> None:
    transport = httpx.MockTransport(rec.handler)
    if cls is OpamiProtect:
        client = cls(KEY, _transport=transport)
        try:
            client.detect(*args, **kwargs)
        finally:
            client.close()
    else:
        client = cls(KEY, _transport=transport)
        try:
            await client.detect(*args, **kwargs)
        finally:
            await client.aclose()


def counting_generator(monkeypatch: pytest.MonkeyPatch, values: list[str]) -> list[int]:
    count = [0]

    def gen() -> str:
        count[0] += 1
        return values[count[0] - 1] if count[0] <= len(values) else str(uuid.uuid4())

    monkeypatch.setattr(_core, "new_idempotency_key", gen)
    return count


# --- check_idempotency_key -------------------------------------------------


def test_none_is_not_given() -> None:
    assert check_idempotency_key(None) is None


@pytest.mark.parametrize("value", [*PASS_VALUES, StrSub("sub")])
def test_pass_through_same_object(value: str) -> None:
    assert check_idempotency_key(value) is value
    assert h11_ok(value)


@pytest.mark.parametrize("value", BAD_TYPES)
def test_type_errors(value: Any) -> None:
    with pytest.raises(TypeError) as info:
        check_idempotency_key(value)
    assert str(info.value) == TYPE_MSG


@pytest.mark.parametrize("value", ["é", *BAD_ASCII])
def test_value_errors(value: str) -> None:
    with pytest.raises(ValueError) as info:
        check_idempotency_key(value)
    assert str(info.value) == VALUE_MSG
    if value.isascii():
        assert not h11_ok(value)
    else:
        assert not value.isascii()
        with pytest.raises(UnicodeEncodeError):
            httpx.Client().build_request("POST", "http://x", headers={"Idempotency-Key": value})


@pytest.mark.parametrize("b", range(0x80))
def test_whole_ascii_agrees_with_h11(b: int) -> None:
    c = chr(b)
    for key in (c + "a", "a" + c + "b", "a" + c, c):
        if h11_ok(key):
            assert check_idempotency_key(key) is key
        else:
            with pytest.raises(ValueError) as info:
                check_idempotency_key(key)
            assert str(info.value) == VALUE_MSG


def test_error_does_not_leak_key() -> None:
    with pytest.raises(ValueError) as info:
        check_idempotency_key("SECRET-9f2c\n")
    err = info.value
    assert "SECRET-9f2c" not in str(err)
    assert "SECRET-9f2c" not in repr(err)
    assert err.__cause__ is None and err.__context__ is None


# --- DetectCall ---------------------------------------------------------------


def test_call_generates_once(monkeypatch: pytest.MonkeyPatch) -> None:
    count = counting_generator(monkeypatch, [KEY1])
    dc = DetectCall("x", model="protect-v1", idempotency_key=None)
    assert count[0] == 1
    specs = [dc.next_request() for _ in range(3)]
    assert count[0] == 1
    assert all(s.headers == {"Idempotency-Key": KEY1} for s in specs)


def test_call_caller_key_never_generates(monkeypatch: pytest.MonkeyPatch) -> None:
    count = counting_generator(monkeypatch, [KEY1])
    dc = DetectCall("x", model="protect-v1", idempotency_key="k-1")
    assert dc.next_request().headers == {"Idempotency-Key": "k-1"}
    assert count[0] == 0


def test_call_bad_argument_raises_before_generating(monkeypatch: pytest.MonkeyPatch) -> None:
    count = counting_generator(monkeypatch, [KEY1])
    with pytest.raises(ValueError):
        DetectCall("x", model="protect-v1", idempotency_key=" k")
    with pytest.raises(TypeError):
        DetectCall("x", model="protect-v1", idempotency_key=1)
    assert count[0] == 0


# --- through detect() ---------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_caller_key_header(cls: Any) -> None:
    rec = Recorder()
    await call(cls, rec, "x", idempotency_key="k-1")
    (request,) = rec.seen
    assert request.headers.get_list("idempotency-key") == ["k-1"]
    assert (b"Idempotency-Key", b"k-1") in request.headers.raw
    assert "idempotency_key" not in json.loads(request.content)
    assert b"k-1" not in request.content


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_generated_key_is_uuid4(cls: Any) -> None:
    rec = Recorder()
    await call(cls, rec, "x")
    (request,) = rec.seen
    values = request.headers.get_list("idempotency-key")
    assert len(values) == 1
    v = values[0]
    assert uuid.UUID(v).version == 4
    assert str(uuid.UUID(v)) == v


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_new_call_new_key(cls: Any) -> None:
    rec = Recorder()
    await call(cls, rec, "x")
    await call(cls, rec, "x")
    a, b = rec.keys()
    assert a != b


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_generator_order(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    counting_generator(monkeypatch, [KEY1, KEY2])
    rec = Recorder()
    await call(cls, rec, "x")
    await call(cls, rec, "x")
    assert rec.keys() == [KEY1, KEY2]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("caller_key", [None, "k-1"])
async def test_forced_retry_same_key(
    cls: Any, caller_key: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    count = counting_generator(monkeypatch, [KEY1])
    original = DetectCall.on_response
    seen = [0]

    def wrapped(self: DetectCall, response: httpx.Response) -> Any:
        seen[0] += 1
        if seen[0] <= 2:
            return Retry(0.0)
        return original(self, response)

    monkeypatch.setattr(DetectCall, "on_response", wrapped)

    async def fake_async_sleep(seconds: float) -> None:
        return None

    if cls is AsyncOpamiProtect:
        monkeypatch.setattr(cls, "_sleep", lambda self, s: fake_async_sleep(s))
    else:
        monkeypatch.setattr(cls, "_sleep", lambda self, s: None)
    rec = Recorder()
    kwargs: dict[str, Any] = {} if caller_key is None else {"idempotency_key": caller_key}
    await call(cls, rec, "x", **kwargs)
    assert len(rec.seen) == 3
    expected = KEY1 if caller_key is None else caller_key
    assert rec.keys() == [expected] * 3
    assert count[0] == (1 if caller_key is None else 0)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("bad", [*BAD_TYPES, "é", *BAD_ASCII])
async def test_bad_key_raises_before_io(
    cls: Any, bad: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    count = counting_generator(monkeypatch, [KEY1])
    rec = Recorder()
    expected = TypeError if not isinstance(bad, str) else ValueError
    with pytest.raises(expected):
        await call(cls, rec, "x", idempotency_key=bad)
    assert rec.seen == []
    assert count[0] == 0


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_body_error_wins_over_bad_key(cls: Any) -> None:
    rec = Recorder()
    with pytest.raises(TypeError, match="text must be a str"):
        await call(cls, rec, 1, idempotency_key=" k")
    assert rec.seen == []


def test_fixed_headers_have_no_idempotency_key() -> None:
    rec = Recorder()
    client = OpamiProtect(KEY, _transport=httpx.MockTransport(rec.handler))
    try:
        names = {k.lower() for k in client._client.headers}
    finally:
        client.close()
    assert "idempotency-key" not in names


def test_uuid4_called_only_in_core() -> None:
    root = Path(__file__).resolve().parent.parent / "src" / "opami_protect"
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                inside_core = path.name == "_core.py" and fn.name == "new_idempotency_key"
                for node in ast.walk(fn):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "uuid4"
                        and not inside_core
                    ):
                        offenders.append(f"{path.name}:{node.lineno}")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "uuid4"
                and path.name != "_core.py"
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert sorted(set(offenders)) == []
