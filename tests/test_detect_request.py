import ast
import inspect
import itertools
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect
from opami_protect._detect import DetectCall

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
OK = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
    "replaced_text": "x",
    "replacements": [],
}
OPTIONAL: dict[str, Any] = {
    "exclude": ["PERSON", "EMAIL"],
    "output": "replace",
    "seed": "s",
    "locale": "en-US",
}


async def run(cls: Any, *args: Any, **kwargs: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK)

    if cls is OpamiProtect:
        client = cls(KEY, _transport=httpx.MockTransport(handler))
        try:
            client.detect(*args, **kwargs)
        finally:
            client.close()
    else:
        client = cls(KEY, _transport=httpx.MockTransport(handler))
        try:
            await client.detect(*args, **kwargs)
        finally:
            await client.aclose()
    return seen


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_minimal_body(cls: Any) -> None:
    (request,) = await run(cls, "José lives here")
    assert request.content == b'{"model":"protect-v1","text":"Jos\xc3\xa9 lives here"}'
    assert json.loads(request.content) == {"model": "protect-v1", "text": "José lives here"}


COMBOS = [c for n in range(5) for c in itertools.combinations(OPTIONAL, n)]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("keys", COMBOS)
async def test_optional_combinations(cls: Any, keys: tuple[str, ...]) -> None:
    kwargs = {k: OPTIONAL[k] for k in keys}
    (request,) = await run(cls, "x", **kwargs)
    body = json.loads(request.content)
    assert set(body) == {"model", "text", *keys}
    for k in keys:
        assert body[k] == OPTIONAL[k]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_idempotency_key_not_in_body(cls: Any) -> None:
    (request,) = await run(cls, "x", idempotency_key="k-123")
    assert "idempotency_key" not in json.loads(request.content)
    assert b"k-123" not in request.content


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("args", "kwargs", "exc"),
    [
        (("x",), {"exclude": "PERSON"}, TypeError),
        ((5,), {}, TypeError),
        (("a\ud800b",), {}, ValueError),
    ],
)
async def test_bad_arguments_never_reach_handler(
    cls: Any, args: tuple[Any, ...], kwargs: dict[str, Any], exc: type[Exception]
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=OK)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    with pytest.raises(exc):
        result = client.detect(*args, **kwargs)
        if inspect.isawaitable(result):
            await result
    assert calls == []
    if cls is AsyncOpamiProtect:
        await client.aclose()
    else:
        client.close()


def test_same_bytes_object_each_attempt() -> None:
    call = DetectCall("x", model="protect-v1", max_retries=2)
    assert call.next_request().content is call.next_request().content


@pytest.mark.parametrize("cls", CLIENTS)
def test_signature(cls: Any) -> None:
    params = list(inspect.signature(cls.detect).parameters.values())
    assert [p.name for p in params] == [
        "self",
        "text",
        "model",
        "exclude",
        "output",
        "seed",
        "locale",
        "labels",
        "idempotency_key",
    ]
    assert params[1].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for p in params[2:]:
        assert p.kind is inspect.Parameter.KEYWORD_ONLY
    assert params[2].default == "protect-v1"
    for p in params[3:]:
        assert p.default is None


@pytest.mark.parametrize("cls", CLIENTS)
def test_model_is_keyword_only(cls: Any) -> None:
    client = cls(KEY, _transport=None)
    with pytest.raises(TypeError):
        client.detect("x", "protect-v1")


def test_json_dumps_only_in_encode_json() -> None:
    root = Path(__file__).parent.parent / "src" / "opami_protect"
    offenders = []
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("dumps", "dump")
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "json"
                ):
                    offenders.append((path.name, node.lineno))
    src = (root / "_detect.py").read_text()
    tree = ast.parse(src)
    encode = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "encode_json"
    )
    allowed = {("_detect.py", n.lineno) for n in ast.walk(encode) if isinstance(n, ast.Call)}
    # Session.to_json() (TS-42 §6) builds the stored state locally; it is never sent.
    session_tree = ast.parse((root / "_session.py").read_text())
    dump_state = next(
        n for n in session_tree.body if isinstance(n, ast.FunctionDef) and n.name == "_dump_state"
    )
    allowed |= {("_session.py", n.lineno) for n in ast.walk(dump_state) if isinstance(n, ast.Call)}
    assert [o for o in offenders if o not in allowed] == []
