"""Unit tests for opami_protect._stored.placeholders_from_stored."""

import ast
import copy
import dataclasses
import json
import logging
from pathlib import Path

import pytest

from opami_protect._results import Placeholder
from opami_protect._stored import PLACEHOLDER_KEYS, placeholders_from_stored
from tests._modes import PH_TEL

PH = [
    Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "José Silva"),
    Placeholder("[EMAIL_1]", "contact.email#1", "contact.email", "jose@example.pt"),
]
PH_TEL_DICT = {
    "placeholder": "[TELÉFONO_1]",
    "entity_id": "contact.phone#1",
    "type": "contact.phone",
    "text": "+34 600 000 000",
}
SECRET = "SECRET-17aa"
TOP = "placeholders must be a list of Placeholder objects or dicts, not "


def dicts() -> list[dict[str, str]]:
    return [dataclasses.asdict(x) for x in PH]


def good(**over: object) -> dict[str, object]:
    d: dict[str, object] = dataclasses.asdict(PH[0])
    d.update(over)
    return d


def test_placeholder_input_identity_and_fresh_list() -> None:
    out = placeholders_from_stored(PH)
    assert out == PH
    assert out is not PH
    assert all(a is b for a, b in zip(out, PH, strict=True))


def test_dicts_from_asdict() -> None:
    assert placeholders_from_stored(dicts()) == PH


def test_json_round_trip() -> None:
    assert placeholders_from_stored(json.loads(json.dumps(dicts()))) == PH
    assert placeholders_from_stored(json.loads(json.dumps(dicts(), ensure_ascii=False))) == PH


def test_tuple_and_generator() -> None:
    assert placeholders_from_stored(tuple(PH)) == PH
    assert placeholders_from_stored(x for x in dicts()) == PH


def test_extra_key_ignored() -> None:
    d = dicts()
    d[0]["label_lang"] = "pt"
    assert placeholders_from_stored(d) == PH


def test_key_order_accepted() -> None:
    d = [dict(reversed(list(x.items()))) for x in dicts()]
    assert placeholders_from_stored(d) == PH


def test_mixed_list_keeps_order() -> None:
    items = [PH[0], dicts()[1], PH_TEL_DICT, PH[1]]
    assert placeholders_from_stored(items) == [PH[0], PH[1], PH_TEL, PH[1]]


def test_empty() -> None:
    assert placeholders_from_stored([]) == []


def test_duplicates_and_empty_placeholder_kept_in_order() -> None:
    a = Placeholder("[P_1]", "e1", "t", "one")
    b = Placeholder("[P_1]", "e2", "t", "two")
    c = Placeholder("", "e3", "t", "three")
    out = placeholders_from_stored([a, dataclasses.asdict(b), c, a])
    assert out == [a, b, c, a]


def test_non_ascii_byte_for_byte() -> None:
    out = placeholders_from_stored([PH_TEL_DICT, dicts()[0]])
    assert out[0].placeholder.encode() == "[TELÉFONO_1]".encode()
    assert out[1].text.encode() == "José Silva".encode()
    decomposed = "[TELÉFONO_1]"
    d = dict(PH_TEL_DICT, placeholder=decomposed)
    got = placeholders_from_stored([d])[0].placeholder
    assert got == decomposed
    assert got.encode() == decomposed.encode()
    assert got != "[TELÉFONO_1]"


TOP_CASES = [
    ("[]", "str"),
    (b"[]", "bytes"),
    (bytearray(b"[]"), "bytearray"),
    (dicts()[0], "dict"),
    (None, "NoneType"),
    (5, "int"),
    (object(), "object"),
]


@pytest.mark.parametrize(("value", "name"), TOP_CASES)
def test_top_level_type(value: object, name: str) -> None:
    with pytest.raises(TypeError) as ei:
        placeholders_from_stored(value)
    assert str(ei.value) == TOP + name


ITEM = "placeholders[0] must be a Placeholder or a dict, not "
ERROR_CASES: list[tuple[list[object], type[Exception], str]] = [
    (["[PERSON_1]"], TypeError, ITEM + "str"),
    ([None], TypeError, ITEM + "NoneType"),
    ([("a", "b", "c", "d")], TypeError, ITEM + "tuple"),
    (
        [{k: v for k, v in good().items() if k != "text"}],
        ValueError,
        "placeholders[0] is missing 'text'",
    ),
    (
        [{k: v for k, v in good().items() if k != "placeholder"}],
        ValueError,
        "placeholders[0] is missing 'placeholder'",
    ),
    ([good(text=None)], TypeError, "placeholders[0].text must be a str, not NoneType"),
    ([good(text=5)], TypeError, "placeholders[0].text must be a str, not int"),
    (
        [good(entity_id=b"x")],
        TypeError,
        "placeholders[0].entity_id must be a str, not bytes",
    ),
    (
        [Placeholder("[P_1]", "e", "t", 5)],
        TypeError,
        "placeholders[0].text must be a str, not int",
    ),
    (
        [good(type=None, text=5)],
        TypeError,
        "placeholders[0].type must be a str, not NoneType",
    ),
    (
        [PH[0], good(placeholder=None)],
        TypeError,
        "placeholders[1].placeholder must be a str, not NoneType",
    ),
]


@pytest.mark.parametrize(("items", "exc", "message"), ERROR_CASES)
def test_error_rows(items: list[object], exc: type[Exception], message: str) -> None:
    with pytest.raises(exc) as ei:
        placeholders_from_stored(items)
    assert type(ei.value) is exc
    assert str(ei.value) == message
    assert ei.value.__cause__ is None
    assert ei.value.__context__ is None


def test_item_one_broken_names_index_one() -> None:
    bad = good()
    del bad["entity_id"]
    with pytest.raises(ValueError) as ei:
        placeholders_from_stored([PH[0], bad])
    assert str(ei.value) == "placeholders[1] is missing 'entity_id'"


def test_first_broken_key_wins() -> None:
    bad = good(text=None)
    del bad["placeholder"]
    with pytest.raises(ValueError) as ei:
        placeholders_from_stored([bad])
    assert str(ei.value) == "placeholders[0] is missing 'placeholder'"


@pytest.mark.parametrize(
    "bad",
    [
        {"entity_id": "e", "type": "t", "text": SECRET},
        {"placeholder": "[P_1]", "entity_id": "e", "type": None, "text": SECRET},
        {"placeholder": SECRET, "entity_id": "e", "type": "t", "text": None},
        {"placeholder": "[P_1]", "entity_id": SECRET, "type": "t", "text": 5},
        {"placeholder": "[P_1]", "entity_id": "e", "type": SECRET},
    ],
)
def test_no_value_in_error(bad: dict[str, object]) -> None:
    with pytest.raises((TypeError, ValueError)) as ei:
        placeholders_from_stored([bad])
    assert SECRET not in str(ei.value)
    assert SECRET not in repr(ei.value)
    assert ei.value.__cause__ is None
    assert ei.value.__context__ is None


def test_secret_in_bad_item_not_leaked() -> None:
    with pytest.raises(TypeError) as ei:
        placeholders_from_stored([SECRET])
    assert SECRET not in str(ei.value) + repr(ei.value)


def test_not_mutated() -> None:
    items: list[object] = [PH[0], *dicts(), PH_TEL_DICT]
    before = copy.deepcopy(items)
    out = placeholders_from_stored(items)
    assert items == before
    assert out is not items


def test_no_logging(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        placeholders_from_stored(PH)
        placeholders_from_stored(dicts())
        with pytest.raises(TypeError):
            placeholders_from_stored(None)
    assert caplog.records == []


def test_keys_constant() -> None:
    assert PLACEHOLDER_KEYS == ("placeholder", "entity_id", "type", "text")


def test_source_guard() -> None:
    path = Path(__file__).parent.parent / "src" / "opami_protect" / "_stored.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed = {"collections.abc", "typing", "__future__"}
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Import), "plain import not allowed"
        if isinstance(node, ast.ImportFrom):
            if node.level == 1:
                assert node.module in {"_results", "_labels"}
            elif node.level == 0:
                assert node.module in allowed | {"opami_protect._results", "opami_protect._labels"}
            else:
                raise AssertionError("bad relative import")
        if isinstance(node, ast.Call):
            assert all(kw.arg is not None for kw in node.keywords), "** in call"
            if isinstance(node.func, ast.Attribute):
                assert node.func.attr != "items"
            if isinstance(node.func, ast.Name):
                assert node.func.id != "setattr"
