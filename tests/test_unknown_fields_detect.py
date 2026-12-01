"""R-13 through detect() on both clients: unknown response fields are ignored."""

import copy
import json
from decimal import Decimal
from typing import Any

import httpx
import pytest

from opami_protect import (
    AsyncOpamiProtect,
    Detection,
    OpamiProtect,
    OpamiProtectError,
    Usage,
)
from opami_protect._results import DetectResult

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
TEXT = "José lives in Faro"
SECRET = "SECRET-r13-7c1e"

BASE: dict[str, Any] = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [
        {
            "text": "José",
            "type": "person.name.first",
            "start": 0,
            "end": 4,
            "entity_id": "person.name#1",
        }
    ],
    "usage": {"characters": 18, "cost_eur": "0.00001800"},
}

R13_BODY: dict[str, Any] = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [
        {
            "text": "José",
            "type": "person.name.first",
            "start": 0,
            "end": 4,
            "entity_id": "person.name#1",
            "confidence": 0.97,
        }
    ],
    "usage": {"characters": 18, "cost_eur": "0.00001800"},
    "warnings": ["new"],
}

TEXT2 = "José lives in Faro"
TWO: dict[str, Any] = {
    "request_id": "r2",
    "model": "protect-v1",
    "detections": [
        {
            "text": "José",
            "type": "person.name.first",
            "start": 0,
            "end": 4,
            "entity_id": "person.name#1",
        },
        {
            "text": "Faro",
            "type": "location.city",
            "start": 14,
            "end": 18,
            "entity_id": "location.city#1",
        },
    ],
    "usage": {"characters": 18, "cost_eur": "0.00001800"},
}


def with_extras(body: dict[str, Any], value: Any = "x") -> dict[str, Any]:
    out = copy.deepcopy(body)
    out["top_extra"] = value
    for i, d in enumerate(out["detections"]):
        d[f"extra_{i}"] = value
    out["usage"]["usage_extra"] = value
    return out


async def call(cls: Any, body: dict[str, Any], text: str = TEXT) -> tuple[DetectResult, int]:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            content=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        try:
            result = client.detect(text)
        finally:
            client.close()
    else:
        try:
            result = await client.detect(text)
        finally:
            await client.aclose()
    return result, calls


async def error_for(cls: Any, body: dict[str, Any]) -> tuple[OpamiProtectError, int]:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            content=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    try:
        if cls is OpamiProtect:
            with pytest.raises(OpamiProtectError) as info:
                client.detect(TEXT)
        else:
            with pytest.raises(OpamiProtectError) as info:
                await client.detect(TEXT)
    finally:
        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()
    return info.value, calls


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_r13_body_equals_base(cls: Any) -> None:
    result, calls = await call(cls, R13_BODY)
    base, _ = await call(cls, BASE)
    assert calls == 1
    assert result == base
    assert result.request_id == "r1"
    assert result.model == "protect-v1"
    assert result.detections == [
        Detection(
            text="José",
            type="person.name.first",
            start=0,
            end=4,
            entity_id="person.name#1",
        )
    ]
    assert result.usage == Usage(characters=18, cost_eur=Decimal("0.00001800"))
    for d in result.detections:
        assert TEXT[d.start : d.end] == d.text


@pytest.mark.anyio
async def test_sync_and_async_equal() -> None:
    sync, _ = await call(OpamiProtect, R13_BODY)
    asynch, _ = await call(AsyncOpamiProtect, R13_BODY)
    assert sync == asynch


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_extras_at_all_levels(cls: Any) -> None:
    extras = with_extras(TWO)
    extras["detections"][1]["other_key"] = {"nested": [1, 2]}
    result, calls = await call(cls, extras, TEXT2)
    plain, _ = await call(cls, TWO, TEXT2)
    assert calls == 1
    assert result == plain
    assert [d.text for d in result.detections] == ["José", "Faro"]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_keys_are_case_sensitive(cls: Any) -> None:
    body = copy.deepcopy(BASE)
    body["detections"][0]["Start"] = 99
    result, _ = await call(cls, body)
    assert result.detections[0].start == 0


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_extras_do_not_mask_errors(cls: Any) -> None:
    broken = copy.deepcopy(BASE)
    broken["detections"][0]["start"] = True
    with_extra = with_extras(broken)
    plain_err, plain_calls = await error_for(cls, broken)
    extra_err, extra_calls = await error_for(cls, with_extra)
    assert plain_calls == 1 and extra_calls == 1
    assert type(extra_err) is type(plain_err)
    assert str(extra_err) == str(plain_err)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_extra_values_never_leak(cls: Any) -> None:
    body = with_extras(BASE, SECRET)
    result, _ = await call(cls, body)
    objs: list[Any] = [result, result.usage, *result.detections]
    for obj in objs:
        assert SECRET not in repr(obj)
        assert SECRET not in str(obj)
    assert not hasattr(result, "warnings")
    assert not hasattr(result.detections[0], "confidence")
