"""The client-held placeholder map of a session (TS-42 §4).

Pure and deterministic: no I/O, no logging, no clock, no randomness. Merges
the placeholder responses of the parts of one text into one map whose labels
stay stable across every text the session protects.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from opami_protect._results import Detection, Placeholder, Usage, invalid_response

if TYPE_CHECKING:
    from opami_protect._protect import Protected

LABEL_RE: Final = re.compile(r"^\[([A-Z][A-Z0-9_]*)_([1-9][0-9]*)\]$")
"""A placeholder label ``[LAB_n]``; group 1 is ``LAB``, group 2 is ``n``."""

_Key = tuple[str, str]

STATE_VERSION: Final = 1
"""The ``version`` of the JSON shape written by ``SessionMap.to_state``."""


def parse_label(label: str) -> tuple[str, int] | None:
    """Return ``(LAB, n)`` for a label ``[LAB_n]``, or ``None`` if it does not match."""
    m = LABEL_RE.fullmatch(label)
    if m is None:
        return None
    return m.group(1), int(m.group(2))


def is_edge_span(text: str, s: int, e: int, start: int, end: int) -> bool:
    """Whether a span may have been cut by an inner border of its part ``[s, e)``.

    ``start`` and ``end`` are local to the part. Only whitespace (or nothing)
    between the span and an inner border counts; the text's outer borders
    (``0`` and ``len(text)``) never make an edge span.
    """
    if e < len(text):
        tail = text[s + end : e]
        if tail == "" or tail.isspace():
            return True
    if s > 0:
        head = text[s : s + start]
        if head == "" or head.isspace():
            return True
    return False


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    type: str
    text: str
    part: int
    entity_id: str
    edge: bool
    score: float = 1.0


@dataclass(frozen=True, kw_only=True)
class Merged:
    """The merged result of one text: session labels in full-text offsets."""

    text: str
    placeholders: list[Placeholder]
    detections: list[Detection]
    usage: Usage

    def __repr__(self) -> str:
        return (
            f"Merged(text=<hidden>, placeholders=<{len(self.placeholders)}>, "
            f"detections=<{len(self.detections)}>, usage={self.usage!r})"
        )


@dataclass(frozen=True, kw_only=True)
class Pending:
    """The changes a merge makes to the map; applied by ``SessionMap.commit``."""

    base: int
    entities: list[Placeholder] = field(repr=False)
    alias: dict[_Key, int] = field(repr=False)
    counters: dict[str, int] = field(repr=False)


class SessionMap:
    """Entities, aliases and label counters of one session.

    ``entities`` lists the session entities in creation order; entity ``k``
    (1-based) has ``entity_id == "s<k>"``. ``alias`` maps a ``(type, text)``
    spelling to an entity index. ``counters`` maps a label stem ``LAB`` to the
    highest ``n`` used.
    """

    def __init__(self) -> None:
        self.entities: list[Placeholder] = []
        self.alias: dict[_Key, int] = {}
        self.counters: dict[str, int] = {}

    def __repr__(self) -> str:
        return f"SessionMap(entities=<{len(self.entities)}>)"

    def placeholders(self) -> list[Placeholder]:
        """A new list of every session entry, in session order."""
        return list(self.entities)

    def to_state(self) -> dict[str, Any]:
        """The map as a JSON-ready dict (TS-42 §6).

        ``{"version": 1, "entities": [{"placeholder", "entity_id", "type",
        "text", "aliases": [{"type", "text"}, ...]}, ...]}``: entities in
        session order; ``aliases`` lists every other spelling linked to the
        entity, in insertion order. It holds the real private details.
        """
        aliases: list[list[dict[str, str]]] = [[] for _ in self.entities]
        for (type_, text), index in self.alias.items():
            entity = self.entities[index]
            if (type_, text) != (entity.type, entity.text):
                aliases[index].append({"type": type_, "text": text})
        return {
            "version": STATE_VERSION,
            "entities": [
                {
                    "placeholder": e.placeholder,
                    "entity_id": e.entity_id,
                    "type": e.type,
                    "text": e.text,
                    "aliases": aliases[k],
                }
                for k, e in enumerate(self.entities)
            ],
        }

    @classmethod
    def from_state(cls, obj: object) -> SessionMap:
        """Rebuild a map from ``to_state`` output, checking it strictly.

        Raises ``TypeError`` for a value of the wrong JSON type and
        ``ValueError`` for a bad version, a missing key, a bad label, a
        duplicate label, an ``entity_id`` that is not ``s<i+1>`` at index
        ``i``, or a ``(type, text)`` spelling used more than once. Messages
        name only a path and a type, never a value.
        """
        root = _mapping(obj, "state")
        version = _field(root, "version", "state")
        if isinstance(version, bool) or not isinstance(version, int):
            raise TypeError(f"state.version must be an int, not {_type_name(version)}")
        if version != STATE_VERSION:
            raise ValueError(f"state.version must be {STATE_VERSION}")
        entities = _sequence(_field(root, "entities", "state"), "state.entities")
        result = cls()
        labels: set[str] = set()
        for i, item in enumerate(entities):
            path = f"state.entities[{i}]"
            entry = _mapping(item, path)
            placeholder, entity_id, type_, text = (
                _str(entry, key, path) for key in ("placeholder", "entity_id", "type", "text")
            )
            spellings: list[tuple[_Key, str]] = [((type_, text), path)]
            raw_aliases = _sequence(_field(entry, "aliases", path), f"{path}.aliases")
            for j, raw in enumerate(raw_aliases):
                alias_path = f"{path}.aliases[{j}]"
                alias = _mapping(raw, alias_path)
                key = (_str(alias, "type", alias_path), _str(alias, "text", alias_path))
                spellings.append((key, alias_path))
            parsed = parse_label(placeholder)
            if parsed is None:
                raise ValueError(f"{path}.placeholder must be a label like [LAB_n]")
            if placeholder in labels:
                raise ValueError(f"{path}.placeholder repeats an earlier placeholder")
            if entity_id != f"s{i + 1}":
                raise ValueError(f"{path}.entity_id must be 's{i + 1}'")
            for key, where in spellings:
                if key in result.alias:
                    raise ValueError(f"{where} repeats an earlier (type, text) spelling")
                result.alias[key] = i
            labels.add(placeholder)
            lab, n = parsed
            result.counters[lab] = max(result.counters.get(lab, 0), n)
            result.entities.append(
                Placeholder(placeholder=placeholder, entity_id=entity_id, type=type_, text=text)
            )
        return result

    def commit(self, pending: Pending) -> None:
        """Apply a merge. The map must not have changed since that merge."""
        if pending.base != len(self.entities):
            raise RuntimeError("the session map changed since the merge")
        self.entities.extend(pending.entities)
        for key, index in pending.alias.items():
            self.alias.setdefault(key, index)
        self.counters.update(pending.counters)

    def merge(
        self,
        text: str,
        ranges: Sequence[tuple[int, int]],
        results: Sequence[Protected],
    ) -> tuple[Merged, Pending]:
        """Merge the parts' responses; ``self`` is not changed until ``commit``.

        ``ranges`` and ``results`` hold the parts actually sent, aligned one to
        one. Raises ``OpamiProtectError`` for a response that breaks the checks.
        """
        if len(ranges) != len(results):
            raise ValueError("ranges and results must have the same length")
        spans = _shift_and_check(text, ranges, results)
        spans = _dedup(spans)
        intervals = _intervals(spans)
        return _Merger(self, results).run(text, intervals, results)


_JSON_TYPES: Final = {
    dict: "object",
    list: "array",
    str: "str",
    int: "int",
    float: "float",
    bool: "bool",
    type(None): "null",
}


def _type_name(value: object) -> str:
    return _JSON_TYPES.get(type(value), type(value).__name__)


def _mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{path} must be an object, not {_type_name(value)}")
    return value


def _sequence(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise TypeError(f"{path} must be an array, not {_type_name(value)}")
    return value


def _field(obj: Mapping[str, object], key: str, path: str) -> object:
    if key not in obj:
        raise ValueError(f"{path} is missing {key!r}")
    return obj[key]


def _str(obj: Mapping[str, object], key: str, path: str) -> str:
    value = _field(obj, key, path)
    if not isinstance(value, str):
        raise TypeError(f"{path}.{key} must be a str, not {_type_name(value)}")
    return value


def _shift_and_check(
    text: str, ranges: Sequence[tuple[int, int]], results: Sequence[Protected]
) -> list[_Span]:
    spans: list[_Span] = []
    for part, ((s, e), result) in enumerate(zip(ranges, results, strict=True)):
        for j, d in enumerate(result.detections):
            ok = 0 <= d.start <= d.end <= e - s and text[s + d.start : s + d.end] == d.text
            if not ok:
                raise invalid_response(f"detections[{j}]")
            spans.append(
                _Span(
                    start=s + d.start,
                    end=s + d.end,
                    type=d.type,
                    text=d.text,
                    part=part,
                    entity_id=d.entity_id,
                    edge=is_edge_span(text, s, e, d.start, d.end),
                    score=d.score,
                )
            )
    return spans


def _dedup(spans: list[_Span]) -> list[_Span]:
    """Keep one span per full-text ``(start, end, type)``: the lowest part index."""
    seen: dict[tuple[int, int, str], _Span] = {}
    for span in spans:
        seen.setdefault((span.start, span.end, span.type), span)
    return sorted(seen.values(), key=lambda x: (x.start, x.end, x.type, x.part))


def _intervals(spans: list[_Span]) -> list[list[_Span]]:
    """Group sorted spans into masked intervals; overlapping spans merge, touching do not."""
    groups: list[list[_Span]] = []
    end = -1
    for span in spans:
        if groups and span.start < end:
            groups[-1].append(span)
            end = max(end, span.end)
        else:
            groups.append([span])
            end = span.end
    return groups


class _Merger:
    """The working copy of one merge."""

    def __init__(self, base: SessionMap, results: Sequence[Protected]) -> None:
        self.base = base
        self.results = results
        self.new_entities: list[Placeholder] = []
        self.new_alias: dict[_Key, int] = {}
        self.counters = dict(base.counters)
        self.resolved: dict[tuple[int, str], int] = {}
        self.part_placeholders: list[dict[str, tuple[int, Placeholder]]] = []
        for result in results:
            by_id: dict[str, tuple[int, Placeholder]] = {}
            for j, ph in enumerate(result.placeholders):
                by_id.setdefault(ph.entity_id, (j, ph))
            self.part_placeholders.append(by_id)

    def _lookup(self, key: _Key) -> int | None:
        index = self.base.alias.get(key)
        if index is not None:
            return index
        return self.new_alias.get(key)

    def _entity(self, index: int) -> Placeholder:
        n = len(self.base.entities)
        return self.base.entities[index] if index < n else self.new_entities[index - n]

    def _resolve(self, part: int, entity_id: str) -> int:
        cached = self.resolved.get((part, entity_id))
        if cached is not None:
            return cached
        j, ph = self.part_placeholders[part][entity_id]
        own: _Key = (ph.type, ph.text)
        spellings: list[_Key] = [
            (d.type, d.text) for d in self.results[part].detections if d.entity_id == entity_id
        ]
        spellings.append(own)
        index = self._lookup(own)
        if index is None:
            found = [i for i in (self._lookup(k) for k in spellings) if i is not None]
            index = min(found) if found else None
        if index is None:
            parsed = parse_label(ph.placeholder)
            if parsed is None:
                raise invalid_response(f"placeholders[{j}].placeholder")
            lab = parsed[0]
            n = self.counters.get(lab, 0) + 1
            self.counters[lab] = n
            index = len(self.base.entities) + len(self.new_entities)
            self.new_entities.append(
                Placeholder(
                    placeholder=f"[{lab}_{n}]",
                    entity_id=f"s{index + 1}",
                    type=ph.type,
                    text=ph.text,
                )
            )
        for key in spellings:
            if self._lookup(key) is None:
                self.new_alias[key] = index
        self.resolved[(part, entity_id)] = index
        return index

    def _representative(self, group: list[_Span]) -> _Span:
        candidates = [x for x in group if x.entity_id in self.part_placeholders[x.part]]
        if not candidates:
            raise invalid_response("placeholders")
        return min(candidates, key=lambda x: (x.edge, x.start, x.end, x.part))

    def run(
        self, text: str, intervals: list[list[_Span]], results: Sequence[Protected]
    ) -> tuple[Merged, Pending]:
        pieces: list[str] = []
        detections: list[Detection] = []
        used: set[int] = set()
        pos = 0
        for group in intervals:
            rep = self._representative(group)
            index = self._resolve(rep.part, rep.entity_id)
            entity = self._entity(index)
            used.add(index)
            start = group[0].start
            end = max(x.end for x in group)
            pieces.append(text[pos:start])
            pieces.append(entity.placeholder)
            pos = end
            for x in group:
                if x.edge and any(
                    not y.edge and y.part != x.part and y.start < x.end and x.start < y.end
                    for y in group
                ):
                    continue
                detections.append(
                    Detection(
                        text=x.text,
                        type=x.type,
                        start=x.start,
                        end=x.end,
                        entity_id=entity.entity_id,
                        score=x.score,
                    )
                )
        pieces.append(text[pos:])
        detections.sort(key=lambda d: (d.start, d.end, d.type))
        usage = Usage(
            characters=sum(r.usage.characters for r in results),
            cost_eur=sum((r.usage.cost_eur for r in results), Decimal("0")),
        )
        merged = Merged(
            text="".join(pieces),
            placeholders=[self._entity(i) for i in sorted(used)],
            detections=detections,
            usage=usage,
        )
        pending = Pending(
            base=len(self.base.entities),
            entities=list(self.new_entities),
            alias=dict(self.new_alias),
            counters=dict(self.counters),
        )
        return merged, pending
