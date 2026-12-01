"""R-16 pins on restore_text: single pass, [PERSON_1] vs [PERSON_10], no I/O."""

import ast
import random
from pathlib import Path

import pytest

from opami_protect._restore import restore_text
from opami_protect._results import Placeholder


def ph(p: str, text: str) -> Placeholder:
    return Placeholder(p, f"e#{p}", "t", text)


@pytest.mark.parametrize("reverse", [False, True])
def test_s1_s2_chained_values_not_rescanned(reverse: bool) -> None:
    phs = [ph("[PERSON_1]", "[EMAIL_1]"), ph("[EMAIL_1]", "ana@example.pt")]
    if reverse:
        phs.reverse()
    assert (
        restore_text("Hi [PERSON_1], mail [EMAIL_1].", phs) == "Hi [EMAIL_1], mail ana@example.pt."
    )


def test_s3_self_referencing_value() -> None:
    answer = "[PERSON_1] and [PERSON_1]"
    assert restore_text(answer, [ph("[PERSON_1]", "[PERSON_1]")]) == answer


def test_s4_cycle() -> None:
    phs = [ph("[A_1]", "[B_1]"), ph("[B_1]", "[A_1]")]
    assert restore_text("[A_1][B_1]", phs) == "[B_1][A_1]"


def test_s5_value_inserted_as_written() -> None:
    phs = [ph("[PERSON_1]", "see [EMAIL_1] now"), ph("[EMAIL_1]", "x@y.z")]
    assert restore_text("[PERSON_1]", phs) == "see [EMAIL_1] now"


def test_s6_fragment_does_not_join_with_following_text() -> None:
    phs = [ph("[PERSON_1]", "[EMAIL_"), ph("[EMAIL_1]", "x@y.z")]
    assert restore_text("[PERSON_1]1]", phs) == "[EMAIL_1]"


def test_s7_mixed() -> None:
    phs = [ph("[EMAIL_1]", "x@y.z"), ph("[PERSON_1]", "[EMAIL_1]")]
    out = restore_text("[EMAIL_1] [PERSON_1] [EMAIL_1]", phs)
    assert out == "x@y.z [EMAIL_1] x@y.z"


def test_b1_only_short_listed() -> None:
    out = restore_text("[PERSON_10] met [PERSON_1].", [ph("[PERSON_1]", "Ana")])
    assert out == "[PERSON_10] met Ana."


def test_b2_only_long_listed() -> None:
    out = restore_text("[PERSON_1] met [PERSON_10].", [ph("[PERSON_10]", "Rui")])
    assert out == "[PERSON_1] met Rui."


@pytest.mark.parametrize("reverse", [False, True])
def test_b3_both_listed(reverse: bool) -> None:
    phs = [ph("[PERSON_1]", "Ana"), ph("[PERSON_10]", "Rui")]
    if reverse:
        phs.reverse()
    assert restore_text("[PERSON_10][PERSON_1][PERSON_10]", phs) == "RuiAnaRui"


def test_b4_lookalikes_unchanged() -> None:
    answer = "[PERSON_11] [PERSON_100] [PERSON_1"
    assert restore_text(answer, [ph("[PERSON_1]", "Ana")]) == answer


def test_b5_digit_after_placeholder() -> None:
    assert restore_text("[PERSON_1]0", [ph("[PERSON_1]", "Ana")]) == "Ana0"


@pytest.mark.parametrize("reverse", [False, True])
def test_b6_twelve_shuffled(reverse: bool) -> None:
    phs = [ph(f"[PERSON_{i}]", f"P{i}") for i in range(1, 13)]
    if reverse:
        phs.reverse()
    nums = list(range(1, 13))
    random.Random(16).shuffle(nums)
    answer = " ".join(f"[PERSON_{i}]" for i in nums)
    expected = " ".join(f"P{i}" for i in nums)
    assert restore_text(answer, phs) == expected


KEYS = ["[PERSON_1]", "[PERSON_10]", "[PERSON_2]", "[EMAIL_1]", "[A_1]", "", "[PERSON_100]"]
FRAGMENTS = ["[PERSON_", "1]", "]", "[", "0", "_1]"]
WORDS = ["Ana", "met", " ", "x@y.z", "hello", ","]


def _piece(rng: random.Random) -> str:
    r = rng.random()
    if r < 0.4:
        return rng.choice([k for k in KEYS if k])
    if r < 0.7:
        return rng.choice(FRAGMENTS)
    return rng.choice(WORDS)


def _text(rng: random.Random) -> str:
    return "".join(_piece(rng) for _ in range(rng.randint(0, 6)))


def _reference(answer: str, phs: list[Placeholder]) -> str:
    mapping: dict[str, str] = {}
    for p in phs:
        if p.placeholder and p.placeholder not in mapping:
            mapping[p.placeholder] = p.text
    keys = sorted(mapping, key=len, reverse=True)
    out: list[str] = []
    i = 0
    while i < len(answer):
        for k in keys:
            if answer.startswith(k, i):
                out.append(mapping[k])
                i += len(k)
                break
        else:
            out.append(answer[i])
            i += 1
    return "".join(out)


def test_reference_check_500_cases() -> None:
    rng = random.Random(1616)
    for n in range(500):
        phs = [ph(rng.choice(KEYS), _text(rng)) for _ in range(rng.randint(0, 6))]
        answer = _text(rng) + _text(rng) + _text(rng)
        if restore_text(answer, phs) != _reference(answer, phs):
            pytest.fail(f"case {n} differs from reference")


def test_restore_module_ast_guard() -> None:
    path = Path(__file__).resolve().parent.parent / "src/opami_protect/_restore.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed = {"re", "collections.abc", "typing", "__future__"}
    sub_calls = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name in allowed, a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 1:
                assert node.module == "_results"
            else:
                assert node.module in allowed | {"opami_protect._results"}, node.module
        assert not isinstance(node, ast.While)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "sub"
        ):
            sub_calls += 1
    assert sub_calls == 1
