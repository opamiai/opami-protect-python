"""Tests for Protected.from_placeholders (TS-17, point B). No client is involved."""

import dataclasses
import inspect
import json
import pickle
import random
import socket
from decimal import Decimal
from typing import Any

import httpx
import pytest

from opami_protect import AsyncOpamiProtect, OpamiProtect, Placeholder, Protected, Usage
from opami_protect._protect import protected_from_result
from opami_protect._results import parse_detect_response
from opami_protect._stored import placeholders_from_stored

PH = [
    Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "José Silva"),
    Placeholder("[EMAIL_1]", "contact.email#1", "contact.email", "jose@example.pt"),
]
ANSWER = "Dear [PERSON_1], we wrote to [EMAIL_1]. Thanks, [PERSON_1]!"
EXPECTED = "Dear José Silva, we wrote to jose@example.pt. Thanks, José Silva!"
TEXT = "José Silva (jose@example.pt) asked about the order."
PH_TEL = Placeholder("[TELÉFONO_1]", "contact.phone#1", "contact.phone", "+34 600 000 000")
BODY_PROTECT: dict[str, Any] = {
    "request_id": "r1",
    "model": "protect-v1",
    "usage": {"characters": len(TEXT), "cost_eur": "0.00005400"},
    "detections": [
        {
            "text": "José Silva",
            "type": "person.name.full",
            "start": 0,
            "end": 10,
            "entity_id": "person.name#1",
        },
        {
            "text": "jose@example.pt",
            "type": "contact.email",
            "start": 12,
            "end": 27,
            "entity_id": "contact.email#1",
        },
    ],
    "placeholder_text": "[PERSON_1] ([EMAIL_1]) asked about the order.",
    "placeholders": [dataclasses.asdict(x) for x in PH],
}


def make() -> Protected:
    return protected_from_result(parse_detect_response(BODY_PROTECT, output="placeholders"))


def as_json(items: list[Placeholder]) -> Any:
    return json.loads(json.dumps([dataclasses.asdict(x) for x in items]))


def block_network(m: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("network used")

    m.setattr(httpx.Client, "send", boom)
    m.setattr(httpx.AsyncClient, "send", boom)
    m.setattr(httpx.MockTransport, "handle_request", boom)
    m.setattr(httpx.MockTransport, "handle_async_request", boom)
    m.setattr(httpx.HTTPTransport, "handle_request", boom)
    m.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    m.setattr(socket.socket, "connect", boom)
    m.setattr(socket, "create_connection", boom)
    m.setattr(socket, "getaddrinfo", boom)


def test_same_restore() -> None:
    p = make()
    rebuilt = Protected.from_placeholders(p.placeholders)
    assert isinstance(rebuilt, Protected)
    assert rebuilt.placeholders == p.placeholders
    assert rebuilt.restore(ANSWER) == p.restore(ANSWER) == EXPECTED
    from_json = Protected.from_placeholders(as_json(p.placeholders))
    assert from_json.placeholders == p.placeholders
    assert from_json.restore(ANSWER) == EXPECTED


def _random_list(rng: random.Random) -> list[Placeholder]:
    labels = ["PERSON", "EMAIL", "PESSOA", "TELÉFONO"]
    values = ["José Silva", "jose@example.pt", "+34 600 000 000", "[PERSON_2]", "[EMAIL_1]", "x"]
    out: list[Placeholder] = []
    for _ in range(rng.randint(0, 12)):
        label = rng.choice(labels)
        n = rng.randint(1, 3)
        ph = "" if rng.random() < 0.1 else f"[{label}_{n}]"
        out.append(Placeholder(ph, f"{label.lower()}#{n}", "t", rng.choice(values)))
    return out


def _random_answer(rng: random.Random, items: list[Placeholder]) -> str:
    pieces = [x.placeholder for x in items] + [
        "[PERSON_9]",
        "[PERSON_10]",
        "[PERSON_",
        "1]",
        "]",
        "[person_1]",
        "[ PERSON_1 ]",
        "[PERSON_1]",
        "[TELÉFONO_1]",
        "olá ção",
        "word",
        " ",
        ".",
    ]
    return "".join(rng.choice(pieces) for _ in range(rng.randint(0, 10)))


def test_seeded_equivalence() -> None:
    rng = random.Random(1717)
    for case in range(500):
        items = _random_list(rng)
        answer = _random_answer(rng, items)
        original = Protected(
            text="",
            placeholders=items,
            detections=[],
            usage=Usage(characters=0, cost_eur=Decimal("0")),
            request_id="",
        )
        want = original.restore(answer)
        assert Protected.from_placeholders(items).restore(answer) == want, f"case {case}"
        assert Protected.from_placeholders(as_json(items)).restore(answer) == want, (
            f"case {case} json"
        )


def test_duplicates_and_empty() -> None:
    items = [
        Placeholder("[PERSON_1]", "a", "t", "First"),
        Placeholder("[PERSON_1]", "b", "t", "Second"),
        Placeholder("", "c", "t", "X"),
    ]
    original = Protected.from_placeholders(items)
    assert Protected.from_placeholders(as_json(items)).restore(ANSWER) == original.restore(ANSWER)
    assert original.restore("[PERSON_1] and X") == "First and X"


def test_field_values_and_repr() -> None:
    rebuilt = Protected.from_placeholders(PH)
    assert rebuilt.text == ""
    assert rebuilt.detections == []
    assert rebuilt.usage == Usage(characters=0, cost_eur=Decimal("0"))
    assert rebuilt.request_id == ""
    assert repr(rebuilt) == (
        "Protected(text=<hidden>, placeholders=<2 placeholders>, detections=<0 detections>, "
        "usage=Usage(characters=0, cost_eur=Decimal('0')), request_id='')"
    )


def test_equality_pickle_privacy() -> None:
    p = make()
    rebuilt = Protected.from_placeholders(p.placeholders)
    assert rebuilt != p
    assert pickle.loads(pickle.dumps(rebuilt)) == rebuilt
    for text in (repr(rebuilt), str(rebuilt)):
        for secret in ("José Silva", "jose@example.pt", "[PERSON_1]", "person.name#1"):
            assert secret not in text


def test_caller_list_changes_do_not_leak() -> None:
    items = list(PH)
    rebuilt = Protected.from_placeholders(items)
    items.append(PH_TEL)
    items[0] = Placeholder("[PERSON_1]", "x", "t", "Other")
    assert rebuilt.placeholders == PH
    assert rebuilt.restore(ANSWER) == EXPECTED


def test_error_passthrough() -> None:
    with pytest.raises(TypeError) as direct:
        placeholders_from_stored("[]")
    with pytest.raises(TypeError) as via:
        Protected.from_placeholders("[]")
    assert str(via.value) == str(direct.value)


def test_no_client_no_key_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = json.dumps([dataclasses.asdict(x) for x in PH])
    monkeypatch.delenv("OPAMI_API_KEY", raising=False)

    def no_client(*args: object, **kwargs: object) -> None:
        raise AssertionError("client used")

    monkeypatch.setattr(OpamiProtect, "__init__", no_client)
    monkeypatch.setattr(AsyncOpamiProtect, "__init__", no_client)
    with monkeypatch.context() as m:
        block_network(m)
        rebuilt = Protected.from_placeholders(json.loads(stored))
        assert rebuilt.restore(ANSWER) == EXPECTED


def test_plain_classmethod_and_docstring() -> None:
    assert inspect.iscoroutinefunction(Protected.from_placeholders) is False
    doc = Protected.from_placeholders.__doc__ or ""
    assert "no network call" in doc
    assert "API key" in doc
    assert "as carefully as the original text" in doc
