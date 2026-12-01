from __future__ import annotations

import itertools
import json

import pytest

from opami_protect._detect import build_detect_body, encode_json

SECRET = "SECRET-9f2c"
OPTIONAL: dict[str, object] = {
    "exclude": ["PERSON", "EMAIL"],
    "output": "replace",
    "seed": "s1",
    "locale": "en-US",
}


def test_base_case() -> None:
    body = build_detect_body("José lives here", model="protect-v1")
    assert body == {"model": "protect-v1", "text": "José lives here"}
    assert encode_json(body) == b'{"model":"protect-v1","text":"Jos\xc3\xa9 lives here"}'


@pytest.mark.parametrize("flags", list(itertools.product([False, True], repeat=4)))
def test_combinations(flags: tuple[bool, ...]) -> None:
    chosen = {k: v for (k, v), on in zip(OPTIONAL.items(), flags, strict=True) if on}
    body = build_detect_body("t", model="m", **chosen)
    assert set(body) == {"model", "text", *chosen}
    assert list(body) == ["model", "text", *chosen]
    for key, value in chosen.items():
        assert body[key] == value


@pytest.mark.parametrize("name", list(OPTIONAL))
def test_explicit_none_is_absent(name: str) -> None:
    body = build_detect_body("t", model="m", **{name: None})
    assert list(body) == ["model", "text"]


def test_exclude_shapes_and_copy() -> None:
    assert build_detect_body("t", model="m", exclude=[])["exclude"] == []
    assert build_detect_body("t", model="m", exclude=("A", "B", "A"))["exclude"] == ["A", "B", "A"]
    items = ["A"]
    body = build_detect_body("t", model="m", exclude=items)
    items.append("B")
    assert body["exclude"] == ["A"]


def test_pass_through_values() -> None:
    assert build_detect_body("t", model="m", output="detections")["output"] == "detections"
    assert build_detect_body("t", model="m", output="bogus")["output"] == "bogus"
    assert build_detect_body("t", model="m", seed="")["seed"] == ""
    assert build_detect_body("t", model="m", seed="x") == {"model": "m", "text": "t", "seed": "x"}
    assert build_detect_body("t", model="m", locale="xx-YY")["locale"] == "xx-YY"
    many = [f"E{i}" for i in range(51)]
    assert build_detect_body("t", model="m", exclude=many)["exclude"] == many
    big = "a" * (2 * 1024 * 1024)
    assert build_detect_body(big, model="m")["text"] == big


def test_raw_utf8_and_round_trip() -> None:
    body = build_detect_body("é😀", model="m")
    data = encode_json(body)
    assert b"\\u" not in data
    assert "é😀".encode() in data
    assert json.loads(data) == body
    assert b" " not in encode_json({"a": 1, "b": [1, 2]})


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"text": b"x", "model": "m"}, "text must be a str"),
        ({"text": None, "model": "m"}, "text must be a str"),
        ({"text": "t", "model": None}, "model must be a str"),
        ({"text": "t", "model": b"m"}, "model must be a str"),
        ({"text": "t", "model": "m", "exclude": "PERSON"}, "exclude must be a sequence of str"),
        ({"text": "t", "model": "m", "exclude": b"x"}, "exclude must be a sequence of str"),
        (
            {"text": "t", "model": "m", "exclude": bytearray(b"x")},
            "exclude must be a sequence of str",
        ),
        ({"text": "t", "model": "m", "exclude": [1]}, "exclude must be a sequence of str"),
        ({"text": "t", "model": "m", "exclude": {"A"}}, "exclude must be a sequence of str"),
        ({"text": "t", "model": "m", "exclude": [SECRET, 1]}, "exclude must be a sequence of str"),
        ({"text": "t", "model": "m", "exclude": 5}, "exclude must be a sequence of str"),
        ({"text": "t", "model": "m", "output": 1}, "output must be a str"),
        ({"text": "t", "model": "m", "seed": True}, "seed must be a str"),
        ({"text": "t", "model": "m", "seed": 1}, "seed must be a str"),
        ({"text": "t", "model": "m", "locale": [SECRET]}, "locale must be a str"),
    ],
)
def test_type_errors(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(TypeError) as info:
        build_detect_body(**kwargs)
    assert str(info.value) == message
    assert SECRET not in str(info.value)
    assert SECRET not in repr(info.value)


@pytest.mark.parametrize("which", ["text", "exclude"])
def test_lone_surrogate(which: str) -> None:
    bad = "secret\ud800text"
    if which == "text":
        body = build_detect_body(bad, model="m")
    else:
        body = build_detect_body("t", model="m", exclude=[bad])
    with pytest.raises(ValueError) as info:
        encode_json(body)
    err = info.value
    assert str(err) == "detect arguments contain a lone surrogate and cannot be sent as UTF-8"
    assert "secret" not in str(err)
    assert err.__cause__ is None
    assert err.__context__ is None
