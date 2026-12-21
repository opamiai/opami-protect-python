"""A conversation: one label table kept across the calls of a chat (``labels`` of ``/v1/detect``).

``conversation.protect(text)`` sends the table with the text, keeps the updated table
the API returns, and gives back the masked text. A text longer than ``max_chars`` is
split into overlapping parts, sent one after another, with the table threaded through
the parts in order. The table stays in your process between calls; the API stores
nothing. The conversation logs nothing.
"""

from __future__ import annotations

import threading
from bisect import bisect_left, insort
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import anyio

from opami_protect._labels import LabelTable, check_labels
from opami_protect._protect import ProtectCall, Protected
from opami_protect._restore import restore_text
from opami_protect._results import Detection, Placeholder, Usage, invalid_response, total_model_ms
from opami_protect._session import _check_text, _parts_to_send
from opami_protect._session_map import is_edge_span
from opami_protect._stored import table_placeholders

if TYPE_CHECKING:
    from opami_protect._async_client import AsyncOpamiProtect
    from opami_protect._client import OpamiProtect


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    label: str
    detection: Detection
    edge: bool
    part: int


def _label_of(result: Protected, table: LabelTable, detection: Detection) -> str:
    """The placeholder of a detection: by ``entity_id``, else by its spelling in the table."""
    for p in result.placeholders:
        if p.entity_id == detection.entity_id:
            return p.placeholder
    for e in table.entries:
        if e.text == detection.text:
            return e.placeholder
    raise invalid_response("placeholders")


def _spans(
    text: str, ranges: Sequence[tuple[int, int]], results: Sequence[Protected]
) -> list[_Span]:
    out: list[_Span] = []
    for i, ((s, e), result) in enumerate(zip(ranges, results, strict=True)):
        table = result.labels
        if table is None:
            raise invalid_response("labels")
        for d in result.detections:
            out.append(
                _Span(
                    start=s + d.start,
                    end=s + d.end,
                    label=_label_of(result, table, d),
                    detection=Detection(
                        text=d.text,
                        type=d.type,
                        start=s + d.start,
                        end=s + d.end,
                        entity_id=d.entity_id,
                        score=d.score,
                    ),
                    edge=is_edge_span(text, s, e, d.start, d.end),
                    part=i,
                )
            )
    return out


def _choose(spans: list[_Span]) -> list[_Span]:
    """Keep non-overlapping spans: a span cut by a part border loses to a whole one."""
    chosen: list[_Span] = []
    starts: list[int] = []
    ends: dict[int, int] = {}
    for span in sorted(spans, key=lambda x: (x.edge, x.part, x.start, -x.end)):
        k = bisect_left(starts, span.start)
        if k > 0 and ends[starts[k - 1]] > span.start:
            continue
        if k < len(starts) and starts[k] < span.end:
            continue
        insort(starts, span.start)
        ends[span.start] = span.end
        chosen.append(span)
    chosen.sort(key=lambda x: x.start)
    return chosen


def _merge(text: str, ranges: Sequence[tuple[int, int]], results: Sequence[Protected]) -> Protected:
    """One Protected for the parts of one text; the table is the last part's table."""
    last = results[-1].labels
    if last is None:
        raise invalid_response("labels")
    if len(results) == 1:
        return results[0]
    chosen = _choose(_spans(text, ranges, results))
    pieces: list[str] = []
    pos = 0
    for span in chosen:
        pieces.append(text[pos : span.start])
        pieces.append(span.label)
        pos = span.end
    pieces.append(text[pos:])
    first: dict[str, Placeholder] = {}
    for p in table_placeholders(last):
        first.setdefault(p.placeholder, p)
    used: dict[str, Placeholder] = {}
    for span in chosen:
        if span.label in first:
            used.setdefault(span.label, first[span.label])
    return Protected(
        text="".join(pieces),
        placeholders=list(used.values()),
        detections=[span.detection for span in chosen],
        usage=Usage(
            characters=sum(r.usage.characters for r in results),
            cost_eur=sum((r.usage.cost_eur for r in results), Decimal("0")),
        ),
        request_id=",".join(r.request_id for r in results),
        labels=last,
        model_ms=total_model_ms(r.model_ms for r in results),
    )


class _ConversationBase:
    """State and local methods shared by Conversation and AsyncConversation."""

    def __init__(
        self,
        *,
        labels: object,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
    ) -> None:
        table = check_labels(labels)
        self._table = table if table is not None else LabelTable()
        self._model = model
        self._exclude = tuple(exclude) if isinstance(exclude, (list, tuple)) else exclude
        self._max_chars = max_chars

    def _call(self, part: str, table: LabelTable, max_retries: int) -> ProtectCall:
        return ProtectCall(
            part,
            model=self._model,
            exclude=self._exclude,
            idempotency_key=None,
            max_retries=max_retries,
            labels=table,
        )

    @staticmethod
    def _next_table(result: Protected) -> LabelTable:
        if result.labels is None:
            raise invalid_response("labels")
        return result.labels

    @property
    def labels(self) -> dict[str, Any]:
        """The label table as a new plain dict that ``json.dumps`` accepts.

        Save it with the conversation and load it later with
        ``client.conversation(labels=saved)``. It holds the real private
        details: store it as carefully as the original text. The empty table
        of a new conversation is ``{}``.
        """
        return self._table.to_dict()

    def restore(self, answer: str) -> str:
        """Put back the real details into ``answer``, from the table of this conversation.

        Each placeholder is replaced by the text of its first entry in the table.
        A placeholder the table does not know stays as written. Local: no network
        call, and it works after the client is closed. The result holds real
        private details.
        """
        return restore_text(answer, table_placeholders(self._table))

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._table!r})"


class Conversation(_ConversationBase):
    """A label table shared by every text of one conversation (sync).

    Build it with ``OpamiProtect.conversation()``. The table stays in your process
    between calls and is sent with each text; it holds the real private details,
    so treat the conversation as carefully as the original texts. Use one
    conversation per chat and per end customer. A conversation may be shared across
    threads: its calls run one after another.
    """

    def __init__(
        self,
        client: OpamiProtect,
        *,
        labels: object,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
    ) -> None:
        super().__init__(labels=labels, model=model, exclude=exclude, max_chars=max_chars)
        self._client = client
        self._lock = threading.Lock()

    def protect(self, text: str) -> Protected:
        """Hide the private details of ``text``, keeping the labels of this conversation.

        Sends the table with the text (one detect call with ``output="placeholders"``,
        billed as that call) and keeps the updated table. The same detail gets the same
        label in every text of the conversation. A text longer than ``max_chars`` is
        split into overlapping parts, sent one after another with the table passed on
        from part to part; the overlap is billed (about 200 extra characters per extra
        part). The result is the usual ``Protected``, with ``labels`` set.

        If a part fails, its error is raised unchanged and the table is unchanged;
        the parts already answered were billed all the same. Raises ``TypeError``
        when ``text`` is not a str, before any request. Calls are sent without an
        Idempotency-Key (the API refuses one with ``labels``).
        """
        text = _check_text(text)
        with self._lock:
            ranges = _parts_to_send(text, self._max_chars)
            table = self._table
            results: list[Protected] = []
            for s, e in ranges:
                result = self._client._send(self._call(text[s:e], table, self._client._max_retries))
                table = self._next_table(result)
                results.append(result)
            merged = _merge(text, ranges, results)
            self._table = table
        return merged


class AsyncConversation(_ConversationBase):
    """A label table shared by every text of one conversation (async).

    Build it with ``AsyncOpamiProtect.conversation()``. The table stays in your
    process between calls and is sent with each text; it holds the real private
    details, so treat the conversation as carefully as the original texts. Calls on
    one conversation run one after another.
    """

    def __init__(
        self,
        client: AsyncOpamiProtect,
        *,
        labels: object,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
    ) -> None:
        super().__init__(labels=labels, model=model, exclude=exclude, max_chars=max_chars)
        self._client = client
        self._lock = anyio.Lock()

    async def protect(self, text: str) -> Protected:
        """Hide the private details of ``text``, keeping the labels of this conversation.

        Sends the table with the text (one detect call with ``output="placeholders"``,
        billed as that call) and keeps the updated table. The same detail gets the same
        label in every text of the conversation. A text longer than ``max_chars`` is
        split into overlapping parts, sent one after another with the table passed on
        from part to part; the overlap is billed (about 200 extra characters per extra
        part). The result is the usual ``Protected``, with ``labels`` set.

        If a part fails, its error is raised unchanged and the table is unchanged;
        the parts already answered were billed all the same. Raises ``TypeError``
        when ``text`` is not a str, before any request. Calls are sent without an
        Idempotency-Key (the API refuses one with ``labels``).
        """
        text = _check_text(text)
        async with self._lock:
            ranges = _parts_to_send(text, self._max_chars)
            table = self._table
            results: list[Protected] = []
            for s, e in ranges:
                result = await self._client._send(
                    self._call(text[s:e], table, self._client._max_retries)
                )
                table = self._next_table(result)
                results.append(result)
            merged = _merge(text, ranges, results)
            self._table = table
        return merged
