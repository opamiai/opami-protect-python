"""R-12 through detect() on both clients (TS-12 wiring in DetectCall)."""

import json
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError, Replacement
from opami_protect._results import DetectResult
from tests._modes import BODY_ALL, BODY_PLACEHOLDERS, BODY_REPLACE, TEXT_EN, TEXT_PT

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]


async def call(
    cls: Any, body: dict[str, Any], text: str, **kwargs: Any
) -> tuple[DetectResult, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        try:
            result = client.detect(text, **kwargs)
        finally:
            client.close()
    else:
        try:
            result = await client.detect(text, **kwargs)
        finally:
            await client.aclose()
    return result, seen


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_placeholders(cls: Any) -> None:
    r, seen = await call(cls, BODY_PLACEHOLDERS, TEXT_EN, output="placeholders")
    assert json.loads(seen[0].content)["output"] == "placeholders"
    assert r.placeholder_text == "[PERSON_1] called [PERSON_2]."
    assert r.placeholders is not None and len(r.placeholders) == 2
    assert r.placeholders[0].placeholder == "[PERSON_1]"
    assert r.placeholders[1].text == "Rui Costa"
    assert r.replaced_text is None and r.replacements is None


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_replace(cls: Any) -> None:
    r, seen = await call(cls, BODY_REPLACE, TEXT_PT, output="replace", seed="s")
    assert json.loads(seen[0].content)["output"] == "replace"
    assert r.replacements == [
        Replacement(2, 11, "person.name.full", "Maria Lopes"),
        Replacement(21, 24, "person.name.first", "Hugo"),
    ]
    assert r.replaced_text is not None
    rebuilt = TEXT_PT
    for rep in sorted(r.replacements, key=lambda x: x.start, reverse=True):
        rebuilt = rebuilt[: rep.start] + rep.value + rebuilt[rep.end :]
    assert rebuilt == r.replaced_text
    assert r.placeholder_text is None and r.placeholders is None


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("kwargs", [{}, {"output": "detections"}])
async def test_default_and_detections(cls: Any, kwargs: dict[str, Any]) -> None:
    r, _ = await call(cls, BODY_ALL, TEXT_EN, **kwargs)
    assert r.placeholder_text is None and r.placeholders is None
    assert r.replaced_text is None and r.replacements is None
    assert len(r.detections) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_missing_placeholders_no_retry(cls: Any) -> None:
    body = {k: v for k, v in BODY_PLACEHOLDERS.items() if k != "placeholders"}
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=body)

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    with pytest.raises(OpamiProtectError) as info:
        if cls is OpamiProtect:
            try:
                client.detect(TEXT_EN, output="placeholders")
            finally:
                client.close()
        else:
            try:
                await client.detect(TEXT_EN, output="placeholders")
            finally:
                await client.aclose()
    assert str(info.value) == "invalid detect response: placeholders"
    assert calls == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "text", "kwargs"),
    [
        (BODY_PLACEHOLDERS, TEXT_EN, {"output": "placeholders"}),
        (BODY_REPLACE, TEXT_PT, {"output": "replace", "seed": "s"}),
        (BODY_ALL, TEXT_EN, {}),
    ],
)
async def test_sync_async_equal(body: dict[str, Any], text: str, kwargs: dict[str, Any]) -> None:
    a, _ = await call(OpamiProtect, body, text, **kwargs)
    b, _ = await call(AsyncOpamiProtect, body, text, **kwargs)
    assert a == b
