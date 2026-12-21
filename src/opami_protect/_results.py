"""Typed result objects and the pure parsers that build them."""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from opami_protect._errors import OpamiProtectError
from opami_protect._labels import LabelEntry, LabelTable

_COST_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")


@dataclass(frozen=True)
class Usage:
    """What a detect call used.

    ``characters`` is the number of characters billed. ``cost_eur`` is the
    price in euros, exact: keep it a
    Decimal; converting it to a binary floating-point number loses digits.
    """

    characters: int
    cost_eur: Decimal


def invalid_response(field: str) -> OpamiProtectError:
    """Build the error for a malformed detect response; never includes the value."""
    return OpamiProtectError(f"invalid detect response: {field}")


def parse_usage(value: object) -> Usage:
    """Read the ``usage`` object of a detect response; extra keys are ignored."""
    if not isinstance(value, dict):
        raise invalid_response("usage")
    characters = value.get("characters")
    if not isinstance(characters, int) or isinstance(characters, bool) or characters < 0:
        raise invalid_response("usage.characters")
    cost = value.get("cost_eur")
    if not isinstance(cost, str) or _COST_RE.fullmatch(cost) is None:
        raise invalid_response("usage.cost_eur")
    return Usage(characters=characters, cost_eur=Decimal(cost))


@dataclass(frozen=True, kw_only=True)
class Detection:
    """One private or sensitive detail found in the submitted text.

    ``start`` and ``end`` are zero-based, end-exclusive Unicode code points,
    the same as Python ``str`` indexing, so ``text[d.start:d.end] == d.text``
    for the text passed to ``detect``. They are not byte or UTF-16 offsets.
    ``type == "unknown"`` marks an untyped span. ``entity_id`` is opaque and
    only meaningful within one response.

    ``score`` is the model's confidence in this detection, from 0 to 1. It is
    not calibrated: 0.95 does not mean right 95% of the time, so choose a
    cut-off from your own data. It is exactly 1 where the model gives no score
    (checksum-validated values such as an IBAN, rule matches, untyped spans,
    label-table matches), and also when the API is older than the score.
    """

    text: str = field(repr=False)
    type: str
    start: int
    end: int
    entity_id: str = field(repr=False)
    score: float = 1.0


@dataclass(frozen=True)
class Placeholder:
    """One placeholder in ``placeholder_text`` (``output="placeholders"``).

    ``text`` is the real first mention of the private detail, so store it
    carefully; it is hidden from ``repr``. ``entity_id`` is opaque.
    """

    placeholder: str
    entity_id: str = field(repr=False)
    type: str
    text: str = field(repr=False)


@dataclass(frozen=True)
class Replacement:
    """One substitution in ``replaced_text`` (``output="replace"``).

    ``start`` and ``end`` are zero-based, end-exclusive Unicode code points in
    the submitted text, not in ``replaced_text``.
    """

    start: int
    end: int
    type: str
    value: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class DetectResult:
    """The parsed result of a detect call.

    Fields: ``request_id``, ``model``, ``detections`` (in the API's order),
    ``usage`` and ``model_ms``: the time the model itself took, in whole
    milliseconds (no queue, billing or network; ``None`` if the API did not
    send it). With ``output="placeholders"`` also ``placeholder_text`` and
    ``placeholders``, and ``labels`` (the updated label table) when the call sent
    ``labels``; with ``output="replace"`` also ``replaced_text`` and
    ``replacements``. Fields of other modes are ``None``. The repr shows
    counts, never the detected text.
    """

    request_id: str
    model: str
    detections: list[Detection]
    usage: Usage
    placeholder_text: str | None = None
    placeholders: list[Placeholder] | None = None
    replaced_text: str | None = None
    replacements: list[Replacement] | None = None
    labels: LabelTable | None = None
    model_ms: int | None = None

    def __repr__(self) -> str:
        n = len(self.detections)
        noun = "detection" if n == 1 else "detections"
        extra = ""
        if self.placeholders is not None:
            m = len(self.placeholders)
            word = "placeholder" if m == 1 else "placeholders"
            extra += f", placeholder_text=<hidden>, placeholders=<{m} {word}>"
        if self.replacements is not None:
            m = len(self.replacements)
            word = "replacement" if m == 1 else "replacements"
            extra += f", replaced_text=<hidden>, replacements=<{m} {word}>"
        if self.labels is not None:
            m = len(self.labels.entries)
            extra += f", labels=<{m} {'entry' if m == 1 else 'entries'}>"
        return (
            f"DetectResult(request_id={self.request_id!r}, model={self.model!r}, "
            f"detections=<{n} {noun}>, usage={self.usage!r}{extra}{_ms(self.model_ms)})"
        )


def _ms(model_ms: int | None) -> str:
    """The repr tail for ``model_ms``: empty when the API did not send it."""
    return "" if model_ms is None else f", model_ms={model_ms}"


def _parse_detection(item: object, path: str) -> Detection:
    if not isinstance(item, dict):
        raise invalid_response(path)
    text = item.get("text")
    if not isinstance(text, str):
        raise invalid_response(f"{path}.text")
    kind = item.get("type")
    if not isinstance(kind, str):
        raise invalid_response(f"{path}.type")
    start = item.get("start")
    if not isinstance(start, int) or isinstance(start, bool) or start < 0:
        raise invalid_response(f"{path}.start")
    end = item.get("end")
    if not isinstance(end, int) or isinstance(end, bool) or end < start:
        raise invalid_response(f"{path}.end")
    entity_id = item.get("entity_id")
    if not isinstance(entity_id, str):
        raise invalid_response(f"{path}.entity_id")
    score = item.get("score", 1.0)
    if (
        not isinstance(score, (int, float))
        or isinstance(score, bool)
        or not math.isfinite(score)
        or not 0 <= score <= 1
    ):
        raise invalid_response(f"{path}.score")
    return Detection(
        text=text, type=kind, start=start, end=end, entity_id=entity_id, score=float(score)
    )


def parse_model_ms(data: dict[object, object]) -> int | None:
    """Read ``model_ms`` of a detect body: a whole number of milliseconds, or None if absent."""
    if "model_ms" not in data:
        return None
    value = data["model_ms"]
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise invalid_response("model_ms")
    return value


def total_model_ms(values: Iterable[int | None]) -> int | None:
    """The model time of several calls: their sum, or None if any call did not report it."""
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _str_field(item: dict[object, object], key: str, path: str) -> str:
    value = item.get(key)
    if not isinstance(value, str):
        raise invalid_response(f"{path}.{key}")
    return value


def _parse_placeholder(item: object, path: str) -> Placeholder:
    if not isinstance(item, dict):
        raise invalid_response(path)
    return Placeholder(
        placeholder=_str_field(item, "placeholder", path),
        entity_id=_str_field(item, "entity_id", path),
        type=_str_field(item, "type", path),
        text=_str_field(item, "text", path),
    )


def _parse_replacement(item: object, path: str) -> Replacement:
    if not isinstance(item, dict):
        raise invalid_response(path)
    start = item.get("start")
    if not isinstance(start, int) or isinstance(start, bool) or start < 0:
        raise invalid_response(f"{path}.start")
    end = item.get("end")
    if not isinstance(end, int) or isinstance(end, bool) or end < start:
        raise invalid_response(f"{path}.end")
    return Replacement(
        start=start,
        end=end,
        type=_str_field(item, "type", path),
        value=_str_field(item, "value", path),
    )


def parse_labels(value: object) -> LabelTable:
    """Read the ``labels`` object of a detect response (a malformed one is an invalid response)."""
    if not isinstance(value, dict):
        raise invalid_response("labels")
    language = value.get("language")
    if not isinstance(language, str):
        raise invalid_response("labels.language")
    raw = value.get("entries")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise invalid_response("labels.entries")
    entries: list[LabelEntry] = []
    for i, item in enumerate(raw):
        path = f"labels.entries[{i}]"
        if not isinstance(item, dict):
            raise invalid_response(path)
        placeholder = item.get("placeholder")
        if not isinstance(placeholder, str):
            raise invalid_response(f"{path}.placeholder")
        text = item.get("text")
        if not isinstance(text, str):
            raise invalid_response(f"{path}.text")
        kind = item.get("type")
        if kind is not None and not isinstance(kind, str):
            raise invalid_response(f"{path}.type")
        entries.append(LabelEntry(placeholder=placeholder, text=text, type=kind))
    return LabelTable(language=language, entries=entries)


def parse_detect_response(data: object, *, output: str | None = None) -> DetectResult:
    """Build a DetectResult from a decoded detect body; offsets pass through.

    Only the fields of the requested ``output`` mode are read.
    """
    if not isinstance(data, dict):
        raise invalid_response("body")
    request_id = data.get("request_id")
    if not isinstance(request_id, str):
        raise invalid_response("request_id")
    model = data.get("model")
    if not isinstance(model, str):
        raise invalid_response("model")
    raw = data.get("detections")
    if not isinstance(raw, list):
        raise invalid_response("detections")
    detections = [_parse_detection(item, f"detections[{i}]") for i, item in enumerate(raw)]
    usage = parse_usage(data.get("usage"))
    model_ms = parse_model_ms(data)
    if output == "placeholders":
        placeholder_text = data.get("placeholder_text")
        if not isinstance(placeholder_text, str):
            raise invalid_response("placeholder_text")
        raw_ph = data.get("placeholders")
        if not isinstance(raw_ph, list):
            raise invalid_response("placeholders")
        placeholders = [
            _parse_placeholder(item, f"placeholders[{i}]") for i, item in enumerate(raw_ph)
        ]
        labels = parse_labels(data["labels"]) if "labels" in data else None
        return DetectResult(
            request_id=request_id,
            model=model,
            detections=detections,
            usage=usage,
            placeholder_text=placeholder_text,
            placeholders=placeholders,
            labels=labels,
            model_ms=model_ms,
        )
    if output == "replace":
        replaced_text = data.get("replaced_text")
        if not isinstance(replaced_text, str):
            raise invalid_response("replaced_text")
        raw_rp = data.get("replacements")
        if not isinstance(raw_rp, list):
            raise invalid_response("replacements")
        replacements = [
            _parse_replacement(item, f"replacements[{i}]") for i, item in enumerate(raw_rp)
        ]
        return DetectResult(
            request_id=request_id,
            model=model,
            detections=detections,
            usage=usage,
            replaced_text=replaced_text,
            replacements=replacements,
            model_ms=model_ms,
        )
    return DetectResult(
        request_id=request_id, model=model, detections=detections, usage=usage, model_ms=model_ms
    )
