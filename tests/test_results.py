"""Tests for Detection, DetectResult and parse_detect_response (TS-10)."""

import copy
import dataclasses
import pickle
from decimal import Decimal
from typing import Any

import pytest

import opami_protect
from opami_protect import Detection, DetectResult, OpamiProtectError, Usage
from opami_protect._results import parse_detect_response

from ._offset_cases import OFFSET_CASES

SECRET = "SECRET-9f2c"
JOSE = "Jos\u00e9"
R10_TEXT = f"{JOSE} lives in Faro"


def _det(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "text": JOSE,
        "type": "person.name.first",
        "start": 0,
        "end": 4,
        "entity_id": "person.name#1",
    }
    d.update(over)
    return d


def _body(**over: Any) -> dict[str, Any]:
    b: dict[str, Any] = {
        "request_id": "r1",
        "model": "protect-v1",
        "detections": [_det()],
        "usage": {"characters": 18, "cost_eur": "0.00001800"},
    }
    b.update(over)
    return b


def _fail(body: object, message: str) -> None:
    with pytest.raises(OpamiProtectError) as exc:
        parse_detect_response(body)
    err = exc.value
    assert str(err) == f"invalid detect response: {message}"
    assert err.__cause__ is None
    assert err.__context__ is None
    assert SECRET not in str(err)
    assert SECRET not in repr(err)


def test_r10_base_case() -> None:
    result = parse_detect_response(_body())
    d = result.detections[0]
    assert d == Detection(
        text=JOSE, type="person.name.first", start=0, end=4, entity_id="person.name#1"
    )
    assert type(d.start) is int
    assert type(d.end) is int
    assert R10_TEXT[d.start : d.end] == d.text
    assert result.request_id == "r1"
    assert result.model == "protect-v1"
    assert result.usage == Usage(characters=18, cost_eur=Decimal("0.00001800"))


@pytest.mark.parametrize(("text", "length", "spans", "wrong", "unit"), OFFSET_CASES)
def test_code_point_table(
    text: str,
    length: int,
    spans: list[tuple[str, int, int]],
    wrong: list[int],
    unit: str,
) -> None:
    assert len(text) == length
    body = _body(
        detections=[
            _det(text=t, start=s, end=e, entity_id=f"e#{i}") for i, (t, s, e) in enumerate(spans)
        ]
    )
    result = parse_detect_response(body)
    assert [(d.text, d.start, d.end) for d in result.detections] == spans
    for d in result.detections:
        assert text[d.start : d.end] == d.text
    # The row would fail if the SDK converted offsets to UTF-16 or UTF-8.
    codec = "utf-16-le" if unit == "u16" else "utf-8"
    width = 2 if unit == "u16" else 1

    def convert(k: int) -> int:
        return len(text[:k].encode(codec)) // width

    converted = [convert(s) for _, s, _ in spans]
    assert converted == wrong
    last = spans[-1]
    assert (convert(last[1]), convert(last[2])) != (last[1], last[2])


def test_kept_as_sent() -> None:
    dets = [
        _det(text="b", start=5, end=6, entity_id="x#1"),
        _det(text="a", start=0, end=3, entity_id="x#1"),
        _det(text="ab", start=2, end=6, type="unknown", entity_id="unknown#1"),
    ]
    result = parse_detect_response(_body(detections=dets))
    assert [(d.start, d.end) for d in result.detections] == [(5, 6), (0, 3), (2, 6)]
    assert [d.entity_id for d in result.detections] == ["x#1", "x#1", "unknown#1"]
    assert result.detections[2].type == "unknown"
    assert "<3 detections>" in repr(result)


def test_empty_list() -> None:
    assert parse_detect_response(_body(detections=[])).detections == []


def test_extra_keys_ignored() -> None:
    body = _body(extra=1, placeholder_text=SECRET, placeholders=[])
    body["detections"] = [_det(more=SECRET)]
    assert parse_detect_response(body) == parse_detect_response(_body())


@pytest.mark.parametrize("body", [[], None, "x", 1])
def test_body_not_object(body: object) -> None:
    _fail(body, "body")


@pytest.mark.parametrize("key", ["request_id", "model"])
@pytest.mark.parametrize("bad", ["__missing__", None, 1])
def test_top_level_str_fields(key: str, bad: object) -> None:
    body = _body()
    if bad == "__missing__":
        del body[key]
    else:
        body[key] = bad
    _fail(body, key)


def test_secret_in_request_id_type() -> None:
    _fail(_body(request_id=[SECRET]), "request_id")
    _fail(_body(model={"a": SECRET}), "model")


@pytest.mark.parametrize("bad", ["__missing__", None, {}, "x"])
def test_detections_not_list(bad: object) -> None:
    body = _body()
    if bad == "__missing__":
        del body["detections"]
    else:
        body["detections"] = bad
    _fail(body, "detections")


@pytest.mark.parametrize("item", [None, "x", 1, []])
def test_detection_not_object(item: object) -> None:
    _fail(_body(detections=[_det(), item]), "detections[1]")


@pytest.mark.parametrize("key", ["text", "type", "start", "end", "entity_id"])
def test_detection_key_missing(key: str) -> None:
    d = _det(text=SECRET)
    del d[key]
    _fail(_body(detections=[d]), f"detections[0].{key}")


@pytest.mark.parametrize("key", ["text", "type", "entity_id"])
@pytest.mark.parametrize("bad", [None, 1, ["x"]])
def test_detection_str_wrong_type(key: str, bad: object) -> None:
    _fail(_body(detections=[_det(**{key: bad})]), f"detections[0].{key}")


@pytest.mark.parametrize("key", ["start", "end"])
@pytest.mark.parametrize("bad", [True, 4.0, "4", SECRET, None])
def test_detection_int_wrong_type(key: str, bad: object) -> None:
    _fail(_body(detections=[_det(**{key: bad})]), f"detections[0].{key}")


def test_offset_ranges() -> None:
    _fail(_body(detections=[_det(start=-1)]), "detections[0].start")
    _fail(_body(detections=[_det(start=5, end=4, text=SECRET)]), "detections[0].end")
    ok = parse_detect_response(_body(detections=[_det(start=4, end=4)]))
    assert ok.detections[0].end == 4


def test_index_in_path() -> None:
    _fail(_body(detections=[_det(), _det(start=True)]), "detections[1].start")


def test_usage_wiring() -> None:
    _fail(_body(usage={"characters": 18, "cost_eur": 0.000018}), "usage.cost_eur")


def test_frozen_kw_only_pickle() -> None:
    result = parse_detect_response(_body())
    d = result.detections[0]
    loose_result: Any = result
    loose_d: Any = d
    loose_cls: Any = Detection
    with pytest.raises(dataclasses.FrozenInstanceError):
        loose_result.request_id = "x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        loose_d.start = 1
    with pytest.raises(TypeError):
        loose_cls("x", "t", 0, 1, "e")
    assert pickle.loads(pickle.dumps(result)) == result


def test_equality() -> None:
    assert parse_detect_response(_body()) == parse_detect_response(_body())
    other = _body(detections=[_det(text="Other")])
    assert parse_detect_response(_body()) != parse_detect_response(other)


def test_repr_safe() -> None:
    result = parse_detect_response(_body())
    d = result.detections[0]
    assert repr(d) == "Detection(type='person.name.first', start=0, end=4, score=1.0)"
    assert repr(result) == (
        "DetectResult(request_id='r1', model='protect-v1', detections=<1 detection>, "
        "usage=Usage(characters=18, cost_eur=Decimal('0.00001800')))"
    )
    two = parse_detect_response(_body(detections=[_det(), _det()]))
    assert "<2 detections>" in repr(two)
    for obj in (d, result, two):
        for s in (repr(obj), str(obj)):
            assert JOSE not in s
            assert "person.name#1" not in s


def test_no_mutation_fresh_list() -> None:
    body = _body()
    before = copy.deepcopy(body)
    result = parse_detect_response(body)
    assert body == before
    assert result.detections is not body["detections"]


def test_exports() -> None:
    assert opami_protect.DetectResult is DetectResult
    assert opami_protect.Detection is Detection
    assert "DetectResult" in opami_protect.__all__
    assert "Detection" in opami_protect.__all__
    assert "parse_detect_response" not in opami_protect.__all__


# --- score and model_ms ------------------------------------------------------


def test_score_and_model_ms_are_read() -> None:
    result = parse_detect_response(_body(detections=[_det(score=0.9731)], model_ms=12))
    assert result.detections[0].score == 0.9731
    assert result.model_ms == 12
    assert repr(result).endswith(", model_ms=12)")


@pytest.mark.parametrize("score", [1, 0, 1.0])
def test_score_accepts_whole_numbers(score: object) -> None:
    d = parse_detect_response(_body(detections=[_det(score=score)])).detections[0]
    assert d.score == float(score)  # type: ignore[arg-type]
    assert isinstance(d.score, float)


def test_older_api_without_the_fields() -> None:
    result = parse_detect_response(_body())
    assert result.detections[0].score == 1.0
    assert result.model_ms is None
    assert "model_ms" not in repr(result)


@pytest.mark.parametrize("bad", [None, "0.9", True, -0.1, 1.5, float("nan"), float("inf")])
def test_bad_score(bad: object) -> None:
    _fail(_body(detections=[_det(score=bad)]), "detections[0].score")


@pytest.mark.parametrize("bad", [None, "12", True, -1, 1.5])
def test_bad_model_ms(bad: object) -> None:
    _fail(_body(model_ms=bad), "model_ms")
