"""Async Opami Protect client (constructor, key handling and the send loop)."""

from collections.abc import Mapping, Sequence
from types import TracebackType

import anyio
import httpx

from opami_protect._config import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT,
    build_headers,
    check_max_retries,
    mask_api_key,
    resolve_api_key,
    resolve_base_url,
)
from opami_protect._conversation import AsyncConversation
from opami_protect._core import Call, Done, R
from opami_protect._detect import DetectCall, OutputMode
from opami_protect._errors import OpamiProtectError
from opami_protect._labels import LabelTable
from opami_protect._protect import ProtectCall, Protected
from opami_protect._results import DetectResult
from opami_protect._session import AsyncSession, load_state
from opami_protect._split import DEFAULT_MAX_CHARS, check_max_chars


class AsyncOpamiProtect:
    """Asynchronous client."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        _transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a client.

        Args:
            api_key: The Opami Protect API key (``opk_...``). If ``None``, the
                ``OPAMI_API_KEY`` environment variable is used.
            base_url: The API base URL. If ``None``, the default
                ``https://api-protect.opami.ai``.
            timeout: Seconds per attempt. Default 65.
            max_retries: Extra attempts after an error that is safe to retry,
                such as a 429. Default 2 (3 attempts in all); 0 turns retries
                off. A 429 waits for the ``Retry-After`` seconds the API sends
                (at most 60; a longer wait raises at once), otherwise 0.5, 1,
                2 s and so on with jitter, up to 8 s. A 408, or a 503
                `service_unavailable` or `access_check_unavailable`, is retried
                with the same 0.5, 1, 2 s backoff, and every attempt sends the
                same Idempotency-Key. A 503 `model_unavailable`, a connection
                dropped after the request was sent, and a read or write
                timeout are not retried: the error is raised at once;
                `may_have_run` is True when the request may have reached the
                API, and then
                `str(err)` ends with "The call may have run."
                A refused connection, a failed TLS handshake, a connect
                timeout or a pool timeout (nothing was sent) is retried the
                same way, up to `max_retries` times, with the same key; if the
                last attempt still fails, the error is raised with
                `may_have_run` False.
                Every other error is raised at once and never retried, whatever
                the Idempotency-Key: for example a 400, 401, 402, 403, 404, 409,
                413 or 500, a 429 with another code, or a 503 with another code.
        """
        self._api_key = resolve_api_key(api_key)
        self._base_url = resolve_base_url(base_url)
        self._max_retries = check_max_retries(max_retries)
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=build_headers(self._api_key),
            follow_redirects=False,
            timeout=timeout,
            transport=_transport,
        )
        self._closed = False

    def _check_open(self) -> None:
        if self._closed:
            raise OpamiProtectError("client is closed")

    @property
    def base_url(self) -> str:
        """The normalised base URL in use (for staging and tests)."""
        return self._base_url

    async def _send(self, call: Call[R]) -> R:
        self._check_open()
        while True:
            spec = call.next_request()
            request = self._client.build_request(
                spec.method, spec.path, content=spec.content, headers=spec.headers
            )
            try:
                response = await self._client.send(request)
            except httpx.RequestError as exc:
                step = call.on_request_error(exc)
            else:
                step = call.on_response(response)
            if isinstance(step, Done):
                return step.value
            await self._sleep(step.delay)

    async def detect(
        self,
        text: str,
        *,
        model: str = DEFAULT_MODEL,
        exclude: Sequence[str] | None = None,
        output: OutputMode | None = None,
        seed: str | None = None,
        locale: str | None = None,
        labels: LabelTable | Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
    ) -> DetectResult:
        """Find private and sensitive details in ``text`` (``POST /v1/detect``).

        Args:
            text: The text to scan.
            model: the Opami Protect model name. Defaults to ``"protect-v1"``, and is
                always sent. The SDK does not check the name: the API refuses a name
                it does not know. The default changes only in a minor release of this
                package.
            exclude: Entity types to leave alone. Not sent when ``None``.
            output: ``"detections"`` (API default), ``"placeholders"`` (labels
                such as ``[PERSON_1]``, plus the list ``protect()`` restores
                from) or ``"replace"`` (fake details in ``replaced_text``, spans
                in ``replacements``). Replace mode is live in 7 languages and billed at 2× the
                price of the other modes. It swaps each private detail for a
                realistic fake one, and the SDK cannot put the real details
                back. Not sent when ``None``.
            seed: Replace mode only. The same seed gives the same fake details.
                The API checks its length. Not sent when ``None``.
            locale: Replace mode only. The language of the fake details, for
                example ``"en-US"``, or ``"auto"``. The API decides which are
                supported. Not sent when ``None``.
            labels: Placeholders mode only. A label table that keeps the same
                labels across the calls of one conversation: a ``LabelTable``, or
                a dict such as ``{}`` (a new table) or a saved ``table.to_dict()``.
                The updated table is ``result.labels``. See ``conversation()`` for
                a helper that does this for you. Not sent when ``None``. Raises
                ``ValueError`` before any request with another ``output``, or
                with ``idempotency_key``: a call with ``labels`` is sent without an
                Idempotency-Key, so only a rate limit answer is retried (other
                retryable errors may come after the API accepted the call). The table holds real private
                details: store it as carefully as the original text.
            idempotency_key: Sent as the ``Idempotency-Key`` header, never in the
                body. If ``None``, the client generates a UUID4 for this call and
                reuses it on this call's retries (not with ``labels``). The API checks the value (1 to
                255 visible ASCII characters) and keeps a key for 24 hours
                after a call that charged or is still running, so reusing such
                a key makes the API answer 409 ``idempotency_key_reused``. A
                key from a call that ended with nothing charged is freed and
                can be reused. Pass your own key only if it is new for each
                request.

        The SDK checks only Python types. Limits on values (text length, number
        of ``exclude`` entries, ``seed`` length, supported ``locale`` and model
        names) are checked by the API: a value it refuses raises
        ``BadRequestError`` (or ``PayloadTooLargeError`` for a text or body that
        is too long).
        """
        return await self._send(
            DetectCall(
                text,
                model=model,
                exclude=exclude,
                output=output,
                seed=seed,
                locale=locale,
                labels=labels,
                idempotency_key=idempotency_key,
                max_retries=self._max_retries,
            )
        )

    async def protect(
        self,
        text: str,
        *,
        model: str = DEFAULT_MODEL,
        exclude: Sequence[str] | None = None,
        labels: LabelTable | Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
    ) -> Protected:
        """Hide the private and sensitive details of ``text`` for a model call.

        Makes one detect call with ``output="placeholders"``, billed as that
        call. Send ``.text`` to the model, then call ``.restore(answer)`` on the
        result to put the real details back into the answer. For replace mode,
        use ``detect(output="replace")``; it has no restore.

        The placeholder list holds the real private details: store it as
        carefully as the original text. This is pseudonymisation, not anonymity.

        Args:
            text: The text to protect.
            model: the Opami Protect model name. Defaults to ``"protect-v1"``, and is
                always sent. The SDK does not check the name: the API refuses a name
                it does not know. The default changes only in a minor release of this
                package.
            exclude: Entity types to leave alone. Not sent when ``None``.
            labels: A label table that keeps the same labels across the calls of
                one conversation: a ``LabelTable``, or a dict such as ``{}`` (a new
                table) or a saved ``table.to_dict()``. The updated table is
                ``result.labels``. Not sent when ``None``. Refused before any
                request together with ``idempotency_key``: a call with
                ``labels`` is sent without an Idempotency-Key, so only a 429 is
                retried. ``conversation()`` does this for you.
            idempotency_key: Sent as the ``Idempotency-Key`` header, never in the
                body. If ``None``, the client generates a UUID4 for this call and
                reuses it on this call's retries (not with ``labels``). The API checks the value (1 to
                255 visible ASCII characters) and keeps a key for 24 hours
                after a call that charged or is still running, so reusing such
                a key makes the API answer 409 ``idempotency_key_reused``. A
                key from a call that ended with nothing charged is freed and
                can be reused. Pass your own key only if it is new for each
                request.
        """
        return await self._send(
            ProtectCall(
                text,
                model=model,
                exclude=exclude,
                idempotency_key=idempotency_key,
                max_retries=self._max_retries,
                labels=labels,
            )
        )

    def session(
        self,
        *,
        model: str = DEFAULT_MODEL,
        exclude: Sequence[str] | None = None,
        max_chars: int = DEFAULT_MAX_CHARS,
        state: str | None = None,
    ) -> AsyncSession:
        """Start a session: one placeholder map for long texts and many documents.

        ``session.protect(text)`` splits a text longer than ``max_chars`` into
        overlapping parts and sends them one after another; every text the
        session protects shares its labels, linked by exact spelling.
        ``session.restore(answer)`` puts back every real detail the session
        has seen. The map stays in your process and is never sent to the API.
        It holds the real private details: treat it as carefully as the
        original texts.

        Args:
            model: The Opami Protect model name, used for every call of the
                session. Defaults to ``"protect-v1"``.
            exclude: Entity types to leave alone, used for every call. Not
                sent when ``None``.
                A list or tuple is copied here, so changing it later does not
                change the session.
            max_chars: The largest part, in code points. The default mirrors
                the production API's ``PROTECT_MAX_TEXT_CHARS``; pass your
                on-premise ``PROTECT_MAX_TEXT_CHARS`` if it is lower. Must be
                an int of at least 1,000: raises ``TypeError`` or
                ``ValueError`` here otherwise.
            state: A string from ``session.to_json()``, to continue a stored
                session: its labels are kept and new labels continue the
                numbering. The JSON holds the real private details, so
                store it as carefully as the original text. Raises
                ``TypeError`` when it is not a str or a JSON value has the
                wrong type, and ``ValueError`` when it is not valid JSON or
                not a valid session state. Messages name only a path and a
                type, never a value.

        The overlap between parts is billed: about 200 characters per extra
        part.
        """
        max_chars = check_max_chars(max_chars)
        return AsyncSession(
            self, model=model, exclude=exclude, max_chars=max_chars, state=load_state(state)
        )

    def conversation(
        self,
        labels: LabelTable | Mapping[str, object] | None = None,
        *,
        model: str = DEFAULT_MODEL,
        exclude: Sequence[str] | None = None,
        max_chars: int = DEFAULT_MAX_CHARS,
    ) -> AsyncConversation:
        """Start a conversation: the same labels across the calls of one chat.

        ``conversation.protect(text)`` sends the label table with each text and
        keeps the updated table, so ``Marta`` in a later text gets the label of
        ``Marta Silva`` from an earlier one. ``conversation.restore(answer)``
        puts the real details back, and ``conversation.labels`` is the table as a
        plain dict: save it with the chat and pass it as ``labels`` to continue
        later. Opami stores nothing; the table holds the real private details, so
        store it as carefully as the original texts. Use one conversation per chat
        and per end customer. This is for the cloud API; the self-hosted server
        has ``session()``.

        Args:
            labels: A saved table (``conversation.labels``, or a ``LabelTable``)
                to continue a conversation. ``None`` starts a new one. Raises
                ``TypeError`` or ``ValueError`` here when it is not a table.
            model: The Opami Protect model name, used for every call.
                Defaults to ``"protect-v1"``.
            exclude: Entity types to leave alone, used for every call. Not sent
                when ``None``. A list or tuple is copied here.
            max_chars: The largest part, in code points. A longer text is split
                into overlapping parts and the table is passed on from part to
                part. Must be an int of at least 1,000: raises ``TypeError`` or
                ``ValueError`` here otherwise.
        """
        max_chars = check_max_chars(max_chars)
        return AsyncConversation(
            self, labels=labels, model=model, exclude=exclude, max_chars=max_chars
        )

    async def _sleep(self, seconds: float) -> None:
        await anyio.sleep(seconds)

    async def __aenter__(self) -> "AsyncOpamiProtect":
        self._check_open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the connections. Safe to call twice.

        Use ``async with AsyncOpamiProtect(...) as client:`` or ``await aclose()``.
        One client may be shared across tasks on one event loop. Closing while
        a call is in flight is not supported.
        """
        if self._closed:
            return
        self._closed = True
        await self._client.aclose()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(base_url={self._base_url!r}, api_key={mask_api_key(self._api_key)!r})"
