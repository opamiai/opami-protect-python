"""Standalone restore(text, placeholders) matches Protected.from_placeholders(...).restore."""

import dataclasses
import inspect
import json
import logging
import random
import typing
from collections.abc import Iterable, Mapping
from typing import Any

import pytest

import opami_protect
from opami_protect import (
    AsyncOpamiProtect,
    LabelTable,
    OpamiProtect,
    Placeholder,
    Protected,
    restore,
)
from opami_protect import _protect as protect_module
from opami_protect._restore import restore_text
from tests.test_from_placeholders import (
    ANSWER,
    EXPECTED,
    PH,
    _random_answer,
    _random_list,
    as_json,
    block_network,
)
from tests.test_stored_placeholders import ERROR_CASES, TOP_CASES


def _outcome(call: typing.Callable[[], object]) -> tuple[type[BaseException] | None, str]:
    try:
        call()
    except Exception as e:
        return type(e), str(e)
    return None, ""


def test_seeded_equivalence() -> None:
    rng = random.Random(3434)
    for case in range(500):
        items = _random_list(rng)
        answer = _random_answer(rng, items)
        want = Protected.from_placeholders(items).restore(answer)
        assert restore(answer, items) == want == restore_text(answer, items), f"case {case}"
        assert restore(answer, as_json(items)) == want, f"case {case} json"


def test_shapes() -> None:
    dicts = [dataclasses.asdict(x) for x in PH]
    assert restore(ANSWER, PH) == EXPECTED
    assert restore(ANSWER, tuple(PH)) == EXPECTED
    assert restore(ANSWER, (x for x in PH)) == EXPECTED
    assert restore(ANSWER, dicts) == EXPECTED
    assert restore(ANSWER, as_json(PH)) == EXPECTED
    assert restore(ANSWER, [PH[0], dicts[1]]) == EXPECTED
    assert restore(ANSWER, [{**d, "extra": 1} for d in dicts]) == EXPECTED
    assert restore(ANSWER, []) == ANSWER
    assert restore("", PH) == ""


@pytest.mark.parametrize(("bad", "_name"), TOP_CASES)
def test_error_parity_top_level(bad: Any, _name: str) -> None:
    got = _outcome(lambda: restore(ANSWER, bad))
    want = _outcome(lambda: Protected.from_placeholders(bad).restore(ANSWER))
    assert got == want
    assert got[0] is not None


@pytest.mark.parametrize(("bad", "_exc", "_msg"), ERROR_CASES)
def test_error_parity_items(bad: Any, _exc: type[Exception], _msg: str) -> None:
    got = _outcome(lambda: restore(ANSWER, bad))
    want = _outcome(lambda: Protected.from_placeholders(bad).restore(ANSWER))
    assert got == want
    assert got[0] is not None


def test_error_parity_missing_entity_id() -> None:
    bad = [{"placeholder": "[PERSON_1]", "text": "x"}]
    got = _outcome(lambda: restore(ANSWER, bad))
    assert got == (ValueError, "placeholders[0] is missing 'entity_id'")
    assert got == _outcome(lambda: Protected.from_placeholders(bad).restore(ANSWER))


@pytest.mark.parametrize("bad", [None, b"x", 5])
def test_error_parity_bad_text(bad: Any) -> None:
    got = _outcome(lambda: restore(bad, PH))
    want = _outcome(lambda: Protected.from_placeholders(PH).restore(bad))
    assert got == want
    assert got[0] is TypeError
    assert got[1].startswith("answer must be a str")


def test_bad_list_is_checked_before_text() -> None:
    with pytest.raises(TypeError) as ei:
        restore(typing.cast(Any, None), typing.cast(Any, "[]"))
    with pytest.raises(TypeError) as want:
        Protected.from_placeholders(typing.cast(Any, "[]"))
    assert str(ei.value) == str(want.value)


def test_python_rule_not_js_rule() -> None:
    assert restore("call PERSON", [Placeholder("PERSON", "e", "t", "Ana")]) == "call Ana"


def test_local(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    stored = json.dumps([dataclasses.asdict(x) for x in PH])
    monkeypatch.delenv("OPAMI_API_KEY", raising=False)

    def no_client(*args: object, **kwargs: object) -> None:
        raise AssertionError("client used")

    monkeypatch.setattr(OpamiProtect, "__init__", no_client)
    monkeypatch.setattr(AsyncOpamiProtect, "__init__", no_client)
    items = json.loads(stored)
    before = json.loads(stored)
    with monkeypatch.context() as m, caplog.at_level(logging.DEBUG):
        block_network(m)
        assert restore(ANSWER, items) == EXPECTED
    assert caplog.records == []
    assert items == before


def test_public_surface() -> None:
    assert "restore" in opami_protect.__all__
    assert opami_protect.restore is protect_module.restore
    assert not inspect.iscoroutinefunction(restore)
    params = list(inspect.signature(restore).parameters.values())
    assert [p.name for p in params] == ["text", "placeholders"]
    for p in params:
        assert p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert p.default is inspect.Parameter.empty
    assert typing.get_type_hints(restore) == {
        "text": str,
        "placeholders": Iterable[Placeholder | Mapping[str, object]]
        | Mapping[str, object]
        | LabelTable,
        "return": str,
    }
    assert restore(text=ANSWER, placeholders=PH) == EXPECTED


def test_docstring() -> None:
    doc = restore.__doc__ or ""
    for phrase in (
        "from_placeholders",
        "no network call",
        "API key",
        "as carefully as the original text",
    ):
        assert phrase in doc
