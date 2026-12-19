"""The ``labels`` table of /v1/detect, ``conversation()`` and restore from a table (no network)."""

from __future__ import annotations

import inspect
import json
from typing import Any

import httpx
import pytest

from opami_protect import (
    AsyncConversation,
    AsyncOpamiProtect,
    Conversation,
    InvalidTextError,
    LabelEntry,
    LabelTable,
    OpamiProtect,
    Protected,
    restore,
)
from opami_protect._split import split_text
from tests._fake_detect import error_response
from tests._readme import block_after, read_readme
from tests.conftest import FakeClock

CLIENTS = [OpamiProtect, AsyncOpamiProtect]
NAMES = {"Marta Silva": "person.name.full", "Marta": "person.name.given", "Rui Costa": "x"}


class FakeLabels:
    """A /v1/detect handler that follows the label table rules by exact spelling.

    A name that is in the table keeps its label; a new name gets the next free
    ``[PERSON_n]``. Each new spelling is appended to the table. Every request is kept.
    """

    def __init__(self, names: list[str], replies: dict[int, httpx.Response] | None = None) -> None:
        self.names = names
        self.replies = replies or {}
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        i = len(self.requests)
        self.requests.append(request)
        body = json.loads(request.content)
        self.bodies.append(body)
        if i in self.replies:
            return self.replies[i]
        text: str = body["text"]
        entries: list[dict[str, str]] = [dict(e) for e in body.get("labels", {}).get("entries", [])]
        label_of: dict[str, str] = {}
        for e in entries:
            label_of.setdefault(e["text"], e["placeholder"])
        found: list[tuple[int, int, str]] = []
        for name in self.names:
            pos = text.find(name)
            while pos != -1:
                found.append((pos, pos + len(name), name))
                pos = text.find(name, pos + 1)
        found.sort()
        taken = -1
        spans = []
        for s, e, name in found:
            if s >= taken:
                spans.append((s, e, name))
                taken = e
        numbers = [int(x["placeholder"][8:-1]) for x in entries]
        detections, placeholders, pieces, pos = [], [], [], 0
        for s, e, name in spans:
            if name not in label_of:
                label_of[name] = f"[PERSON_{max(numbers, default=0) + 1}]"
                numbers.append(max(numbers, default=0) + 1)
                entries.append(
                    {"placeholder": label_of[name], "text": name, "type": "person.name.full"}
                )
            detections.append(
                {"text": name, "type": "person.name.full", "start": s, "end": e, "entity_id": name}
            )
            if label_of[name] not in [p["placeholder"] for p in placeholders]:
                placeholders.append(
                    {
                        "placeholder": label_of[name],
                        "entity_id": name,
                        "type": "person.name.full",
                        "text": name,
                    }
                )
            pieces += [text[pos:s], label_of[name]]
            pos = e
        pieces.append(text[pos:])
        data: dict[str, Any] = {
            "request_id": f"req-{i}",
            "model": "protect-v1",
            "detections": detections,
            "usage": {"characters": len(text), "cost_eur": "0.00001"},
            "placeholder_text": "".join(pieces),
            "placeholders": placeholders,
        }
        if "labels" in body:
            data["labels"] = {"language": "en", "entries": entries}
        self.responses.append(data)
        return httpx.Response(200, json=data)


async def call(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class Env:
    def __init__(self, cls: Any, fake: FakeLabels) -> None:
        self.cls = cls
        self.fake = fake
        self.client = cls("opk_test", _transport=fake.transport())

    async def close(self) -> None:
        if self.cls is OpamiProtect:
            self.client.close()
        else:
            await self.client.aclose()


# --- the labels argument -----------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("method", ["detect", "protect"])
async def test_request_carries_labels_and_result_exposes_table(cls: Any, method: str) -> None:
    env = Env(cls, FakeLabels(["Marta Silva"]))
    kwargs: dict[str, Any] = {"output": "placeholders"} if method == "detect" else {}
    result = await call(getattr(env.client, method)("Marta Silva called.", labels={}, **kwargs))
    (request,) = env.fake.requests
    assert json.loads(request.content)["labels"] == {}
    assert "idempotency-key" not in request.headers
    assert result.labels == LabelTable(
        language="en",
        entries=[LabelEntry(placeholder="[PERSON_1]", text="Marta Silva", type="person.name.full")],
    )
    saved = result.labels.to_dict()
    assert json.loads(json.dumps(saved)) == saved
    again = await call(getattr(env.client, method)("Marta Silva again.", labels=saved, **kwargs))
    assert env.fake.bodies[1]["labels"] == saved
    assert env.fake.bodies[1]["output"] == "placeholders"
    assert "[PERSON_1]" in (again.placeholder_text if method == "detect" else again.text)
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_label_table_object_is_sent_as_its_dict(cls: Any) -> None:
    env = Env(cls, FakeLabels(["Rui Costa"]))
    table = LabelTable(language="pt", entries=[LabelEntry(placeholder="[PERSON_1]", text="Ana")])
    result = await call(env.client.protect("Rui Costa", labels=table))
    assert env.fake.bodies[0]["labels"] == {
        "language": "pt",
        "entries": [{"placeholder": "[PERSON_1]", "text": "Ana"}],
    }
    assert result.labels is not None
    assert [e.placeholder for e in result.labels.entries] == ["[PERSON_1]", "[PERSON_2]"]
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_without_labels_nothing_changes(cls: Any) -> None:
    env = Env(cls, FakeLabels(["Marta Silva"]))
    result = await call(env.client.protect("Marta Silva"))
    assert "labels" not in env.fake.bodies[0]
    assert "idempotency-key" in env.fake.requests[0].headers
    assert result.labels is None
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_argument_errors_come_before_any_request(cls: Any) -> None:
    env = Env(cls, FakeLabels([]))
    secret = "Marta Silva"
    cases: list[tuple[str, Any, type[Exception], dict[str, Any]]] = [
        ("detect", "x", ValueError, {"labels": {}}),
        ("detect", "x", ValueError, {"labels": {}, "output": "detections"}),
        ("detect", "x", ValueError, {"labels": {}, "output": "replace"}),
        (
            "detect",
            "x",
            ValueError,
            {"labels": {}, "output": "placeholders", "idempotency_key": "k"},
        ),
        ("protect", "x", ValueError, {"labels": {}, "idempotency_key": "k"}),
        ("protect", "x", TypeError, {"labels": "nope"}),
        ("protect", "x", TypeError, {"labels": []}),
        ("protect", "x", TypeError, {"labels": {"entries": "nope"}}),
        ("protect", "x", TypeError, {"labels": {"entries": [secret]}}),
        ("protect", "x", ValueError, {"labels": {"entries": [{"text": secret}]}}),
        ("protect", "x", TypeError, {"labels": {"entries": [{"placeholder": "[A_1]", "text": 5}]}}),
        ("protect", "x", TypeError, {"labels": {"language": 5}}),
    ]
    for method, text, exc, kwargs in cases:
        with pytest.raises(exc) as info:
            await call(getattr(env.client, method)(text, **kwargs))
        assert secret not in str(info.value)
    assert env.fake.requests == []
    await env.close()


def test_error_messages_are_clear() -> None:
    client = OpamiProtect("opk_test", _transport=FakeLabels([]).transport())
    with pytest.raises(ValueError, match='labels can only be used with output="placeholders"'):
        client.detect("x", labels={})
    with pytest.raises(ValueError, match="labels cannot be used with idempotency_key"):
        client.protect("x", labels={}, idempotency_key="k")
    client.close()


def test_table_repr_hides_text() -> None:
    table = LabelTable(language="en", entries=[LabelEntry(placeholder="[P_1]", text="Marta Silva")])
    assert "Marta" not in repr(table)
    assert "Marta" not in repr(table.entries[0])
    result = OpamiProtect("opk_test", _transport=FakeLabels(["Marta Silva"]).transport()).protect(
        "Marta Silva", labels={}
    )
    assert "Marta" not in repr(result)


def test_from_dict_round_trip() -> None:
    data = {
        "language": "en",
        "entries": [
            {"placeholder": "[PERSON_1]", "text": "Marta Silva", "type": "person.name.full"},
            {"placeholder": "[PERSON_1]", "text": "Marta"},
        ],
    }
    table = LabelTable.from_dict(data)
    assert table.to_dict() == data
    assert LabelTable().to_dict() == {}


# --- retries -----------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_429_with_retry_after_is_retried_and_sends_no_key(cls: Any, clock: FakeClock) -> None:
    fake = FakeLabels(["Marta Silva"], replies={0: error_response(429, "rate_limited", 0, "3")})
    env = Env(cls, fake)
    result = await call(env.client.protect("Marta Silva", labels={}))
    assert result.labels is not None
    assert clock.sleeps == [3.0]
    assert len(fake.requests) == 2
    assert all("idempotency-key" not in r.headers for r in fake.requests)
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("status,code", [(408, "request_timeout"), (503, "service_unavailable")])
async def test_408_and_503_are_not_retried_without_a_key(
    cls: Any, clock: FakeClock, status: int, code: str
) -> None:
    fake = FakeLabels([], replies={0: error_response(status, code, 0)})
    env = Env(cls, fake)
    with pytest.raises(Exception) as info:
        await call(env.client.protect("x", labels={}))
    assert getattr(info.value, "status", None) == status
    assert len(fake.requests) == 1
    assert clock.sleeps == []
    await env.close()


# --- conversation ------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_conversation_threads_the_table_over_two_calls(cls: Any) -> None:
    env = Env(cls, FakeLabels(["Marta Silva", "Rui Costa"]))
    conv = env.client.conversation()
    assert isinstance(conv, Conversation if cls is OpamiProtect else AsyncConversation)
    assert conv.labels == {}
    first = await call(conv.protect("Marta Silva asked for a refund."))
    assert isinstance(first, Protected)
    assert first.text == "[PERSON_1] asked for a refund."
    second = await call(conv.protect("Rui Costa spoke to Marta Silva."))
    assert second.text == "[PERSON_2] spoke to [PERSON_1]."
    assert env.fake.bodies[0]["labels"] == {}
    assert env.fake.bodies[1]["labels"] == env.fake.responses[0]["labels"]
    assert all(r.headers.get("idempotency-key") is None for r in env.fake.requests)
    assert conv.labels == env.fake.responses[1]["labels"]
    assert json.loads(json.dumps(conv.labels)) == conv.labels
    answer = "[PERSON_2] will call [PERSON_1] and [PERSON_9]."
    assert conv.restore(answer) == "Rui Costa will call Marta Silva and [PERSON_9]."
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_conversation_resumes_from_a_saved_table(cls: Any) -> None:
    env = Env(cls, FakeLabels(["Marta Silva", "Rui Costa"]))
    conv = env.client.conversation()
    await call(conv.protect("Marta Silva"))
    saved = json.loads(json.dumps(conv.labels))
    later = env.client.conversation(labels=saved)
    masked = await call(later.protect("Rui Costa and Marta Silva"))
    assert masked.text == "[PERSON_2] and [PERSON_1]"
    assert later.labels["entries"][0] == saved["entries"][0]
    assert conv.labels == saved
    from_object = env.client.conversation(labels=LabelTable.from_dict(saved))
    assert from_object.labels == saved
    await env.close()


@pytest.mark.parametrize("cls", CLIENTS)
def test_conversation_arguments(cls: Any) -> None:
    client = cls("opk_test", _transport=FakeLabels([]).transport())
    with pytest.raises(TypeError):
        client.conversation(labels="nope")
    with pytest.raises(ValueError):
        client.conversation(max_chars=10)
    assert "Marta" not in repr(client.conversation(labels={"entries": []}))


@pytest.mark.anyio
async def test_async_conversation_text_must_be_str_before_any_request() -> None:
    fake = FakeLabels([])
    conv = AsyncOpamiProtect("opk_test", _transport=fake.transport()).conversation()
    bad: Any = 5
    with pytest.raises(TypeError):
        await conv.protect(bad)
    assert fake.requests == []


def test_conversation_text_must_be_str_before_any_request() -> None:
    fake = FakeLabels([])
    conv = OpamiProtect("opk_test", _transport=fake.transport()).conversation()
    with pytest.raises(TypeError):
        bad: Any = 5
        conv.protect(bad)
    assert fake.requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_conversation_keeps_the_table_when_a_call_fails(cls: Any) -> None:
    fake = FakeLabels(["Marta Silva"], replies={1: error_response(400, "invalid_text", 1)})
    env = Env(cls, fake)
    conv = env.client.conversation()
    await call(conv.protect("Marta Silva"))
    before = conv.labels
    with pytest.raises(InvalidTextError):
        await call(conv.protect("Marta Silva again"))
    assert conv.labels == before
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_conversation_threads_the_table_through_the_parts_of_a_long_text(cls: Any) -> None:
    filler = "lorem ipsum " * 2500
    text = "Marta Silva wrote. " + filler + "Rui Costa replied. " + filler + "Marta Silva left."
    ranges = split_text(text, 20_000)
    assert len(ranges) >= 2
    env = Env(cls, FakeLabels(["Marta Silva", "Rui Costa"]))
    conv = env.client.conversation()
    result = await call(conv.protect(text))
    assert len(env.fake.requests) == len(ranges)
    assert env.fake.bodies[0]["labels"] == {}
    for i in range(1, len(ranges)):
        assert env.fake.bodies[i]["labels"] == env.fake.responses[i - 1]["labels"]
    assert "Marta" not in result.text and "Rui" not in result.text
    assert result.text.startswith("[PERSON_1] wrote.")
    assert "[PERSON_2] replied." in result.text
    assert result.text.endswith("[PERSON_1] left.")
    assert result.text.count("[PERSON_") == 3
    assert [p.placeholder for p in result.placeholders] == ["[PERSON_1]", "[PERSON_2]"]
    assert [p.text for p in result.placeholders] == ["Marta Silva", "Rui Costa"]
    assert [d.text for d in result.detections] == ["Marta Silva", "Rui Costa", "Marta Silva"]
    assert all(text[d.start : d.end] == d.text for d in result.detections)
    assert result.usage.characters == sum(len(b["text"]) for b in env.fake.bodies)
    assert result.labels is not None and result.labels.to_dict() == conv.labels
    assert conv.restore(result.text) == text
    await env.close()


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_a_name_in_the_overlap_is_masked_once(cls: Any) -> None:
    ranges = split_text("lorem ipsum " * 3500, 20_000)
    s2, e1 = ranges[1][0], ranges[0][1]
    middle = (s2 + e1) // 2
    base = "lorem ipsum " * 3500
    text = base[:middle] + " Marta Silva " + base[middle:]
    ranges = split_text(text, 20_000)
    assert ranges[1][0] < middle < ranges[0][1]
    env = Env(cls, FakeLabels(["Marta Silva"]))
    result = await call(env.client.conversation().protect(text))
    assert result.text.count("[PERSON_1]") == 1
    assert "Marta" not in result.text
    await env.close()


# --- restore from a table ----------------------------------------------------


TABLE = {
    "language": "en",
    "entries": [
        {"placeholder": "[PERSON_1]", "text": "Marta Silva", "type": "person.name.full"},
        {"placeholder": "[PERSON_1]", "text": "Marta", "type": "person.name.given"},
        {"placeholder": "[PERSON_2]", "text": "Rui Costa"},
    ],
}


def test_restore_uses_the_first_entry_and_keeps_unknown_labels() -> None:
    answer = "[PERSON_1] and [PERSON_2] and [PERSON_3]"
    want = "Marta Silva and Rui Costa and [PERSON_3]"
    assert restore(answer, TABLE) == want
    assert restore(answer, LabelTable.from_dict(TABLE)) == want
    assert Protected.from_placeholders(TABLE).restore(answer) == want
    assert Protected.from_placeholders(LabelTable.from_dict(TABLE)).restore(answer) == want


def test_restore_accepts_an_empty_table_and_still_refuses_a_single_placeholder_dict() -> None:
    assert restore("[PERSON_1]", {}) == "[PERSON_1]"
    assert restore("[PERSON_1]", LabelTable()) == "[PERSON_1]"
    one = {"placeholder": "[PERSON_1]", "entity_id": "e", "type": "t", "text": "Marta"}
    with pytest.raises(TypeError):
        restore("[PERSON_1]", one)
    with pytest.raises(TypeError):
        restore("[PERSON_1]", {"entries": "nope"})


# --- README ------------------------------------------------------------------


def test_readme_example_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeLabels(["Marta Silva", "Rui Costa"])

    def handle(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        return fake(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setenv("OPAMI_API_KEY", "opk_readme_test_key")
    monkeypatch.delenv("OPAMI_BASE_URL", raising=False)
    code = block_after(read_readme(), "## Keep the same labels across a conversation", "python")
    namespace: dict[str, object] = {"__name__": "__main__"}
    exec(compile(code, "README.md#labels", "exec"), namespace)
    assert (
        capsys.readouterr().out.rstrip("\n")
        == "Please tell Marta Silva that Rui Costa will call back."
    )
    assert namespace["saved"] == fake.responses[-1]["labels"]
    assert len(fake.requests) == 2
