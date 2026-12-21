"""Unit tests for opami_protect._protect (TS-14)."""

import dataclasses
import pickle
from collections.abc import Callable
from decimal import Decimal

import pytest

import opami_protect
from opami_protect import OpamiProtectError, Placeholder, Protected, Usage
from opami_protect._protect import protected_from_result
from opami_protect._results import DetectResult, parse_detect_response
from tests._modes import BODY_PLACEHOLDERS, PH_TEL


def parsed() -> DetectResult:
    return parse_detect_response(BODY_PLACEHOLDERS, output="placeholders")


def prot() -> Protected:
    return protected_from_result(parsed())


def test_values() -> None:
    r = parsed()
    p = protected_from_result(r)
    assert p.text == "[PERSON_1] called [PERSON_2]."
    assert type(p.text) is str
    assert p.placeholders == [
        Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "Ana Silva"),
        Placeholder("[PERSON_2]", "person.name#2", "person.name.full", "Rui Costa"),
    ]
    assert p.detections == r.detections
    assert p.usage == Usage(27, Decimal("0.00005400"))
    assert p.request_id == "r1"


def test_inputs_kept() -> None:
    r = parsed()
    empty = dataclasses.replace(r, placeholders=[])
    assert protected_from_result(empty).placeholders == []
    assert protected_from_result(empty).text == r.placeholder_text
    tel = dataclasses.replace(r, placeholders=[PH_TEL])
    assert (
        protected_from_result(tel).placeholders[0].placeholder.encode() == "[TELÉFONO_1]".encode()
    )
    assert r.placeholders is not None
    rev = dataclasses.replace(r, placeholders=list(reversed(r.placeholders)))
    assert protected_from_result(rev).placeholders == rev.placeholders


@pytest.mark.parametrize("field", ["placeholder_text", "placeholders"])
def test_missing(field: str) -> None:
    r = parsed()
    r = (
        dataclasses.replace(r, placeholder_text=None)
        if field == "placeholder_text"
        else (dataclasses.replace(r, placeholders=None))
    )
    with pytest.raises(OpamiProtectError) as ei:
        protected_from_result(r)
    assert str(ei.value) == f"invalid detect response: {field}"
    assert ei.value.__cause__ is None
    assert ei.value.__context__ is None


def test_class() -> None:
    p = prot()
    with pytest.raises(dataclasses.FrozenInstanceError):
        delattr(p, "text")
    assert [f.name for f in dataclasses.fields(Protected)] == [
        "text",
        "placeholders",
        "detections",
        "usage",
        "request_id",
        "labels",
        "model_ms",
    ]
    assert p == prot()
    other = prot()
    assert other.placeholders is not None
    changed = dataclasses.replace(
        other,
        placeholders=[
            dataclasses.replace(other.placeholders[0], text="Zed"),
            other.placeholders[1],
        ],
    )
    assert changed != p
    assert pickle.loads(pickle.dumps(p)) == p


def test_kw_only() -> None:
    make: Callable[..., Protected] = Protected
    with pytest.raises(TypeError):
        make("t", [], [], Usage(0, Decimal("0")), "r")


def test_repr() -> None:
    p = prot()
    assert repr(p) == (
        "Protected(text=<hidden>, placeholders=<2 placeholders>, detections=<2 detections>, "
        "usage=Usage(characters=27, cost_eur=Decimal('0.00005400')), request_id='r1')"
    )
    assert str(p) == repr(p)
    for s in (
        "Ana Silva",
        "Rui Costa",
        "[PERSON_1]",
        "called",
        "person.name#1",
        "person.name.full",
    ):
        assert s not in repr(p)
    one = dataclasses.replace(p, placeholders=p.placeholders[:1], detections=p.detections[:1])
    assert "<1 placeholder>" in repr(one)
    assert "<1 detection>" in repr(one)
    assert "<0 placeholders>" in repr(dataclasses.replace(p, placeholders=[]))


def test_exports() -> None:
    assert "Protected" in opami_protect.__all__
    assert "protected_from_result" not in opami_protect.__all__
