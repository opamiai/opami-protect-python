"""R-31: OutputMode is public and the replace call is pinned through detect() (TS-31)."""

import ast
import inspect
import json
import typing
from pathlib import Path
from typing import Any

import httpx
import pytest

import opami_protect
from opami_protect import AsyncOpamiProtect, OpamiProtect, Replacement
from opami_protect._results import DetectResult, parse_usage
from tests._modes import BODY_REPLACE, TEXT_PT

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
MODES = ("detections", "placeholders", "replace")
SRC = Path(__file__).resolve().parent.parent / "src" / "opami_protect"


async def call(cls: Any, **kwargs: Any) -> tuple[DetectResult, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=BODY_REPLACE)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        try:
            result = client.detect(TEXT_PT, **kwargs)
        finally:
            client.close()
    else:
        try:
            result = await client.detect(TEXT_PT, **kwargs)
        finally:
            await client.aclose()
    return result, seen


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_replace_request_bytes(cls: Any) -> None:
    _, seen = await call(cls, output="replace", seed="s", locale="en-US")
    assert len(seen) == 1
    expected = (
        '{"model":"protect-v1","text":"\U0001f4de Ana Silva ligou ao Rui.",'
        '"output":"replace","seed":"s","locale":"en-US"}'
    ).encode()
    assert seen[0].content == expected
    assert set(json.loads(seen[0].content)) == {"model", "text", "output", "seed", "locale"}
    assert seen[0].headers.get("Idempotency-Key")


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_replace_result(cls: Any) -> None:
    r, _ = await call(cls, output="replace", seed="s", locale="en-US")
    assert r.replaced_text == "\U0001f4de Maria Lopes ligou ao Hugo."
    assert r.replacements == [
        Replacement(2, 11, "person.name.full", "Maria Lopes"),
        Replacement(21, 24, "person.name.first", "Hugo"),
    ]
    assert r.placeholder_text is None and r.placeholders is None
    assert r.detections
    assert r.usage == parse_usage(BODY_REPLACE["usage"])


@pytest.mark.anyio
async def test_sync_and_async_results_equal() -> None:
    a, _ = await call(OpamiProtect, output="replace", seed="s", locale="en-US")
    b, _ = await call(AsyncOpamiProtect, output="replace", seed="s", locale="en-US")
    assert a == b


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_replace_without_seed_sends_three_keys(cls: Any) -> None:
    _, seen = await call(cls, output="replace")
    assert set(json.loads(seen[0].content)) == {"model", "text", "output"}


def test_output_mode_is_public() -> None:
    assert typing.get_args(opami_protect.OutputMode) == MODES
    assert "OutputMode" in opami_protect.__all__
    assert opami_protect.OutputMode is opami_protect._detect.OutputMode


@pytest.mark.parametrize("cls", CLIENTS)
def test_detect_annotations_resolve(cls: Any) -> None:
    hints = typing.get_type_hints(cls.detect)
    assert "return" in hints
    assert set(typing.get_args(hints["output"])) == {opami_protect.OutputMode, type(None)}
    assert inspect.signature(cls.detect).parameters["output"].default is None


def _mode_literals(path: Path) -> list[int]:
    lines = []
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if not isinstance(node, ast.Subscript):
            continue
        name = node.value
        if not (
            (isinstance(name, ast.Name) and name.id == "Literal")
            or (isinstance(name, ast.Attribute) and name.attr == "Literal")
        ):
            continue
        elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        values = {e.value for e in elts if isinstance(e, ast.Constant)}
        if set(MODES) <= values:
            lines.append(node.lineno)
    return lines


def test_single_output_mode_literal() -> None:
    found = {
        p.relative_to(SRC).as_posix(): lines
        for p in sorted(SRC.rglob("*.py"))
        if (lines := _mode_literals(p))
    }
    extra = [f"{f}:{n}" for f, lines in found.items() for n in lines if f != "_detect.py"]
    assert not extra, "extra OutputMode Literal: " + ", ".join(extra)
    assert len(found.get("_detect.py", [])) == 1
