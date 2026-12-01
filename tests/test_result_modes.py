"""Tests for Placeholder, Replacement and the mode-aware parser (TS-12)."""

import copy
import dataclasses
import pickle
from typing import Any

import pytest

import opami_protect
from opami_protect import OpamiProtectError, Placeholder, Replacement
from opami_protect._results import parse_detect_response
from tests._modes import (  # noqa: F401
    BODY_ALL,
    BODY_PLACEHOLDERS,
    BODY_REPLACE,
    TEXT_PT,
    _base,
    _dets,
    _ph,
    _rp,
)

SECRET = "SECRET-9f2c"


@pytest.mark.parametrize("output", [None, "detections", "placeholders", "replace"])
@pytest.mark.parametrize("body", [BODY_ALL, BODY_PLACEHOLDERS, BODY_REPLACE])
def test_matrix(output: str | None, body: dict[str, Any]) -> None:
    if output == "placeholders" and "placeholders" not in body:
        return
    if output == "replace" and "replacements" not in body:
        return
    r = parse_detect_response(body, output=output)
    assert len(r.detections) == 2
    assert r.detections == parse_detect_response(body).detections
    assert (r.placeholders is not None) == (output == "placeholders")
    assert (r.placeholder_text is not None) == (output == "placeholders")
    assert (r.replacements is not None) == (output == "replace")
    assert (r.replaced_text is not None) == (output == "replace")


def test_placeholders_mode() -> None:
    r = parse_detect_response(BODY_PLACEHOLDERS, output="placeholders")
    assert r.placeholder_text == "[PERSON_1] called [PERSON_2]."
    assert r.placeholders == [
        Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "Ana Silva"),
        Placeholder("[PERSON_2]", "person.name#2", "person.name.full", "Rui Costa"),
    ]
    assert r.replaced_text is None and r.replacements is None
    assert type(r.placeholders) is list


def test_telefono_placeholder_kept() -> None:
    item = {
        "placeholder": "[TELÉFONO_1]",
        "entity_id": "contact.phone#1",
        "type": "contact.phone",
        "text": "+34 600 000 000",
    }
    r = parse_detect_response(
        _base(placeholder_text="[TELÉFONO_1]", placeholders=[item]),
        output="placeholders",
    )
    assert r.placeholders is not None
    assert r.placeholders[0].placeholder == "[TELÉFONO_1]"
    assert r.placeholders[0].text == "+34 600 000 000"


def test_placeholder_order_kept() -> None:
    body = _base(
        placeholder_text="[PERSON_2] [PERSON_1]",
        placeholders=[
            _ph(placeholder="[PERSON_2]", entity_id="person.name#2"),
            _ph(),
        ],
    )
    r = parse_detect_response(body, output="placeholders")
    assert r.placeholders is not None
    assert [p.placeholder for p in r.placeholders] == ["[PERSON_2]", "[PERSON_1]"]


def test_replace_mode() -> None:
    r = parse_detect_response(BODY_REPLACE, output="replace")
    assert r.replacements == [
        Replacement(2, 11, "person.name.full", "Maria Lopes"),
        Replacement(21, 24, "person.name.first", "Hugo"),
    ]
    assert r.replaced_text is not None
    out = TEXT_PT
    for x in reversed(r.replacements):
        out = out[: x.start] + x.value + out[x.end :]
    assert out == "\U0001f4de Maria Lopes ligou ao Hugo."
    assert TEXT_PT[2:11] == "Ana Silva"
    assert TEXT_PT[21:24] == "Rui"
    assert type(r.replacements) is list
    assert type(r.replacements[0].start) is int
    assert len(TEXT_PT[:2].encode("utf-16-le")) // 2 == 3  # UTF-16 start differs
    assert r.placeholder_text is None and r.placeholders is None


def test_keeps_text_and_empty_lists() -> None:
    body = _base(placeholder_text="[TELÉFONO_1]", placeholders=[])
    r = parse_detect_response(body, output="placeholders")
    assert r.placeholder_text == "[TELÉFONO_1]" and r.placeholders == []
    r2 = parse_detect_response(_base(replaced_text="x", replacements=[]), output="replace")
    assert r2.replacements == []


def test_ignores_unrequested_garbage() -> None:
    body = _base(placeholder_text=1, placeholders=SECRET, replaced_text=2, replacements=3)
    for out in (None, "detections", "other"):
        r = parse_detect_response(body, output=out)
        assert r.placeholders is None and r.replacements is None


BAD_PH: list[tuple[dict[str, Any], str]] = [
    ({"placeholder_text": SECRET}, "placeholders"),  # list missing
    (
        {
            "placeholder_text": "x",
            "placeholders": [{"entity_id": "e", "type": "t", "text": SECRET}],
        },
        "placeholders[0].placeholder",
    ),
    ({"placeholder_text": 5, "placeholders": []}, "placeholder_text"),
    ({"placeholder_text": "x", "placeholders": SECRET}, "placeholders"),
    ({"placeholder_text": "x", "placeholders": [SECRET]}, "placeholders[0]"),
    (
        {"placeholder_text": "x", "placeholders": [_ph(), _ph(type=1)]},
        "placeholders[1].type",
    ),
    (
        {"placeholder_text": "x", "placeholders": [_ph(placeholder=None)]},
        "placeholders[0].placeholder",
    ),
    (
        {"placeholder_text": "x", "placeholders": [_ph(entity_id=7)]},
        "placeholders[0].entity_id",
    ),
    (
        {"placeholder_text": "x", "placeholders": [_ph(text=3)]},
        "placeholders[0].text",
    ),
]
BAD_RP: list[tuple[dict[str, Any], str]] = [
    ({"replaced_text": "x"}, "replacements"),
    ({"replaced_text": [SECRET], "replacements": []}, "replaced_text"),
    (
        {"replaced_text": "x", "replacements": [_rp(start=-1, value=SECRET)]},
        "replacements[0].start",
    ),
    ({"replaced_text": 5, "replacements": []}, "replaced_text"),
    ({"replaced_text": "x", "replacements": SECRET}, "replacements"),
    ({"replaced_text": "x", "replacements": [SECRET]}, "replacements[0]"),
    ({"replaced_text": "x", "replacements": [_rp(start=-1)]}, "replacements[0].start"),
    (
        {"replaced_text": "x", "replacements": [_rp(start=True)]},
        "replacements[0].start",
    ),
    ({"replaced_text": "x", "replacements": [_rp(start="1")]}, "replacements[0].start"),
    ({"replaced_text": "x", "replacements": [_rp(end=1)]}, "replacements[0].end"),
    ({"replaced_text": "x", "replacements": [_rp(end=1.5)]}, "replacements[0].end"),
    ({"replaced_text": "x", "replacements": [_rp(type=None)]}, "replacements[0].type"),
    ({"replaced_text": "x", "replacements": [_rp(value=9)]}, "replacements[0].value"),
]


def _check(err: OpamiProtectError, path: str) -> None:
    assert str(err) == f"invalid detect response: {path}"
    assert SECRET not in str(err) and SECRET not in repr(err)
    assert err.__cause__ is None
    assert err.__context__ is None or err.__suppress_context__


@pytest.mark.parametrize(("extra", "path"), BAD_PH)
def test_bad_placeholders(extra: dict[str, Any], path: str) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        parse_detect_response(_base(**extra), output="placeholders")
    _check(ei.value, path)


@pytest.mark.parametrize(("extra", "path"), BAD_RP)
def test_bad_replacements(extra: dict[str, Any], path: str) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        parse_detect_response(_base(**extra), output="replace")
    _check(ei.value, path)


def test_common_error_wins() -> None:
    body = _base(model=5, placeholder_text=1, placeholders=1)
    with pytest.raises(OpamiProtectError) as ei:
        parse_detect_response(body, output="placeholders")
    assert str(ei.value) == "invalid detect response: model"


def test_input_not_mutated_and_fresh_lists() -> None:
    before = copy.deepcopy(BODY_ALL)
    r = parse_detect_response(BODY_ALL, output="placeholders")
    r2 = parse_detect_response(BODY_ALL, output="replace")
    assert BODY_ALL == before
    assert r.placeholders is not BODY_ALL["placeholders"]
    assert r2.replacements is not BODY_ALL["replacements"]


def test_value_semantics() -> None:
    p = Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "Ana Silva")
    q = Replacement(2, 11, "person.name.full", "Maria Lopes")
    for obj in (p, q):
        assert pickle.loads(pickle.dumps(obj)) == obj
        assert hash(copy.copy(obj)) == hash(obj)
        with pytest.raises(dataclasses.FrozenInstanceError):
            delattr(obj, "type")
    assert [f.name for f in dataclasses.fields(Placeholder)] == [
        "placeholder",
        "entity_id",
        "type",
        "text",
    ]
    assert [f.name for f in dataclasses.fields(Replacement)] == [
        "start",
        "end",
        "type",
        "value",
    ]


def test_reprs() -> None:
    p = Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "Ana Silva")
    q = Replacement(2, 11, "person.name.full", "Maria Lopes")
    assert repr(p) == "Placeholder(placeholder='[PERSON_1]', type='person.name.full')"
    assert repr(q) == "Replacement(start=2, end=11, type='person.name.full')"
    r1 = parse_detect_response(BODY_PLACEHOLDERS, output="placeholders")
    r2 = parse_detect_response(BODY_REPLACE, output="replace")
    r0 = parse_detect_response(BODY_ALL)
    assert repr(r1).endswith(", placeholder_text=<hidden>, placeholders=<2 placeholders>)")
    assert repr(r2).endswith(", replaced_text=<hidden>, replacements=<2 replacements>)")
    assert "placeholder" not in repr(r0) and "replace" not in repr(r0)
    one = parse_detect_response(
        _base(placeholder_text="x", placeholders=[_ph()]), output="placeholders"
    )
    assert "placeholders=<1 placeholder>)" in repr(one)
    for obj in (p, q, r1, r2):
        for s in (repr(obj), str(obj)):
            for bad in (
                "Ana Silva",
                "Rui Costa",
                "Maria Lopes",
                "Hugo",
                "person.name#1",
                "called",
            ):
                assert bad not in s


def test_exported() -> None:
    assert "Placeholder" in opami_protect.__all__
    assert "Replacement" in opami_protect.__all__
