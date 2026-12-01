"""R-30 (TS-30): DEFAULT_MODEL is the default of `model` and `model` is always sent."""

import inspect
import json
import re
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import AsyncOpamiProtect, OpamiProtect
from opami_protect._config import DEFAULT_MODEL
from opami_protect._core import Retry
from opami_protect._detect import DetectCall
from tests._modes import BODY_PLACEHOLDERS, BODY_REPLACE

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
METHODS = [(c, m) for c in CLIENTS for m in ("detect", "protect")]
ODD_MODELS = ["protect-v2", "protect-v1-beta", "Protect-V1 ", "modèle"]


class Env:
    def __init__(self, cls: Any, body: Any = BODY_PLACEHOLDERS, **kw: Any) -> None:
        self.seen: list[httpx.Request] = []
        self.is_async = cls is AsyncOpamiProtect

        def h(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            return httpx.Response(200, json=body)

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

    def body(self, i: int = 0) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.seen[i].content)
        return loaded


async def sent_body(cls: Any, method: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
    body = BODY_REPLACE if kwargs.get("output") == "replace" else BODY_PLACEHOLDERS
    env = Env(cls, body)
    try:
        await env.run(method, *args, **kwargs)
        assert len(env.seen) == 1
        return env.body()
    finally:
        await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls,method", METHODS)
async def test_default_is_first_key(cls: Any, method: str) -> None:
    body = await sent_body(cls, method, "x")
    assert next(iter(body)) == "model"
    assert body["model"] == "protect-v1"


@pytest.mark.parametrize("cls,method", METHODS)
def test_signature(cls: Any, method: str) -> None:
    p = inspect.signature(getattr(cls, method), eval_str=True).parameters["model"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY
    assert p.annotation is str
    assert p.default == DEFAULT_MODEL == "protect-v1"


@pytest.mark.anyio
@pytest.mark.parametrize("cls,method", METHODS)
@pytest.mark.parametrize("model", ODD_MODELS)
async def test_pass_through(cls: Any, method: str, model: str) -> None:
    body = await sent_body(cls, method, "x", model=model)
    assert body["model"] == model


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"output": None},
        {"output": "detections"},
        {"output": "placeholders"},
        {"output": "replace", "seed": "s", "locale": "en-US"},
    ],
)
async def test_model_in_body_detect(cls: Any, kwargs: dict[str, Any]) -> None:
    body = await sent_body(cls, "detect", "x", **kwargs)
    assert body["model"] == "protect-v1"


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("kwargs", [{}, {"exclude": ["PERSON"]}])
async def test_model_in_body_protect(cls: Any, kwargs: dict[str, Any]) -> None:
    body = await sent_body(cls, "protect", "x", **kwargs)
    assert body["model"] == "protect-v1"


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_model_kept_on_retry(cls: Any, monkeypatch: pytest.MonkeyPatch) -> None:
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
        await env.run("detect", "x", model="protect-v2")
        assert len(env.seen) == 2
        assert env.body(0)["model"] == "protect-v2"
        assert env.body(1)["model"] == "protect-v2"
    finally:
        await env.close()


@pytest.mark.parametrize("cls,method", METHODS)
def test_docstring(cls: Any, method: str) -> None:
    doc = getattr(cls, method).__doc__
    assert doc is not None
    for needle in ("protect-v1", "always sent", "minor release"):
        assert needle in doc
    assert not [m for m in re.findall(r"protect-v\d+", doc) if m != "protect-v1"]
    if method == "protect":
        assert not re.search(r"\w+Error\b", doc)


@pytest.mark.parametrize("cls", CLIENTS)
def test_no_client_level_model(cls: Any) -> None:
    assert "model" not in inspect.signature(cls.__init__).parameters
    assert "DEFAULT_MODEL" not in opami_protect.__all__


@pytest.mark.anyio
@pytest.mark.parametrize("cls,method", METHODS)
async def test_env_var_ignored(cls: Any, method: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_MODEL", "protect-v2")
    body = await sent_body(cls, method, "x")
    assert body["model"] == "protect-v1"
