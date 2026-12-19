"""R-14 (TS-14): ProtectCall and protect() on both clients."""

import inspect
import json
import logging
import re
import uuid
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError, _core
from opami_protect._config import DETECT_PATH
from opami_protect._core import Done, Retry
from opami_protect._detect import DetectCall
from opami_protect._protect import PROTECT_OUTPUT, ProtectCall, Protected, protected_from_result
from opami_protect._results import parse_detect_response
from tests._modes import BODY_PLACEHOLDERS, TEXT_EN

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def pc(text: str = "José lives here", **kw: Any) -> ProtectCall:
    args: dict[str, Any] = {
        "model": "protect-v1",
        "exclude": None,
        "idempotency_key": "k-1",
        "max_retries": 0,
    }
    args.update(kw)
    return ProtectCall(text, **args)


def test_next_request() -> None:
    c = pc()
    spec = c.next_request()
    assert spec.method == "POST" and spec.path == DETECT_PATH
    assert (
        spec.content
        == b'{"model":"protect-v1","text":"Jos\xc3\xa9 lives here","output":"placeholders"}'
    )
    assert spec.headers == {"Idempotency-Key": "k-1"}
    assert c.next_request().content is spec.content
    assert PROTECT_OUTPUT == "placeholders"


def test_exclude_order() -> None:
    body = json.loads(pc(exclude=["PERSON"]).next_request().content)
    assert list(body) == ["model", "text", "exclude", "output"]


def test_on_response_done() -> None:
    resp = httpx.Response(200, json=BODY_PLACEHOLDERS)
    step = pc().on_response(resp)
    expected = protected_from_result(
        parse_detect_response(BODY_PLACEHOLDERS, output="placeholders")
    )
    assert isinstance(step, Done) and isinstance(step.value, Protected)
    assert step.value == expected


def test_retry_and_error_pass_through(monkeypatch: pytest.MonkeyPatch) -> None:
    retry = Retry(0.25)
    monkeypatch.setattr(DetectCall, "on_response", lambda self, r: retry)
    assert pc().on_response(httpx.Response(200)) is retry

    class Sentinel(Exception):
        pass

    err = Sentinel("x")

    def boom(self: Any, exc: Any) -> Any:
        raise err

    monkeypatch.setattr(DetectCall, "on_request_error", boom)
    with pytest.raises(Sentinel) as info:
        pc().on_request_error(httpx.ConnectError("c"))
    assert info.value is err


def test_only_four_methods() -> None:
    names = {n for n in vars(ProtectCall) if not (n.startswith("__") and n.endswith("__"))}
    assert names == {"next_request", "on_response", "on_request_error"}
    assert "__init__" in vars(ProtectCall)


class Env:
    def __init__(self, cls: Any, handler: Any = None, **kw: Any) -> None:
        self.seen: list[httpx.Request] = []
        self.is_async = cls is AsyncOpamiProtect

        def h(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            if handler is not None:
                response: httpx.Response = handler(request)
                return response
            return httpx.Response(200, json=BODY_PLACEHOLDERS)

        self.client = cls(KEY, _transport=httpx.MockTransport(h), **kw)

    async def run(self, method: str, *args: Any, **kwargs: Any) -> Any:
        r = getattr(self.client, method)(*args, **kwargs)
        if self.is_async:
            r = await r
        return r

    async def close(self) -> None:
        if self.is_async:
            await self.client.aclose()
        else:
            self.client.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_protect_basic(cls: Any) -> None:
    env = Env(cls)
    try:
        result = await env.run("protect", TEXT_EN)
        assert len(env.seen) == 1
        req = env.seen[0]
        assert req.method == "POST" and req.url.path == "/v1/detect"
        assert json.loads(req.content) == {
            "model": "protect-v1",
            "text": TEXT_EN,
            "output": "placeholders",
        }
        assert isinstance(result, Protected)
        assert result.text == BODY_PLACEHOLDERS["placeholder_text"]
        assert result.request_id == BODY_PLACEHOLDERS["request_id"]
        d = await env.run("detect", TEXT_EN, output="placeholders")
        assert result.detections == d.detections
        assert result.placeholders == d.placeholders
        assert result.usage == d.usage
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_protect_args_and_keys(cls: Any) -> None:
    env = Env(cls)
    try:
        await env.run("protect", TEXT_EN, exclude=["PERSON"], model="m-2", idempotency_key="k-1")
        body = json.loads(env.seen[0].content)
        assert body == {
            "model": "m-2",
            "text": TEXT_EN,
            "exclude": ["PERSON"],
            "output": "placeholders",
        }
        assert env.seen[0].headers["Idempotency-Key"] == "k-1"
        await env.run("protect", TEXT_EN)
        await env.run("protect", TEXT_EN)
        k1, k2 = (r.headers["Idempotency-Key"] for r in env.seen[1:])
        assert UUID4.fullmatch(k1) and UUID4.fullmatch(k2) and k1 != k2
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    "kw",
    [
        {"output": "placeholders"},
        {"output": "replace"},
        {"output": None},
        {"seed": "s"},
        {"locale": "pt-PT"},
    ],
)
async def test_protect_refuses_extra_args(
    cls: Any, kw: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env(cls)
    calls: list[int] = []

    def fake_key() -> str:
        calls.append(1)
        return "x"

    monkeypatch.setattr(_core, "new_idempotency_key", fake_key)
    try:
        with pytest.raises(TypeError, match=next(iter(kw))):
            await env.run("protect", TEXT_EN, **kw)
        assert env.seen == [] and calls == []
    finally:
        await env.close()


@pytest.mark.anyio
async def test_async_typeerror_before_await() -> None:
    env = Env(AsyncOpamiProtect)
    try:
        with pytest.raises(TypeError):
            env.client.protect(TEXT_EN, output="replace")  # not awaited
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_protect_positional_model(cls: Any) -> None:
    env = Env(cls)
    try:
        with pytest.raises(TypeError):
            await env.run("protect", TEXT_EN, "protect-v1")
        assert env.seen == []
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    "kw",
    [
        {"text": b"x"},
        {"exclude": "PERSON"},
        {"idempotency_key": 1},
        {"text": "a\ud800b"},
        {"idempotency_key": "a\r\nb"},
    ],
)
async def test_validation_matches_detect(cls: Any, kw: dict[str, Any]) -> None:
    env = Env(cls)
    try:
        args = {"text": TEXT_EN, **kw}
        text = args.pop("text")
        with pytest.raises(Exception) as d_err:
            await env.run("detect", text, output="placeholders", **args)
        with pytest.raises(Exception) as p_err:
            await env.run("protect", text, **args)
        assert type(p_err.value) is type(d_err.value)
        assert str(p_err.value) == str(d_err.value)
        assert env.seen == []
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_retry_same_content_and_key(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    orig = DetectCall.on_response
    state = {"n": 0}

    def wrapped(self: DetectCall, response: httpx.Response) -> Any:
        state["n"] += 1
        if state["n"] == 1:
            return Retry(0.0)
        return orig(self, response)

    monkeypatch.setattr(DetectCall, "on_response", wrapped)
    env = Env(cls, max_retries=2)
    if env.is_async:

        async def asleep(seconds: float) -> None:
            return None

        env.client._sleep = asleep
    else:
        env.client._sleep = lambda seconds: None
    try:
        result = await env.run("protect", TEXT_EN)
        assert isinstance(result, Protected)
        assert len(env.seen) == 2
        assert env.seen[0].content == env.seen[1].content
        assert env.seen[0].headers["Idempotency-Key"] == env.seen[1].headers["Idempotency-Key"]
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_missing_placeholders(cls: Any) -> None:
    body = {k: v for k, v in BODY_PLACEHOLDERS.items() if k != "placeholders"}
    env = Env(cls, lambda r: httpx.Response(200, json=body))
    try:
        with pytest.raises(OpamiProtectError) as info:
            await env.run("protect", TEXT_EN)
        assert str(info.value) == "invalid detect response: placeholders"
        assert len(env.seen) == 1
    finally:
        await env.close()


def _boom_500(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500, json={"error": {"code": "internal_error", "message": "boom"}})


def _connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("down", request=request)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("handler", [_boom_500, _connect_error])
async def test_errors_match_detect(cls: Any, handler: Any) -> None:
    env = Env(cls, handler, max_retries=0)
    try:
        with pytest.raises(Exception) as d_err:
            await env.run("detect", TEXT_EN, output="placeholders")
        with pytest.raises(Exception) as p_err:
            await env.run("protect", TEXT_EN)
        assert type(p_err.value) is type(d_err.value)
        assert str(p_err.value) == str(d_err.value)
    finally:
        await env.close()


@pytest.mark.anyio
async def test_sync_async_equal() -> None:
    results = []
    for cls in CLIENTS:
        env = Env(cls)
        try:
            results.append(await env.run("protect", TEXT_EN))
        finally:
            await env.close()
    assert results[0] == results[1]


@pytest.mark.parametrize("cls", CLIENTS)
def test_signature(cls: Any) -> None:
    sig = inspect.signature(cls.protect)
    params = sig.parameters
    assert list(params) == ["self", "text", "model", "exclude", "labels", "idempotency_key"]
    assert params["text"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for name in ("model", "exclude", "labels", "idempotency_key"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["model"].default == "protect-v1"
    assert params["exclude"].default is None
    assert params["idempotency_key"].default is None
    assert sig.return_annotation in (Protected, "Protected")
    assert inspect.iscoroutinefunction(cls.protect) is (cls is AsyncOpamiProtect)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_no_logging(cls: Any, caplog: pytest.LogCaptureFixture) -> None:
    env = Env(cls)
    try:
        with caplog.at_level(logging.DEBUG):
            await env.run("protect", TEXT_EN)
        assert [r for r in caplog.records if r.name.startswith("opami_protect")] == []
    finally:
        await env.close()


def test_uuid_helper_sanity() -> None:
    assert UUID4.fullmatch(str(uuid.uuid4()))
