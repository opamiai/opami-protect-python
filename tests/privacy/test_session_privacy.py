"""R-23 for sessions (TS-42 §5, §8): repr, errors and logs never show text, spellings or labels."""

from __future__ import annotations

import inspect
import logging
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, OpamiProtectError, _core
from tests._fake_detect import Entry, FakeDetect, error_response
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
NAME = "Zyxwq Sentinelova"
OTHER = "Qwvut Privatsky"
NEW = "Newperson Hiddenova"
WORD = "confidentialword"
ENTRIES = [Entry(NAME), Entry(OTHER), Entry(NEW)]


def text_of(n: int) -> str:
    return (f"{WORD} " * (n // len(WORD) + 1))[:n]


async def maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def secrets(*labels: str) -> list[str]:
    return [NAME, OTHER, NEW, WORD, "Zyxwq", "Sentinelova", "Qwvut", "Hiddenova", *labels]


def assert_clean(value: str, labels: list[str]) -> None:
    for secret in secrets(*labels):
        assert secret not in value, "a private value leaked"


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_session_repr_errors_logs(
    cls: Any,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: 0.0)
    fake = FakeDetect(ENTRIES)
    # Request 1 is a 429 (retried), request 4 a 400 (raised).
    fake.replies = {
        1: lambda i: error_response(429, "rate_limited", i, retry_after="1"),
        4: lambda i: error_response(400, "invalid_text", i),
    }
    client = cls(api_key="opk_test", _transport=fake.transport())
    session = client.session(max_chars=1000)
    seen: list[str] = []
    with caplog.at_level(logging.DEBUG):
        doc = f"{NAME} " + text_of(1200) + f" {OTHER} " + text_of(50)
        p = await maybe(session.protect(doc))
        labels = [x.placeholder for x in session.placeholders]
        assert len(labels) == 2
        seen += [repr(session), str(session), repr(p)]

        with pytest.raises(OpamiProtectError) as failed:
            await maybe(session.protect(f"{NAME} " + text_of(1500)))
        seen += [str(failed.value), repr(failed.value)]

        def broken(i: int) -> httpx.Response:
            data = fake.render(fake.bodies[i]["text"], i)
            data["placeholders"][0]["placeholder"] = f"[{NEW}]"
            return httpx.Response(200, json=data)

        fake.replies = {len(fake.requests): broken}
        with pytest.raises(OpamiProtectError) as invalid:
            await maybe(session.protect(f"{NEW} " + text_of(20)))
        seen += [str(invalid.value), repr(invalid.value)]
        assert len(session.placeholders) == 2

        with pytest.raises(TypeError) as typed:
            await maybe(session.protect(NAME.encode()))
        seen += [str(typed.value)]

        if cls is OpamiProtect:
            client.close()
        else:
            await client.aclose()
        with pytest.raises(OpamiProtectError) as closed:
            await maybe(session.protect(NAME))
        seen += [str(closed.value), repr(session)]

    assert clock.sleeps == [1.0]
    records = [r for r in caplog.records if r.name.startswith("opami_protect")]
    assert records, "the 429 retry should log one record"
    seen += [r.getMessage() for r in records]
    seen += [repr(r.args) for r in records]
    for value in seen:
        assert_clean(value, labels)
    assert repr(session).endswith("(placeholders=<2 placeholders>)")
