"""R-13 for placeholder and replacement items, through detect() (TS-13, P-26)."""

import copy
import json
from typing import Any

import httpx
import pytest

from opami_protect import (
    AsyncOpamiProtect,
    OpamiProtect,
    OpamiProtectError,
    Placeholder,
    Replacement,
)
from opami_protect._results import DetectResult
from tests._modes import BODY_PLACEHOLDERS, BODY_REPLACE, TEXT_EN, TEXT_PT

KEY = "opk_testkey123456"
CLIENTS = [OpamiProtect, AsyncOpamiProtect]
SECRET = "SECRET-r13-7c1e"

EXPECTED_PLACEHOLDERS = [
    Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "Ana Silva"),
    Placeholder("[PERSON_2]", "person.name#2", "person.name.full", "Rui Costa"),
]
EXPECTED_REPLACEMENTS = [
    Replacement(2, 11, "person.name.full", "Maria Lopes"),
    Replacement(21, 24, "person.name.first", "Hugo"),
]


async def call(cls: Any, body: dict[str, Any], text: str, output: str) -> tuple[DetectResult, int]:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=json.dumps(body, ensure_ascii=False).encode())

    client = cls(KEY, _transport=httpx.MockTransport(handler))
    if cls is OpamiProtect:
        try:
            result = client.detect(text, output=output)
        finally:
            client.close()
    else:
        try:
            result = await client.detect(text, output=output)
        finally:
            await client.aclose()
    return result, calls


def with_placeholder_extras(value: Any = SECRET, **item: Any) -> dict[str, Any]:
    body = copy.deepcopy(BODY_PLACEHOLDERS)
    body["extra_top"] = value
    body["placeholders"][0]["extra_item"] = value
    body["placeholders"][0].update(item)
    return body


def with_replacement_extras(value: Any = SECRET) -> dict[str, Any]:
    body = copy.deepcopy(BODY_REPLACE)
    body["extra_top"] = value
    body["replacements"][0]["extra_item"] = value
    return body


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_placeholders_extras_ignored(cls: Any) -> None:
    plain, _ = await call(cls, BODY_PLACEHOLDERS, TEXT_EN, "placeholders")
    r, calls = await call(cls, with_placeholder_extras(), TEXT_EN, "placeholders")
    assert calls == 1
    assert r.placeholder_text == "[PERSON_1] called [PERSON_2]."
    assert r.placeholders is not None
    assert r.placeholders == EXPECTED_PLACEHOLDERS
    assert r == plain


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_replace_extras_ignored(cls: Any) -> None:
    plain, _ = await call(cls, BODY_REPLACE, TEXT_PT, "replace")
    r, calls = await call(cls, with_replacement_extras(), TEXT_PT, "replace")
    assert calls == 1
    assert r.replaced_text == "\U0001f4de Maria Lopes ligou ao Hugo."
    assert r.replacements is not None
    assert r.replacements == EXPECTED_REPLACEMENTS
    assert r == plain


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_capitalised_key_is_not_the_known_key(cls: Any) -> None:
    body = with_placeholder_extras(**{"Placeholder": "[X_9]"})
    r, calls = await call(cls, body, TEXT_EN, "placeholders")
    assert calls == 1
    assert r.placeholders is not None
    assert r.placeholders[0].placeholder == "[PERSON_1]"


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_error_same_with_and_without_extras(cls: Any) -> None:
    broken = copy.deepcopy(BODY_PLACEHOLDERS)
    broken["placeholders"][0]["type"] = None
    broken_extra = with_placeholder_extras(type=None)

    with pytest.raises(OpamiProtectError) as plain:
        await call(cls, broken, TEXT_EN, "placeholders")
    with pytest.raises(OpamiProtectError) as extra:
        await call(cls, broken_extra, TEXT_EN, "placeholders")
    assert type(extra.value) is type(plain.value)
    assert str(extra.value) == str(plain.value)
    assert SECRET not in str(extra.value)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_extra_value_not_in_repr(cls: Any) -> None:
    for body, text, output, items in [
        (with_placeholder_extras(), TEXT_EN, "placeholders", "placeholders"),
        (with_replacement_extras(), TEXT_PT, "replace", "replacements"),
    ]:
        r, _ = await call(cls, body, text, output)
        objs = [r, *(getattr(r, items) or [])]
        for o in objs:
            assert SECRET not in repr(o)
            assert SECRET not in str(o)


@pytest.mark.anyio
async def test_sync_and_async_equal() -> None:
    for body, text, output in [
        (with_placeholder_extras(), TEXT_EN, "placeholders"),
        (with_replacement_extras(), TEXT_PT, "replace"),
    ]:
        a, _ = await call(OpamiProtect, body, text, output)
        b, _ = await call(AsyncOpamiProtect, body, text, output)
        assert a == b
