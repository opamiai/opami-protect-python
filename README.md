# opami-protect

[![PyPI](https://img.shields.io/pypi/v/opami-protect)](https://pypi.org/project/opami-protect/)

A Python client that replaces personal data (PII) in LLM prompts with placeholders and puts the real details back on your machine; the model runs in the EU.

```python
from opami_protect import OpamiProtect

with OpamiProtect() as client:  # reads your key from OPAMI_API_KEY
    protected = client.protect("Write to Zoë Müller at zoe@example.com.", model="protect-v1")
    print(protected.text)  # Write to [PERSON_1] at [EMAIL_1].
    answer = f"Here is your draft: {protected.text}"  # call your model here
    print(protected.restore(answer))  # Here is your draft: Write to Zoë Müller at zoe@example.com.
```

Docs: https://console.opami.ai/docs. Benchmark: https://bench.opami.ai. Package: https://pypi.org/project/opami-protect/.

## Install

```bash
pip install opami-protect
```

It needs Python 3.10 or newer.

## Quickstart

Create an API key in the console at https://console.opami.ai/docs (the key starts with `opk_`), then set it in your shell:

```bash
export OPAMI_API_KEY="opk_..."
```

The client sends requests to `https://api-protect.opami.ai` and reads the key from `OPAMI_API_KEY`.

```python
from opami_protect import OpamiProtect


def call_model(prompt: str) -> str:
    # Put your OpenAI or own-model call here. It returns the answer text.
    return f"Here is your draft: {prompt}"


with OpamiProtect() as client:  # reads your key from OPAMI_API_KEY
    # Steps 1 and 2: send the text, get it back with placeholders.
    protected = client.protect("Write to Zoë Müller at zoe@example.com.", model="protect-v1")

print(protected.text)

# Step 3: call the model with the placeholder text.
answer = call_model(protected.text)

# Step 4: put the real details back, on your machine.
print(protected.restore(answer))
```

Example output:

```text
Write to [PERSON_1] at [EMAIL_1].
Here is your draft: Write to Zoë Müller at zoe@example.com.
```

- `protected.placeholders` holds the real details, so store it, or the `Protected` object, as carefully as the original text. See Restore later.
- Ask the model to keep placeholders exactly as written, because `restore()` matches them exactly.
- `restore()` runs on your machine. The API keeps nothing and has no restore endpoint.

### Restore later

When the model call runs later (a queue, a background job, another process), store the placeholder list with the job and rebuild from it. No client, no API key and no network are needed.

```python
import dataclasses
import json

from opami_protect import restore

# Save the list with the job. It holds the real details.
stored = json.dumps([dataclasses.asdict(p) for p in protected.placeholders])

# Later, anywhere: restore the answer from the stored list.
print(restore(answer, json.loads(stored)))
```

`stored` contains the real details (each entry's `text`), so keep it as carefully as the original text, and delete it when the answer is restored. `Protected.from_placeholders(json.loads(stored)).restore(answer)` gives the same result; that rebuilt object only restores, and its `text` is empty.

## Long texts and many documents

One call takes up to 20,000 characters on the cloud API. A longer text raises `TextTooLongError` from `protect()`. A session handles long texts, and keeps the same labels across many documents:

```python
from opami_protect import OpamiProtect


def call_model(prompt: str) -> str:
    # Put your model call here. It returns the answer text.
    return f"Here is your draft: {prompt}"


long_document = (
    "Ana Silva wrote this report for Rui Costa. " + "The team met again on Monday. " * 1000
)
second_document = "Please thank Ana Silva."

with OpamiProtect() as client:
    session = client.session()  # one session for all the texts that belong together

    first = session.protect(long_document)  # split into parts, sent one after another
    second = session.protect(second_document)  # the same value keeps the same label

    answer = call_model(first.text) + "\n" + call_model(second.text)
    print(session.restore(answer))  # restores the details of both documents
```

- `session.protect(text)` splits a long text at paragraph, sentence or word borders into parts of at most `max_chars` characters (default 20,000), with up to 200 characters of overlap between parts. On-premise users with a lower `PROTECT_MAX_TEXT_CHARS` pass it as `max_chars`: `client.session(max_chars=5000)`.
- One session keeps the same label for the same value across all its parts and documents. New values get the next number. `session.restore(answer)` restores any of them.
- Linking is by exact spelling, plus what the API grouped inside each part. "Ana Silva" and a lone "Dr. Silva" in another part can stay two labels. Two different people written with exactly the same name share one label, because the session cannot tell them apart. Check the label list if that matters to you.
- The overlap is billed: about 200 characters per extra part, around 1%. If a later part fails, the parts already answered are billed and the session is unchanged.
- The placeholder map stays in your process. Opami never receives or stores it: each request carries only its part of the text and the usual options.
- `session.to_json()` and `client.session(state=...)` save and continue a session. The JSON holds the real details, so store it as carefully as the original text.
- Do not merge the placeholder lists of separate `protect()` calls yourself: their numbers clash. Use a session instead.

## Keep the same labels across a conversation

On the cloud API, `[PERSON_1]` in one call is not `[PERSON_1]` in the next, because the numbers restart. A conversation keeps a label table, so the same person gets the same label in every message of one chat:

```python
from opami_protect import OpamiProtect

with OpamiProtect() as client:
    chat = client.conversation()  # one per chat and per end customer

    chat.protect("Marta Silva asked for a refund.")  # "[PERSON_1] asked for a refund."
    chat.protect("Marta called again. Rui Costa answered.")  # Marta keeps [PERSON_1]

    answer = "Please tell [PERSON_1] that [PERSON_2] will call back."  # your model's reply
    print(chat.restore(answer))  # the real names go back in, on your machine

    saved = chat.labels  # a plain dict: save it as JSON with the chat
    later = client.conversation(labels=saved)  # continue the chat later
```

- `chat.protect(text)` sends the table with the text and keeps the updated one. A text longer than 20,000 characters is split, and the table is passed from part to part.
- `chat.restore(answer)` puts back the text of the first entry of each label. A label it does not know stays as written. `restore(answer, chat.labels)` does the same without a conversation.
- `chat.labels` holds the real details, so store it as carefully as the original text. Opami stores nothing: you keep the table.
- Without a conversation, pass `labels={}` to `client.protect(...)` or `client.detect(..., output="placeholders")`, and read `result.labels`. `labels` cannot be used with `idempotency_key`, so such a call is sent without one and only a 429 is retried. This is for the cloud API; the self-hosted server has `session()`.

## Async

The async client does the same flow. It also reads your key from `OPAMI_API_KEY`.

```python
import asyncio

from opami_protect import AsyncOpamiProtect


async def call_model(prompt: str) -> str:
    # Put your OpenAI or own-model call here. It returns the answer text.
    return f"Here is your draft: {prompt}"


async def main() -> None:
    async with AsyncOpamiProtect() as client:  # reads your key from OPAMI_API_KEY
        protected = await client.protect(
            "Write to Zoë Müller at zoe@example.com.", model="protect-v1"
        )

    print(protected.text)
    answer = await call_model(protected.text)
    print(protected.restore(answer))


asyncio.run(main())
```

It prints the same two lines as the quickstart.

## Detect

`detect()` returns the private and sensitive details of a text with their positions, and nothing else:

```python
from opami_protect import OpamiProtect

with OpamiProtect() as client:
    result = client.detect("Write to Zoë Müller at zoe@example.com.", model="protect-v1")

for detection in result.detections:
    print(detection.type, detection.start, detection.end, detection.score)

print(result.usage.cost_eur)  # a Decimal, the price in euros
print(result.model_ms)  # the time the model took, in milliseconds
```

- Each detection has `text`, `type`, `start`, `end` and `score`. `start` and `end` are zero-based, end-exclusive Unicode code point offsets, so `text[start:end]` is the detail.
- `score` is the model's confidence, from 0 to 1. It is not calibrated: 0.95 does not mean right 95% of the time, so choose a cut-off from your own data. It is exactly 1 where the model gives no score (checksum-validated values such as an IBAN, rule matches, untyped spans) and when the API is older than the score.
- `model_ms` is the time the model itself took, in whole milliseconds: no queue, billing or network, so the time you measure is longer. `protect()` results have it too, summed over the parts of a long text. It is `None` if the API did not send it.
- `usage.cost_eur` is a `Decimal`, the price in euros, exact as the API sends it. `usage.characters` is the number of characters billed.

## Choose what stays visible

Pass `exclude` to keep some kinds of detail in the text. An entry is a category, a `category.sub` pair or a full type:

```python
from opami_protect import OpamiProtect

with OpamiProtect() as client:
    protected = client.protect(
        "Write to Zoë Müller at zoe@example.com.",
        model="protect-v1",
        exclude=["contact.email"],
    )
```

- An entry the API does not know comes back as a 400, raised as a typed error (`UnknownCategoryError`).
- The text is charged in full, including the parts you exclude.
- `exclude` takes at most 50 entries.

## Output modes

`detect()` takes `output=`:

- `"detections"` (the default): the list of detections and the usage.
- `"placeholders"`: also `placeholder_text` and `placeholders`. `protect()` uses this mode.
- `"replace"`: Replace mode is live in 7 languages and billed at 2× the price of the other modes. It swaps each private detail for a realistic fake one, and the SDK cannot put the real details back. `seed` and `locale` work only with this mode.

## Errors and retries

Every error the client or the API raises is an `OpamiProtectError`. (Bad arguments, such as a wrong type for `text` or a negative `max_retries`, raise `TypeError` or `ValueError` instead.) The tree is `OpamiProtectError` > `APIError` > (`APIStatusError`, which has one subclass per API code, for example `RateLimitedError` or `UnknownModelError`; and `APIConnectionError`, the request did not get a response, with its subclass `APITimeoutError` for a timeout). `APIError` carries `request_id`, `retry_after` and `may_have_run`. A plain `OpamiProtectError`, such as a closed client or a missing key, has none of them.

`max_retries` defaults to 2 (`0` turns retries off). One budget covers a whole call. Every attempt has a timeout of 65 s.

- 429 (`rate_limited`, `model_busy`) is retried after the `Retry-After` header, or after a backoff if the header is missing. A `Retry-After` over 60 s is raised at once, with `retry_after` set.
- 408 (any code) and 503 `service_unavailable` or `access_check_unavailable` are retried after about 0.5 s, then 1 s, then 2 s. Every attempt sends the same `Idempotency-Key`: the one you pass as `idempotency_key=`, or one the client makes for the call. These errors can come after the API accepted the call.
- A refused connection, a failed TLS handshake, a connect timeout or a pool timeout means nothing was sent. It is retried the same way, up to `max_retries` times, with the same `Idempotency-Key`. If the last attempt still fails, the error is raised with `may_have_run` False.
- 503 `model_unavailable`, a connection dropped after the request was sent, and a read or write timeout are not retried. `may_have_run` is True when the request may have reached the API, and then `str(err)` ends with "The call may have run.".
- A retry answered 409 `idempotency_key_reused` raises the error of the previous attempt, with `may_have_run` True. The 409 is its `__cause__`.
- Every other error is raised at once.

An admin-issued evaluation key that would pass its character cap gets 403 `evaluation_cap_reached`, raised as `EvaluationCapReachedError` (a `PermissionDeniedError`). It is not retried and `may_have_run` is False.

The on-premise runtime answers 503 with its own codes, each with its own class under `ServiceUnavailableError`: `LeaseExpiredError` (`lease_expired`), `LicenceStoppedError` (`licence_stopped`), `CapacityReachedError` (`capacity_reached`), `RuntimeRefusedError` (`runtime_refused`), `AgentStartingError` (`agent_starting`), `BuildNotAllowedError` (`build_not_allowed`), `LeaseInvalidError` (`lease_invalid`) and `PackageInvalidError` (`package_invalid`). The runtime processed nothing, so they are not retried and `may_have_run` is False. The message is the API's, unchanged.

```python
from opami_protect import APIError, OpamiProtect

with OpamiProtect() as client:
    try:
        protected = client.protect("Write to Zoë Müller at zoe@example.com.", model="protect-v1")
    except APIError as err:
        # str(err) holds no text. It can end with "The call may have run.".
        print(type(err).__name__, err.may_have_run)
        raise
```

## Privacy

The SDK never logs, prints or puts in an error message the text, the detections, the placeholders, the replacements, the `seed` or the key. Placeholders are pseudonymisation, not anonymity: a detail the model did not detect stays in the text as written.

The SDK has one logger, `opami_protect`. After an HTTP status of 429, 408 or 503, it writes one DEBUG line per retry, with only the method, the path, the status, the attempt, the wait and the `request_id`. A refused connection or a connect timeout is retried silently and writes no line. Nothing is logged when no retry happens. The logger has a `NullHandler`, so it is silent until you turn it on:

```python
import logging

logging.basicConfig()  # or add your own handler
logging.getLogger("opami_protect").setLevel(logging.DEBUG)
```

`httpx` logs the method, URL and status of each request at INFO. Neither logger holds the text or the key.

## The model

The model behind Opami Protect is closed and is not in this repo. It runs in our cloud in the EU, or on your own servers.

## Licence

MIT. See [LICENSE](https://github.com/opamiai/opami-protect-python/blob/main/LICENSE).

## Links

- Repository: https://github.com/opamiai/opami-protect-python
- PyPI: https://pypi.org/project/opami-protect/
- Console docs: https://console.opami.ai/docs
