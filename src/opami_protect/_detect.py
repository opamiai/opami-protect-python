"""Request body for ``POST /v1/detect``: type checks, key order and JSON encoding.

Builds and checks the request body, and holds ``DetectCall``, the per-call retry
state. ``DetectCall`` takes a UUID4 Idempotency-Key from
``_core.new_idempotency_key`` when the caller gives none. This is the only module in the
package that encodes JSON.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Final, Literal, TypeAlias

import httpx

from opami_protect import _core, _errors, _log, _retry
from opami_protect._config import DETECT_PATH
from opami_protect._core import Done, RequestSpec, Retry
from opami_protect._errors import error_from_response
from opami_protect._labels import check_labels
from opami_protect._request_errors import error_from_request_error, was_sent
from opami_protect._results import DetectResult, parse_detect_response

OutputMode: TypeAlias = Literal["detections", "placeholders", "replace"]
"""What ``detect`` returns: ``"detections"``, ``"placeholders"`` or ``"replace"`` (live in 7 languages)."""

IDEMPOTENCY_KEY_HEADER: Final = "Idempotency-Key"

# What an HTTP/1.1 header value can hold (h11's field_value rule on ASCII): no NUL, LF, VT, FF
# or CR, and no leading or trailing space or tab. Non-ASCII is refused by httpx's encoding.
_HEADER_VALUE = re.compile(
    r"\A(?:[\x01-\x08\x0e-\x1f\x21-\x7f](?:[ \t]*[\x01-\x08\x0e-\x1f\x21-\x7f])*)?\Z"
)


def build_detect_body(
    text: object,
    *,
    model: object,
    exclude: object = None,
    output: object = None,
    seed: object = None,
    locale: object = None,
    labels: object = None,
) -> dict[str, object]:
    """Return the detect body: ``model``, ``text``, then each optional field that is not None.

    Only Python types are checked; values are never inspected or changed
    (``exclude`` is copied to a list; ``labels`` is copied and sent as its dict). Error
    messages never contain a value. ``labels`` needs ``output="placeholders"``: any other
    output raises ``ValueError`` here, before any request.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a str")
    if not isinstance(model, str):
        raise TypeError("model must be a str")
    if exclude is not None and (
        not isinstance(exclude, Sequence)
        or isinstance(exclude, (str, bytes, bytearray))
        or not all(isinstance(item, str) for item in exclude)
    ):
        raise TypeError("exclude must be a sequence of str")
    if output is not None and not isinstance(output, str):
        raise TypeError("output must be a str")
    if seed is not None and not isinstance(seed, str):
        raise TypeError("seed must be a str")
    if locale is not None and not isinstance(locale, str):
        raise TypeError("locale must be a str")

    table = check_labels(labels)
    if table is not None and output != "placeholders":
        raise ValueError('labels can only be used with output="placeholders"')

    body: dict[str, object] = {"model": model, "text": text}
    if exclude is not None:
        body["exclude"] = list(exclude)
    if output is not None:
        body["output"] = output
    if seed is not None:
        body["seed"] = seed
    if locale is not None:
        body["locale"] = locale
    if table is not None:
        body["labels"] = table.to_dict()
    return body


def check_idempotency_key(key: object) -> str | None:
    """Return the caller's key unchanged, or ``None`` when not given.

    Only the Python type and whether the key can be sent as an HTTP header are
    checked; the API applies its own 1-to-255 rule. Messages never contain the key.
    """
    if key is None:
        return None
    if not isinstance(key, str):
        raise TypeError("idempotency_key must be a str")
    if _HEADER_VALUE.fullmatch(key) is None:
        # Raised outside any except block so there is no cause or context.
        raise ValueError(
            "idempotency_key cannot be sent as an HTTP header: use visible ASCII characters"
        )
    return key


def encode_json(body: Mapping[str, object]) -> bytes:
    """Encode ``body`` as compact JSON in raw UTF-8."""
    lone_surrogate = False
    encoded = b""
    try:
        encoded = json.dumps(
            body, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except UnicodeEncodeError:
        lone_surrogate = True
    if lone_surrogate:
        # Raised outside the except block so no cause or context quotes the text.
        raise ValueError("detect arguments contain a lone surrogate and cannot be sent as UTF-8")
    return encoded


class DetectCall:
    """One ``POST /v1/detect`` call (TS-6 call object).

    The body is built and encoded once; every attempt sends the same bytes.
    The Idempotency-Key (the caller's, or one generated here) is sent on every
    attempt and is never part of the body.
    """

    def __init__(
        self,
        text: object,
        *,
        model: object,
        exclude: object = None,
        output: object = None,
        seed: object = None,
        locale: object = None,
        labels: object = None,
        idempotency_key: object = None,
        max_retries: int = 0,
    ) -> None:
        body = build_detect_body(
            text,
            model=model,
            exclude=exclude,
            output=output,
            seed=seed,
            locale=locale,
            labels=labels,
        )
        self._labelled = labels is not None
        if self._labelled and idempotency_key is not None:
            raise ValueError("labels cannot be used with idempotency_key")
        self._content = encode_json(body)
        self._output: str | None = output if isinstance(output, str) else None
        checked_key = check_idempotency_key(idempotency_key)
        if checked_key is None and not self._labelled:
            checked_key = _core.new_idempotency_key()
        # A call with labels sends no Idempotency-Key: the API refuses the two together.
        self._idempotency_key: str | None = checked_key
        self._max_retries = max_retries
        self._retries_done = 0
        # The error of the attempt before this one, set only when it was retried (TS-21).
        self._previous_error: _errors.APIStatusError | None = None

    def next_request(self) -> RequestSpec:
        headers = (
            {} if self._idempotency_key is None else {IDEMPOTENCY_KEY_HEADER: self._idempotency_key}
        )
        return RequestSpec("POST", DETECT_PATH, self._content, headers)

    def on_response(self, response: httpx.Response) -> Done[DetectResult] | Retry:
        if 200 <= response.status_code < 300:
            try:
                data: object = response.json()
            except (ValueError, RecursionError):
                data = None
            return Done(parse_detect_response(data, output=self._output))
        err = error_from_response(response)
        # TS-21: a retry answered "key already used" means an earlier attempt was admitted.
        if self._previous_error is not None and (err.status, err.code) == (
            409,
            "idempotency_key_reused",
        ):
            raise _errors.with_may_have_run(self._previous_error) from err
        # TS-21: a 503 `model_unavailable` is not retried: an earlier attempt was admitted
        # and the key is used up. Retrying it is deferred to a later minor release.
        if (err.status, err.code) == (503, "model_unavailable"):
            raise _errors.with_may_have_run(err)
        delay = _retry.retry_delay(
            err,
            retries_done=self._retries_done,
            max_retries=self._max_retries,
            keyed=not self._labelled,
        )
        if delay is None:
            raise err
        self._previous_error = err
        self._retries_done += 1
        return self._retry_step(err, delay)

    def _retry_step(self, err: _errors.APIStatusError, delay: float) -> Retry:
        """Handle an HTTP-status retry: write the debug record, then return the ``Retry``."""
        _log.log_retry(
            method="POST",
            path=DETECT_PATH,
            status=err.status,
            attempt=self._retries_done,
            wait=delay,
            request_id=err.request_id,
        )
        return Retry(delay)

    def on_request_error(self, exc: httpx.RequestError) -> Done[DetectResult] | Retry:
        # Only a failure before any byte was sent is retried: the API never saw the call, so
        # a second attempt with the same Idempotency-Key cannot be charged twice.
        if not was_sent(exc) and self._retries_done < self._max_retries:
            return self._connect_retry()
        raise error_from_request_error(exc) from None

    def _connect_retry(self) -> Retry:
        """The ``Retry`` for a connect-phase failure: same counter and backoff, no debug record."""
        delay = _retry.backoff_delay(self._retries_done)
        self._retries_done += 1
        return Retry(delay)
