"""TS-42 §5, §7, §8: Session and AsyncSession end to end, against ``tests/_fake_detect.py``."""

from __future__ import annotations

import inspect
import re
from decimal import Decimal
from typing import Any

import httpx
import pytest

from opami_protect import (
    APIStatusError,
    AsyncOpamiProtect,
    AsyncSession,
    InvalidTextError,
    OpamiProtect,
    OpamiProtectError,
    Protected,
    Session,
    TextTooLongError,
    _core,
)
from opami_protect._split import split_text
from tests._fake_detect import Entry, FakeDetect, error_response, localised
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
LABEL_RE = re.compile(r"\[[A-Z][A-Z0-9_]*_[1-9][0-9]*\]")
PEOPLE = [
    Entry("Ana Silva"),
    Entry("Rui Costa"),
    Entry("Eva Lima"),
]


def filler(n: int) -> str:
    """Exactly ``n`` code points of words with no names, no sentence ends, no newlines."""
    return ("lorem " * (n // 6 + 1))[:n]


async def maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class Harness:
    """Drives one client class against a FakeDetect."""

    def __init__(self, cls: Any, fake: FakeDetect, **client_kw: Any) -> None:
        self.cls = cls
        self.fake = fake
        self.client = cls(api_key="opk_test", _transport=fake.transport(), **client_kw)

    def session(self, **kw: Any) -> Session | AsyncSession:
        session: Session | AsyncSession = self.client.session(**kw)
        return session

    async def protect(self, session: Session | AsyncSession, text: Any) -> Protected:
        result: Protected = await maybe(session.protect(text))
        return result

    async def plain_protect(self, text: Any, **kw: Any) -> Protected:
        result: Protected = await maybe(self.client.protect(text, **kw))
        return result

    async def close(self) -> None:
        if self.cls is OpamiProtect:
            self.client.close()
        else:
            await self.client.aclose()


@pytest.fixture
def fixed_key(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = iter(f"k-{i}" for i in range(1000))
    monkeypatch.setattr(_core, "new_idempotency_key", lambda: next(keys))


# --- types -----------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_session_types(cls: Any) -> None:
    h = Harness(cls, FakeDetect(PEOPLE))
    session = h.session()
    assert isinstance(session, Session if cls is OpamiProtect else AsyncSession)
    assert inspect.iscoroutinefunction(AsyncSession.protect)
    assert not inspect.iscoroutinefunction(Session.protect)
    await h.close()


# --- long text and linking -------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_long_text_one_label(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    text = filler(500) + "Ana Silva " + filler(44_000) + "Ana Silva " + filler(15_480)
    assert len(text) == 60_000
    session = h.session()
    p = await h.protect(session, text)
    ranges = split_text(text, 20_000)
    assert len(ranges) >= 3
    assert fake.texts == [text[s:e] for s, e in ranges]
    assert len(p.placeholders) == 1
    label = p.placeholders[0].placeholder
    assert p.text.count(label) == 2
    assert "Ana" not in p.text and "Silva" not in p.text
    assert session.restore(p.text) == text
    assert p.restore(p.text) == text
    assert [d.start for d in p.detections] == [500, 500 + 10 + 44_000]
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_two_documents_share_labels(cls: Any) -> None:
    # The second request uses a localised stem: labels still link by spelling.
    fake = FakeDetect(PEOPLE, stems=localised("PESSOA", [1]))
    h = Harness(cls, fake)
    session = h.session()
    doc1 = "Ana Silva met Rui Costa."
    doc2 = "Rui Costa wrote to Ana Silva and Eva Lima."
    p1 = await h.protect(session, doc1)
    p2 = await h.protect(session, doc2)
    ana, rui = (x.placeholder for x in p1.placeholders)
    assert p1.text == f"{ana} met {rui}."
    by_text = {x.text: x.placeholder for x in p2.placeholders}
    assert by_text["Ana Silva"] == ana
    assert by_text["Rui Costa"] == rui
    eva = by_text["Eva Lima"]
    assert len({ana, rui, eva}) == 3
    assert p2.text == f"{rui} wrote to {ana} and {eva}."
    assert eva == "[PESSOA_1]"
    assert len(session.placeholders) == 3
    assert [x.entity_id for x in session.placeholders] == ["s1", "s2", "s3"]
    assert session.restore(p1.text + " " + p2.text) == doc1 + " " + doc2
    # No request contains a session label from an earlier call.
    for body in fake.bodies:
        assert not LABEL_RE.search(body["text"])
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_name_across_end_border(cls: Any) -> None:
    fake = FakeDetect(PEOPLE, cut_names=True)
    h = Harness(cls, fake)
    text = filler(996) + "Ana Silva " + filler(600)
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 1000)
    assert text[996:1000] == "Ana " and text[1000:1005] == "Silva"
    assert len(ranges) == 2 and ranges[1][0] < 996
    session = h.session(max_chars=1000)
    p = await h.protect(session, text)
    first = fake.responses[0]["detections"]
    assert [d["text"] for d in first] == ["Ana"]
    assert [d["text"] for d in fake.responses[1]["detections"]] == ["Ana Silva"]
    assert len(p.placeholders) == 1
    assert p.placeholders[0].text == "Ana Silva"
    assert p.text.count(p.placeholders[0].placeholder) == 1
    assert "Ana" not in p.text and "Silva" not in p.text
    assert session.restore(p.text) == text
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_name_across_start_border(cls: Any) -> None:
    fake = FakeDetect(PEOPLE, cut_names=True)
    h = Harness(cls, fake)
    text = filler(756) + "x" * 90 + "Ana Silva " + filler(144) + filler(600)
    ranges = split_text(text, 1000)
    assert ranges[0] == (0, 1000)
    assert ranges[1][0] == 850
    assert text[846:850] == "Ana " and text[850:855] == "Silva"
    session = h.session(max_chars=1000)
    p = await h.protect(session, text)
    assert [d["text"] for d in fake.responses[0]["detections"]] == ["Ana Silva"]
    second = fake.responses[1]["detections"]
    assert [(d["text"], d["start"]) for d in second] == [("Silva", 0)]
    assert len(p.placeholders) == 1
    assert p.placeholders[0].text == "Ana Silva"
    assert "Ana" not in p.text and "Silva" not in p.text
    assert session.restore(p.text) == text
    await h.close()


# --- request bodies --------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_short_text_same_body_as_protect(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    text = "Ana Silva met Rui Costa."
    session = h.session(exclude=["contact.email"])
    sp = await h.protect(session, text)
    assert len(fake.requests) == 1
    pp = await h.plain_protect(text, exclude=["contact.email"])
    assert len(fake.requests) == 2
    assert fake.requests[0].content == fake.requests[1].content
    assert fake.requests[0].url == fake.requests[1].url
    assert sp.text == pp.text
    assert sp.request_id == "req-0"
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("change", ["clear", "append"])
async def test_exclude_list_copied_at_creation(cls: Any, change: str) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    ex = ["contact.email"]
    session = h.session(exclude=ex)
    if change == "clear":
        ex.clear()
    else:
        ex.append("person")
    await h.protect(session, "Ana Silva met Rui Costa.")
    assert len(fake.bodies) == 1
    assert fake.bodies[0]["exclude"] == ["contact.email"]
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_exclude_str_raises_on_first_protect(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session(exclude="contact.email")
    text = "Ana Silva met Rui Costa."
    with pytest.raises(TypeError) as plain:
        await h.plain_protect(text, exclude="contact.email")
    with pytest.raises(TypeError) as sess:
        await h.protect(session, text)
    assert str(sess.value) == str(plain.value)
    assert fake.requests == []
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("exclude", [None, ["contact.email"]])
async def test_body_keys_and_ranges(cls: Any, exclude: list[str] | None) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session(exclude=exclude, max_chars=1000, model="protect-v1")
    doc1 = "Ana Silva " + filler(2000) + "Rui Costa " + filler(500)
    doc2 = "Rui Costa " + filler(1500) + "Ana Silva and Eva Lima " + filler(300)
    p1 = await h.protect(session, doc1)
    n1 = len(fake.bodies)
    await h.protect(session, doc2)
    keys = {"text", "model", "output"} | ({"exclude"} if exclude is not None else set())
    for body in fake.bodies:
        assert set(body) == keys
        assert body["model"] == "protect-v1"
        assert body["output"] == "placeholders"
        if exclude is not None:
            assert body["exclude"] == exclude
    assert fake.texts[:n1] == [doc1[s:e] for s, e in split_text(doc1, 1000)]
    assert fake.texts[n1:] == [doc2[s:e] for s, e in split_text(doc2, 1000)]
    labels = [x.placeholder for x in p1.placeholders]
    for t in fake.texts:
        assert not LABEL_RE.search(t)
        assert all(label not in t for label in labels)
    keys_sent = [r.headers["Idempotency-Key"] for r in fake.requests]
    assert len(set(keys_sent)) == len(keys_sent)
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_whitespace_parts_skipped(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    text = "Ana Silva " + filler(990) + " " * 2500 + "Rui Costa " + filler(500)
    ranges = split_text(text, 1000)
    sent = [(s, e) for s, e in ranges if not text[s:e].isspace()]
    assert len(sent) < len(ranges)
    session = h.session(max_chars=1000)
    p = await h.protect(session, text)
    assert fake.texts == [text[s:e] for s, e in sent]
    assert session.restore(p.text) == text
    assert len(p.placeholders) == 2
    await h.close()


# --- usage and request ids -------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_usage_sum_and_request_ids(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    text = "Ana Silva " + filler(3000)
    session = h.session(max_chars=1000)
    p = await h.protect(session, text)
    n = len(fake.responses)
    assert n >= 3
    assert p.request_id == ",".join(f"req-{i}" for i in range(n))
    assert p.usage.characters == sum(r["usage"]["characters"] for r in fake.responses)
    expected = sum((Decimal(r["usage"]["cost_eur"]) for r in fake.responses), Decimal("0"))
    assert isinstance(p.usage.cost_eur, Decimal)
    assert p.usage.cost_eur == expected
    assert str(p.usage.cost_eur) == str(expected)
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_model_ms_sum_and_scores_kept(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    text = "Ana Silva " + filler(3000)
    session = h.session(max_chars=1000)
    p = await h.protect(session, text)
    assert p.model_ms == sum(r["model_ms"] for r in fake.responses)
    assert p.detections
    assert all(d.score == 0.9731 for d in p.detections)
    await h.close()


# --- failures --------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_whitespace_only_long_text(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session(max_chars=1000)
    await h.protect(session, "Ana Silva met Rui Costa.")
    before = session.placeholders
    text = " \n" * 1500
    with pytest.raises(APIStatusError) as info:
        await h.protect(session, text)
    assert len(fake.requests) == 2
    first = split_text(text, 1000)[0]
    assert fake.texts[1] == text[first[0] : first[1]]
    assert session.placeholders == before
    with pytest.raises(APIStatusError) as plain:
        await h.plain_protect(text)
    assert type(info.value) is type(plain.value) is InvalidTextError
    await h.close()


async def _fail_on_part_2(cls: Any, status: int, code: str) -> BaseException:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session(max_chars=1000)
    await h.protect(session, "Ana Silva met Rui Costa.")
    before = session.placeholders
    fake.replies = {2: lambda i: error_response(status, code, i)}
    text = "Eva Lima " + filler(1500) + "Ana Silva " + filler(200)
    with pytest.raises(OpamiProtectError) as info:
        await h.protect(session, text)
    assert len(fake.requests) == 3
    assert session.placeholders == before
    assert session.restore("[PERSON_1]") == "Ana Silva"
    await h.close()
    return info.value


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("status", "code", "error_type"),
    [
        (413, "text_too_long", TextTooLongError),
        (400, "invalid_text", InvalidTextError),
        (500, "internal_error", APIStatusError),
    ],
)
async def test_part_2_fails(cls: Any, status: int, code: str, error_type: type) -> None:
    err = await _fail_on_part_2(cls, status, code)
    assert type(err) is error_type
    assert isinstance(err, APIStatusError)
    assert err.status == status


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_invalid_response_leaves_map(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session(max_chars=1000)
    await h.protect(session, "Ana Silva met Rui Costa.")
    before = session.placeholders

    def broken(i: int) -> httpx.Response:
        data = fake.render(fake.bodies[i]["text"], i)
        data["detections"][0]["start"] += 1
        return httpx.Response(200, json=data)

    fake.replies = {2: broken}
    text = "Eva Lima " + filler(1500) + "Ana Silva " + filler(200)
    with pytest.raises(OpamiProtectError, match="invalid detect response"):
        await h.protect(session, text)
    assert session.placeholders == before
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_closed_client(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session()
    p = await h.protect(session, "Ana Silva met Rui Costa.")
    await h.close()
    with pytest.raises(OpamiProtectError, match="client is closed"):
        await h.protect(session, "Eva Lima")
    assert len(fake.requests) == 1
    assert session.restore(p.text) == "Ana Silva met Rui Costa."


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("bad", [None, b"Ana Silva", 12, ["Ana Silva"]])
async def test_non_str_text(cls: Any, bad: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session()
    with pytest.raises(TypeError):
        await h.protect(session, bad)
    assert fake.requests == []
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (999, ValueError),
        (0, ValueError),
        (-5, ValueError),
        ("20000", TypeError),
        (True, TypeError),
        (1000.0, TypeError),
        (None, TypeError),
    ],
)
async def test_bad_max_chars(cls: Any, bad: Any, error: type[Exception]) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    with pytest.raises(error):
        h.session(max_chars=bad)
    assert fake.requests == []
    h.session(max_chars=1000)
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_default_max_chars(cls: Any) -> None:
    fake = FakeDetect(PEOPLE, max_chars=20_000)
    h = Harness(cls, fake)
    session = h.session()
    await h.protect(session, filler(20_000))
    assert len(fake.requests) == 1
    await h.protect(session, filler(20_001))
    assert len(fake.requests) == 3
    await h.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_429_on_one_part_retried(
    cls: Any, clock: FakeClock, monkeypatch: pytest.MonkeyPatch, fixed_key: None
) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: 0.0)
    fake = FakeDetect(PEOPLE)
    fake.replies = {1: lambda i: error_response(429, "rate_limited", i, retry_after="2")}
    h = Harness(cls, fake)
    session = h.session(max_chars=1000)
    text = "Ana Silva " + filler(1200) + "Rui Costa " + filler(100)
    p = await h.protect(session, text)
    assert clock.sleeps == [2.0]
    assert len(fake.requests) == 3
    assert fake.requests[1].content == fake.requests[2].content
    keys = [r.headers["Idempotency-Key"] for r in fake.requests]
    assert keys[1] == keys[2] and keys[0] != keys[1]
    assert p.request_id == "req-0,req-2"
    assert session.restore(p.text) == text
    await h.close()


# --- repr and placeholders -------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_repr_and_placeholders_copy(cls: Any) -> None:
    fake = FakeDetect(PEOPLE)
    h = Harness(cls, fake)
    session = h.session()
    name = "Session" if cls is OpamiProtect else "AsyncSession"
    assert repr(session) == f"{name}(placeholders=<0 placeholders>)"
    await h.protect(session, "Ana Silva met Rui Costa.")
    assert repr(session) == f"{name}(placeholders=<2 placeholders>)"
    a = session.placeholders
    a.clear()
    assert len(session.placeholders) == 2
    assert session.placeholders is not session.placeholders
    await h.close()


def test_exports() -> None:
    import opami_protect

    assert "Session" in opami_protect.__all__
    assert "AsyncSession" in opami_protect.__all__
