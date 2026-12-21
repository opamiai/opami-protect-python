"""Client-side sessions for long texts and many documents (TS-42 §2, §5).

A session splits long texts into parts, sends the parts one after another, and
keeps one placeholder map across every text it protects. The map stays in your
process: it is never sent to the API. The session logs nothing.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING

from opami_protect._protect import ProtectCall, Protected
from opami_protect._restore import restore_text
from opami_protect._results import Placeholder, total_model_ms
from opami_protect._session_map import Merged, SessionMap
from opami_protect._split import split_text

if TYPE_CHECKING:
    from opami_protect._async_client import AsyncOpamiProtect
    from opami_protect._client import OpamiProtect


def _check_text(text: object) -> str:
    if not isinstance(text, str):
        raise TypeError(f"text must be a str, not {type(text).__name__}")
    return text


def load_state(state: object) -> SessionMap:
    """A session map from ``state``: a fresh map for ``None``, else ``to_json`` output.

    Raises ``TypeError`` or ``ValueError``; messages name a path and a type,
    never a value (the JSON holds real private details).
    """
    if state is None:
        return SessionMap()
    if not isinstance(state, str):
        raise TypeError(f"state must be a str, not {type(state).__name__}")
    try:
        obj = json.loads(state)
    except (ValueError, RecursionError):
        # The decoder's message quotes the input: never echo it.
        raise ValueError("state is not valid JSON") from None
    return SessionMap.from_state(obj)


def _dump_state(session_map: SessionMap) -> str:
    return json.dumps(session_map.to_state(), ensure_ascii=False, separators=(",", ":"))


def _parts_to_send(text: str, max_chars: int) -> list[tuple[int, int]]:
    """The ranges to send: whitespace-only parts are skipped, unless every part is."""
    ranges = split_text(text, max_chars)
    if len(ranges) == 1:
        return ranges
    sent = [(s, e) for s, e in ranges if not text[s:e].isspace()]
    return sent if sent else ranges[:1]


def _protected(merged: Merged, results: Sequence[Protected]) -> Protected:
    return Protected(
        text=merged.text,
        placeholders=merged.placeholders,
        detections=merged.detections,
        usage=merged.usage,
        request_id=",".join(r.request_id for r in results),
        model_ms=total_model_ms(r.model_ms for r in results),
    )


def _plural(n: int) -> str:
    return f"<{n} placeholder{'' if n == 1 else 's'}>"


class _SessionBase:
    """State and local methods shared by Session and AsyncSession."""

    def __init__(
        self,
        *,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
        state: SessionMap | None = None,
    ) -> None:
        self._model = model
        self._exclude = tuple(exclude) if isinstance(exclude, (list, tuple)) else exclude
        self._max_chars = max_chars
        self._map = state if state is not None else SessionMap()

    def _call(self, part: str, max_retries: int) -> ProtectCall:
        return ProtectCall(
            part,
            model=self._model,
            exclude=self._exclude,
            idempotency_key=None,
            max_retries=max_retries,
        )

    @property
    def placeholders(self) -> list[Placeholder]:
        """A new list of every placeholder this session has made, in session order.

        It holds the real private details: store it as carefully as the
        original text. It works with ``restore(answer, session.placeholders)``
        and ``Protected.from_placeholders``.
        """
        return self._map.placeholders()

    def restore(self, answer: str) -> str:
        """Put back every real detail this session has seen into ``answer``.

        Local: no network call, and it works after the client is closed. The
        match is exact and done in one pass; a label the session does not
        know stays as written. The result holds real private details.
        """
        return restore_text(answer, self._map.placeholders())

    def __repr__(self) -> str:
        return f"{type(self).__name__}(placeholders={_plural(len(self._map.entities))})"


class Session(_SessionBase):
    """A placeholder map shared by every text you protect with it (sync).

    Build it with ``OpamiProtect.session()``. The map stays in your process
    and is never sent to the API; it holds the real private details, so treat
    the session as carefully as the original texts. One session may be shared
    across threads.
    """

    def __init__(
        self,
        client: OpamiProtect,
        *,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
        state: SessionMap | None = None,
    ) -> None:
        super().__init__(model=model, exclude=exclude, max_chars=max_chars, state=state)
        self._client = client
        self._lock = threading.Lock()

    def to_json(self) -> str:
        """The session map as a compact JSON string.

        Store the result to continue later with ``client.session(state=...)``:
        new texts keep the stored labels and continue the numbering. The JSON
        holds the real private details (the real values and every spelling
        seen), so store it as carefully as the original text. Its
        ``"entities"`` list also works with the standalone ``restore``::

            stored = session.to_json()
            restore(answer, json.loads(stored)["entities"])  # == session.restore(answer)
        """
        with self._lock:
            return _dump_state(self._map)

    def protect(self, text: str) -> Protected:
        """Hide the private details of ``text`` with this session's labels.

        A text longer than ``max_chars`` is split into overlapping parts, sent
        one after another (one detect call each, billed as that call). The
        overlap is billed too: about 200 extra characters per extra part. The
        same spelling gets the same label in every text of this session;
        linking is by exact spelling, so "Ana Silva" and "Dr. Silva" stay two
        labels, and two different people written exactly alike share one.

        If a part fails, its error is raised unchanged and the session map is
        unchanged; the parts already answered were billed all the same.

        Each request gets its own generated Idempotency-Key. Raises
        ``TypeError`` when ``text`` is not a str, before any request.
        """
        text = _check_text(text)
        ranges = _parts_to_send(text, self._max_chars)
        results = [
            self._client._send(self._call(text[s:e], self._client._max_retries)) for s, e in ranges
        ]
        with self._lock:
            merged, pending = self._map.merge(text, ranges, results)
            self._map.commit(pending)
        return _protected(merged, results)


class AsyncSession(_SessionBase):
    """A placeholder map shared by every text you protect with it (async).

    Build it with ``AsyncOpamiProtect.session()``. The map stays in your
    process and is never sent to the API; it holds the real private details,
    so treat the session as carefully as the original texts.
    """

    def __init__(
        self,
        client: AsyncOpamiProtect,
        *,
        model: str,
        exclude: Sequence[str] | None,
        max_chars: int,
        state: SessionMap | None = None,
    ) -> None:
        super().__init__(model=model, exclude=exclude, max_chars=max_chars, state=state)
        self._client = client

    def to_json(self) -> str:
        """The session map as a compact JSON string.

        Store the result to continue later with ``client.session(state=...)``:
        new texts keep the stored labels and continue the numbering. The JSON
        holds the real private details (the real values and every spelling
        seen), so store it as carefully as the original text. Its
        ``"entities"`` list also works with the standalone ``restore``::

            stored = session.to_json()
            restore(answer, json.loads(stored)["entities"])  # == session.restore(answer)
        """
        return _dump_state(self._map)

    async def protect(self, text: str) -> Protected:
        """Hide the private details of ``text`` with this session's labels.

        A text longer than ``max_chars`` is split into overlapping parts, sent
        one after another (one detect call each, billed as that call). The
        overlap is billed too: about 200 extra characters per extra part. The
        same spelling gets the same label in every text of this session;
        linking is by exact spelling, so "Ana Silva" and "Dr. Silva" stay two
        labels, and two different people written exactly alike share one.

        If a part fails, its error is raised unchanged and the session map is
        unchanged; the parts already answered were billed all the same.

        Each request gets its own generated Idempotency-Key. Raises
        ``TypeError`` when ``text`` is not a str, before any request.
        """
        text = _check_text(text)
        ranges = _parts_to_send(text, self._max_chars)
        results: list[Protected] = []
        for s, e in ranges:
            results.append(
                await self._client._send(self._call(text[s:e], self._client._max_retries))
            )
        # No await between merge and commit: no other task can change the map.
        merged, pending = self._map.merge(text, ranges, results)
        self._map.commit(pending)
        return _protected(merged, results)
