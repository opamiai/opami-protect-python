"""The protect result type and its conversion from a detect result (TS-14)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import httpx

from opami_protect._core import Done, RequestSpec, Retry
from opami_protect._detect import DetectCall
from opami_protect._labels import LabelTable
from opami_protect._restore import restore_text
from opami_protect._results import (
    Detection,
    DetectResult,
    Placeholder,
    Usage,
    _ms,
    invalid_response,
)
from opami_protect._stored import placeholders_from_stored

PROTECT_OUTPUT: Final = "placeholders"


@dataclass(frozen=True, kw_only=True)
class Protected:
    """The result of hiding the private details of a text.

    ``text`` is the placeholder text: send it to the model. ``placeholders``
    holds the real private details, so store it as carefully as the original
    text. This is pseudonymisation, not anonymity: the placeholder text can
    still point to a person through context. ``labels`` is the updated label table
    when the call sent ``labels``, else ``None``. ``model_ms`` is the time the
    model itself took in whole milliseconds, summed over the parts of a split
    text; ``None`` if the API did not send it. The ``repr`` hides the text.
    """

    text: str
    placeholders: list[Placeholder]
    detections: list[Detection]
    usage: Usage
    request_id: str
    labels: LabelTable | None = None
    model_ms: int | None = None

    def restore(self, answer: str) -> str:
        """Put the real private details back into the model's answer (step 4).

        Each placeholder in ``answer`` is replaced by its real text from
        ``placeholders``. The match is exact, so ask the model to keep the
        placeholders exactly as written. A placeholder that is not in the
        list stays as written. This is local: no network call, and it works
        after the client is closed. The returned text holds real private
        details, so treat it like the original text.
        """
        return restore_text(answer, self.placeholders)

    @classmethod
    def from_placeholders(
        cls,
        placeholders: Iterable[Placeholder | Mapping[str, object]]
        | Mapping[str, object]
        | LabelTable,
    ) -> Protected:
        """Rebuild a Protected from a stored placeholder list, to restore an answer later.

        Pass ``p.placeholders``, or the same list saved as JSON and read back::

            stored = json.dumps([dataclasses.asdict(x) for x in p.placeholders])
            later = Protected.from_placeholders(json.loads(stored))
            later.restore(answer)  # same result as p.restore(answer)

        Each entry is a Placeholder or a dict with the string keys "placeholder",
        "entity_id", "type" and "text"; other keys are ignored.
        A ``LabelTable``, or its dict (``table.to_dict()``), also works: each placeholder
        is restored with the text of its first entry.
        Runs locally: no network call, no client and no API key are needed.

        The list holds the real private details (each entry's "text").
        Store it as carefully as the original text.
        A rebuilt object only restores: its ``text`` and ``request_id`` are empty
        strings, ``detections`` is an empty list and ``usage`` is zero characters
        at a cost of 0, ``model_ms`` is ``None``.
        """
        return cls(
            text="",
            placeholders=placeholders_from_stored(placeholders),
            detections=[],
            usage=Usage(characters=0, cost_eur=Decimal("0")),
            request_id="",
        )

    def __repr__(self) -> str:
        p = len(self.placeholders)
        d = len(self.detections)
        return (
            f"Protected(text=<hidden>, "
            f"placeholders=<{p} placeholder{'' if p == 1 else 's'}>, "
            f"detections=<{d} detection{'' if d == 1 else 's'}>, "
            f"usage={self.usage!r}, request_id={self.request_id!r}{_ms(self.model_ms)})"
        )


def restore(
    text: str,
    placeholders: Iterable[Placeholder | Mapping[str, object]] | Mapping[str, object] | LabelTable,
) -> str:
    """Put the real details back into ``text``, using a saved placeholder list or label table.

    Returns the same result as
    ``Protected.from_placeholders(placeholders).restore(text)``, and raises the
    same errors.

    Each entry is a ``Placeholder`` or a dict with the string keys "placeholder",
    "entity_id", "type" and "text"; other keys are ignored. Instead of a list you can
    pass a ``LabelTable`` or its dict (``{"language": ..., "entries": [...]}``): the
    first entry of each placeholder is the text put back. The match is exact and
    done in one pass: placeholders that are not in the list stay as written.

    Runs locally: no network call, no client and no API key are needed.

    The list and the result hold the real details, so treat them
    as carefully as the original text.

    Raises ``TypeError`` or ``ValueError`` for a bad list, and ``TypeError`` when
    ``text`` is not a str.

    Example::

        from opami_protect import restore
        restored = restore(answer, json.loads(stored))
    """
    return Protected.from_placeholders(placeholders).restore(text)


def protected_from_result(result: DetectResult) -> Protected:
    """Build a Protected from a result parsed with ``output="placeholders"``."""
    text = result.placeholder_text
    if text is None:
        raise invalid_response("placeholder_text")
    placeholders = result.placeholders
    if placeholders is None:
        raise invalid_response("placeholders")
    return Protected(
        text=text,
        placeholders=placeholders,
        detections=result.detections,
        usage=result.usage,
        request_id=result.request_id,
        labels=result.labels,
        model_ms=result.model_ms,
    )


def _to_protected(step: Done[DetectResult] | Retry) -> Done[Protected] | Retry:
    if isinstance(step, Done):
        return Done(protected_from_result(step.value))
    return step


class ProtectCall:
    """One protect call (TS-14): a DetectCall asking for placeholders, result as Protected."""

    def __init__(
        self,
        text: object,
        *,
        model: object,
        exclude: object,
        idempotency_key: object,
        max_retries: int,
        labels: object = None,
    ) -> None:
        self._detect = DetectCall(
            text,
            model=model,
            exclude=exclude,
            output=PROTECT_OUTPUT,
            seed=None,
            locale=None,
            labels=labels,
            idempotency_key=idempotency_key,
            max_retries=max_retries,
        )

    def next_request(self) -> RequestSpec:
        return self._detect.next_request()

    def on_response(self, response: httpx.Response) -> Done[Protected] | Retry:
        return _to_protected(self._detect.on_response(response))

    def on_request_error(self, exc: httpx.RequestError) -> Done[Protected] | Retry:
        return _to_protected(self._detect.on_request_error(exc))
