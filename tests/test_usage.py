"""Tests for Usage and parse_usage (TS-11)."""

import ast
import dataclasses
import decimal
from decimal import Decimal, DecimalTuple
from pathlib import Path

import httpx
import pytest

import opami_protect
from opami_protect import OpamiProtectError, Usage
from opami_protect._results import parse_usage

SECRET = "zz-distinctive-9137"


def test_parse_exact() -> None:
    u = parse_usage({"characters": 18, "cost_eur": "0.00001800"})
    assert u == Usage(characters=18, cost_eur=Decimal("0.00001800"))
    assert type(u.cost_eur) is Decimal
    assert str(u.cost_eur) == "0.00001800"
    assert u.cost_eur.as_tuple() == DecimalTuple(0, (1, 8, 0, 0), -8)
    assert type(u.characters) is int


def test_from_httpx_json() -> None:
    body = httpx.Response(200, content=b'{"characters":18,"cost_eur":"0.00001800"}').json()
    assert parse_usage(body) == Usage(characters=18, cost_eur=Decimal("0.00001800"))


@pytest.mark.parametrize("cost", ["0.00000000", "2.00000000", "1.00000001", "0.000018", "5"])
def test_str_kept(cost: str) -> None:
    got = parse_usage({"characters": 1, "cost_eur": cost}).cost_eur
    # Digits and exponent are kept. str(Decimal("0.00000000")) is "0E-8" in
    # Python, so compare the exact tuple; the text form for non-zero values.
    assert got.as_tuple() == Decimal(cost).as_tuple()
    if got != 0:
        assert str(got) == cost


def test_big_value_exact_under_low_precision() -> None:
    cost = "1701411834604692317316873037158.84105727"
    with decimal.localcontext() as ctx:
        ctx.prec = 3
        u = parse_usage({"characters": 1, "cost_eur": cost})
    assert str(u.cost_eur) == cost


def test_extra_keys_ignored() -> None:
    u = parse_usage({"characters": 1, "cost_eur": "1", "extra": [1]})
    assert u == Usage(characters=1, cost_eur=Decimal(1))


_MISSING = object()
BAD_COST: list[object] = [
    0.1, 1, True, None, _MISSING, "", " 0.1", "0.1\n", "-0.1", "+0.1", "1e-5",
    "NaN", "Infinity", "1_000.0", ".5", "5.", "٣.٠",
]  # fmt: skip
BAD_CHARS: list[object] = [18.0, "18", True, -1, None, _MISSING]


def _check(err: OpamiProtectError, message: str, value: object) -> None:
    assert str(err) == message
    if value is not _MISSING:
        assert SECRET not in str(err) + repr(err)
    assert err.__cause__ is None
    assert err.__suppress_context__ or err.__context__ is None


@pytest.mark.parametrize("bad", BAD_COST)
def test_bad_cost(bad: object) -> None:
    data: dict[str, object] = {"characters": 1}
    if bad is not _MISSING:
        data["cost_eur"] = bad
    with pytest.raises(OpamiProtectError) as ei:
        parse_usage(data)
    _check(ei.value, "invalid detect response: usage.cost_eur", bad)


def test_cost_usd_only_is_rejected() -> None:
    with pytest.raises(OpamiProtectError) as ei:
        parse_usage({"characters": 1, "cost_usd": "0.00001800"})
    _check(ei.value, "invalid detect response: usage.cost_eur", _MISSING)


def test_both_keys_reads_cost_eur_and_ignores_cost_usd() -> None:
    u = parse_usage({"characters": 1, "cost_eur": "0.5", "cost_usd": "9"})
    assert u == Usage(characters=1, cost_eur=Decimal("0.5"))


def test_bad_cost_value_not_leaked() -> None:
    with pytest.raises(OpamiProtectError) as ei:
        parse_usage({"characters": 1, "cost_eur": SECRET})
    _check(ei.value, "invalid detect response: usage.cost_eur", SECRET)


@pytest.mark.parametrize("bad", BAD_CHARS)
def test_bad_characters(bad: object) -> None:
    data: dict[str, object] = {"cost_eur": "1"}
    if bad is not _MISSING:
        data["characters"] = bad
    with pytest.raises(OpamiProtectError) as ei:
        parse_usage(data)
    _check(ei.value, "invalid detect response: usage.characters", bad)


@pytest.mark.parametrize("bad", [_MISSING, None, [SECRET], SECRET])
def test_bad_usage(bad: object) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        parse_usage(None if bad is _MISSING else bad)
    _check(ei.value, "invalid detect response: usage", bad)


def test_usage_frozen_and_hashable() -> None:
    u = Usage(characters=1, cost_eur=Decimal(1))
    with pytest.raises(dataclasses.FrozenInstanceError):
        u.characters = 2  # type: ignore[misc]
    v = Usage(characters=1, cost_eur=Decimal(1))
    assert u == v
    assert hash(u) == hash(v)


def test_exported() -> None:
    assert "Usage" in opami_protect.__all__


def test_no_float_in_the_money_code() -> None:
    # Money is never a binary float. A detection's score is a float on purpose, so
    # the check covers the code that holds and parses money: Usage and parse_usage.
    path = Path(__file__).parent.parent / "src" / "opami_protect" / "_results.py"
    tree = ast.parse(path.read_text())
    money = [
        node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef))
        and node.name in {"Usage", "parse_usage"}
    ]
    assert len(money) == 2
    for root in money:
        for node in ast.walk(root):
            assert not (isinstance(node, ast.Name) and node.id == "float")
    for node in ast.walk(tree):
        assert not (isinstance(node, ast.keyword) and node.arg == "parse_float")
