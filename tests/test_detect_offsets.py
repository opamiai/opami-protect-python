"""R-10 code-point offsets through detect() on both clients (TS-10)."""

import json
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError
from opami_protect._results import DetectResult
from tests._offset_cases import OFFSET_CASES

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
TEXT = "José lives in Faro"

R10_BODY: dict[str, Any] = {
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


def body_for(detections: list[tuple[str, int, int]]) -> dict[str, Any]:
    return {
        "request_id": "r2",
        "model": "protect-v1",
        "detections": [
            {
                "text": t,
                "type": "unknown",
                "start": s,
                "end": e,
                "entity_id": f"unknown#{i}",
            }
            for i, (t, s, e) in enumerate(detections, 1)
        ],
        "usage": {"characters": 1, "cost_eur": "0.00000100"},
    }


async def call(cls: Any, content: bytes, text: str) -> tuple[DetectResult, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=content, headers={"content-type": "application/json"})

    client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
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
    return result, seen


@pytest.mark.anyio
@pytest.mark.parametrize("ensure_ascii", [False, True])
async def test_r10_body_both_encodings(ensure_ascii: bool) -> None:
    content = json.dumps(R10_BODY, ensure_ascii=ensure_ascii).encode("utf-8")
    results = []
    for cls in CLIENTS:
        result, seen = await call(cls, content, TEXT)
        assert json.loads(seen[0].content) == {"model": "protect-v1", "text": TEXT}
        d = result.detections[0]
        assert d.text == "José"
        assert d.type == "person.name.first"
        assert (d.start, d.end) == (0, 4)
        assert d.entity_id == "person.name#1"
        assert TEXT[d.start : d.end] == d.text
        results.append(result)
    assert results[0] == results[1]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("row", OFFSET_CASES, ids=lambda r: ascii(r[0])[:30])
async def test_code_point_table(cls: Any, row: Any) -> None:
    text, _length, detections, _wrong, _unit = row
    content = json.dumps(body_for(detections), ensure_ascii=False).encode("utf-8")
    result, _ = await call(cls, content, text)
    assert len(result.detections) == len(detections)
    for d, (t, s, e) in zip(result.detections, detections, strict=True):
        assert (d.text, d.start, d.end) == (t, s, e)
        assert text[d.start : d.end] == d.text


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_boolean_start_rejected(cls: Any) -> None:
    body = json.loads(json.dumps(R10_BODY))
    body["detections"][0]["start"] = True
    content = json.dumps(body).encode("utf-8")
    with pytest.raises(OpamiProtectError) as exc:
        await call(cls, content, TEXT)
    assert str(exc.value) == "invalid detect response: detections[0].start"
