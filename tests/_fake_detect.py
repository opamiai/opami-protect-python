"""A fake ``POST /v1/detect`` handler for session tests (TS-42 §8).

Given a table of spellings, it finds every spelling in the received text and
renders the placeholders response by the API rules of TS-42 §1:

- labels are ``[LAB_n]``, numbered from 1 per ``LAB`` in order of first
  rendering, separately in every request;
- overlapping spans make one masked interval whose label is the label of its
  first span by ``(start, end)``; touching spans stay separate;
- ``detections`` holds every masked span, and ``placeholder.text`` is the
  entity's first rendered mention.

Options: a localised label stem per request (``[PESSOA_1]``), grouping two
spellings into one entity (same ``group``), and reporting a name cut by the
part border (``cut_names``: a text ending with ``"Ana "`` reports ``"Ana"``
for ``"Ana Silva"``; a text starting with ``"Silva"`` reports ``"Silva"``).
Every request body is recorded. ``replies`` maps a request index (every
HTTP request counts, retries included) to a scripted response.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

PRICE = Decimal("0.0000037")


@dataclass(frozen=True)
class Entry:
    spelling: str
    type: str = "person.name"
    group: str | None = None

    @property
    def key(self) -> str:
        return self.group if self.group is not None else self.spelling


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    type: str
    text: str
    key: str


def error_response(
    status: int, code: str, i: int, retry_after: str | None = None
) -> httpx.Response:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return httpx.Response(
        status,
        json={"error": {"code": code, "message": "m"}, "request_id": f"req-{i}"},
        headers=headers,
    )


def default_stem(type_: str) -> str:
    return type_.split(".")[0].upper()


@dataclass
class FakeDetect:
    entries: Sequence[Entry]
    cut_names: bool = False
    stems: Callable[[int, str], str] = field(default=lambda i, t: default_stem(t))
    replies: Mapping[int, Callable[[int], httpx.Response]] = field(default_factory=dict)
    max_chars: int | None = None
    bodies: list[dict[str, Any]] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)
    responses: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        i = len(self.requests)
        self.requests.append(request)
        body = json.loads(request.content)
        self.bodies.append(body)
        if i in self.replies:
            return self.replies[i](i)
        text = body["text"]
        if text == "" or text.isspace():
            return error_response(400, "invalid_text", i)
        if self.max_chars is not None and len(text) > self.max_chars:
            return error_response(413, "text_too_long", i)
        data = self.render(text, i)
        self.responses.append(data)
        return httpx.Response(200, json=data)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    @property
    def texts(self) -> list[str]:
        return [b["text"] for b in self.bodies]

    def _spans(self, text: str) -> list[_Span]:
        spans: set[_Span] = set()
        for entry in self.entries:
            pos = text.find(entry.spelling)
            while pos != -1:
                spans.add(
                    _Span(pos, pos + len(entry.spelling), entry.type, entry.spelling, entry.key)
                )
                pos = text.find(entry.spelling, pos + 1)
            if self.cut_names:
                spans.update(self._cut_spans(text, entry))
        return sorted(spans, key=lambda s: (s.start, s.end, s.type))

    @staticmethod
    def _cut_spans(text: str, entry: Entry) -> list[_Span]:
        words = entry.spelling.split(" ")
        out: list[_Span] = []
        body = text.rstrip()
        for k in range(1, len(words)):
            prefix = " ".join(words[:k])
            if body.endswith(prefix) and not text.endswith(entry.spelling):
                start = len(body) - len(prefix)
                out.append(_Span(start, len(body), entry.type, prefix, entry.key))
        lead = len(text) - len(text.lstrip())
        for k in range(1, len(words)):
            suffix = " ".join(words[k:])
            if text[lead:].startswith(suffix) and not text[lead:].startswith(entry.spelling):
                out.append(_Span(lead, lead + len(suffix), entry.type, suffix, entry.key))
        return out

    def render(self, text: str, i: int) -> dict[str, Any]:
        spans = self._spans(text)
        ids: dict[str, str] = {}
        for span in spans:
            ids.setdefault(span.key, f"{span.type}#{len(ids) + 1}")
        intervals: list[list[_Span]] = []
        end = -1
        for span in spans:
            if intervals and span.start < end:
                intervals[-1].append(span)
                end = max(end, span.end)
            else:
                intervals.append([span])
                end = span.end
        counters: dict[str, int] = {}
        labels: dict[str, str] = {}
        placeholders: list[dict[str, str]] = []
        pieces: list[str] = []
        pos = 0
        for group in intervals:
            first = group[0]
            if first.key not in labels:
                stem = self.stems(i, first.type)
                counters[stem] = counters.get(stem, 0) + 1
                labels[first.key] = f"[{stem}_{counters[stem]}]"
                placeholders.append(
                    {
                        "placeholder": labels[first.key],
                        "entity_id": ids[first.key],
                        "type": first.type,
                        "text": first.text,
                    }
                )
            pieces.append(text[pos : first.start])
            pieces.append(labels[first.key])
            pos = max(x.end for x in group)
        pieces.append(text[pos:])
        return {
            "request_id": f"req-{i}",
            "model": "protect-v1",
            "detections": [
                {
                    "text": s.text,
                    "type": s.type,
                    "start": s.start,
                    "end": s.end,
                    "entity_id": ids[s.key],
                    "score": 0.9731,
                }
                for s in spans
            ],
            "model_ms": 10 + i,
            "usage": {"characters": len(text), "cost_eur": str(PRICE * len(text))},
            "placeholder_text": "".join(pieces),
            "placeholders": placeholders,
        }


def localised(stem: str, requests: Sequence[int]) -> Callable[[int, str], str]:
    """Use ``stem`` for person names in the given request indexes."""

    def pick(i: int, type_: str) -> str:
        if i in requests and type_.startswith("person"):
            return stem
        return default_stem(type_)

    return pick
