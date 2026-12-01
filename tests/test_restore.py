"""Unit tests for opami_protect._restore.restore_text."""

import ast
import logging
from pathlib import Path

import pytest

from opami_protect import _restore
from opami_protect._restore import restore_text
from opami_protect._results import Placeholder

PH = [
    Placeholder("[PERSON_1]", "person.name#1", "person.name.full", "José Silva"),
    Placeholder("[EMAIL_1]", "contact.email#1", "contact.email", "jose@example.pt"),
]


def ph(key: str, text: str) -> Placeholder:
    return Placeholder(key, "e#1", "t", text)


def test_restores_example() -> None:
    answer = "Dear [PERSON_1], we wrote to [EMAIL_1]. Thanks, [PERSON_1]!"
    assert (
        restore_text(answer, PH)
        == "Dear José Silva, we wrote to jose@example.pt. Thanks, José Silva!"
    )


@pytest.mark.parametrize("answer", ["no placeholders here", "", "[PERSON_1]"])
def test_empty_placeholder_list_unchanged(answer: str) -> None:
    assert restore_text(answer, []) == answer


@pytest.mark.parametrize("answer", ["no placeholders here", ""])
def test_nothing_to_restore_unchanged(answer: str) -> None:
    assert restore_text(answer, PH) == answer


def test_unknown_placeholder_stays() -> None:
    assert restore_text("Hi [PERSON_9] and [PERSON_1].", PH) == ("Hi [PERSON_9] and José Silva.")


@pytest.mark.parametrize(
    "answer", ["[person_1]", "[ PERSON_1 ]", "PERSON_1", "[PERSON_1", "[PESSOA_1]"]
)
def test_exact_match_only(answer: str) -> None:
    assert restore_text(answer, PH) == answer


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("[PERSON_1][EMAIL_1]", "José Silvajose@example.pt"),
        ("[PERSON_1] x", "José Silva x"),
        ("x [EMAIL_1]", "x jose@example.pt"),
        ("[PERSON_1]", "José Silva"),
    ],
)
def test_positions(answer: str, expected: str) -> None:
    assert restore_text(answer, PH) == expected
    assert restore_text(answer, list(reversed(PH))) == expected


@pytest.mark.parametrize("value", [r"C:\Users\1", r"\g<0>", "$1", "a\\b", "line1\nline2"])
def test_values_inserted_verbatim(value: str) -> None:
    assert restore_text("a [X_1] b", [ph("[X_1]", value)]) == f"a {value} b"


def test_placeholder_is_escaped() -> None:
    p = [ph("[A.B_1]", "real")]
    assert restore_text("[A.B_1]", p) == "real"
    assert restore_text("[AXB_1]", p) == "[AXB_1]"


def test_longest_key_wins() -> None:
    p = [ph("[X]", "short"), ph("[X]Y", "long")]
    assert restore_text("[X]Y", p) == "long"
    assert restore_text("[X]Y", list(reversed(p))) == "long"


def test_single_pass_no_rescan() -> None:
    p = [ph("[A_1]", "[B_1]"), ph("[B_1]", "boom")]
    assert restore_text("[A_1]", p) == "[B_1]"


def test_duplicate_first_wins() -> None:
    p = [ph("[A_1]", "first"), ph("[A_1]", "second")]
    assert restore_text("[A_1]", p) == "first"


def test_empty_placeholder_ignored() -> None:
    assert restore_text("abc", [ph("", "X")]) == "abc"
    assert restore_text("a [A_1]", [ph("", "X"), ph("[A_1]", "v")]) == "a v"


@pytest.mark.parametrize(
    ("bad", "name"), [(None, "NoneType"), (b"[PERSON_1]", "bytes"), (123, "int")]
)
def test_type_error(bad: object, name: str) -> None:
    with pytest.raises(TypeError) as exc:
        restore_text(bad, PH)  # type: ignore[arg-type]
    assert str(exc.value) == f"answer must be a str, not {name}"


def test_input_not_mutated_and_no_logging(caplog: pytest.LogCaptureFixture) -> None:
    before = list(PH)
    with caplog.at_level(logging.DEBUG):
        restore_text("[PERSON_1]", PH)
    assert PH == before
    assert caplog.records == []


def test_source_guard() -> None:
    src = Path(_restore.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    assert "IGNORECASE" not in src
    assert "re.I" not in src.replace("re.IGNORECASE", "")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not {a.name for a in node.names} & {"unicodedata", "logging"}
        if isinstance(node, ast.ImportFrom):
            assert node.module not in {"unicodedata", "logging"}
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "sub"
        ):
            assert isinstance(node.args[1], (ast.Lambda, ast.Name))
