"""Test-only call objects shared by test_core_loop.py and test_lifecycle.py."""

from collections.abc import Sequence
from typing import Any

import httpx

from opami_protect._config import DETECT_PATH
from opami_protect._core import Done, RequestSpec, Retry

Step = Done[Any] | Retry | BaseException


class FakeCall:
    """Plays scripted steps; each response/error consumes the next step."""

    def __init__(
        self,
        steps: Sequence[Step] = (Done("ok"),),
        *,
        content: bytes = b"{}",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.steps = list(steps)
        self.content = content
        self.headers = headers if headers is not None else {"Idempotency-Key": "k-1"}
        self.requests = 0
        self.responses: list[httpx.Response] = []
        self.errors: list[httpx.RequestError] = []

    def next_request(self) -> RequestSpec:
        self.requests += 1
        return RequestSpec("POST", DETECT_PATH, self.content, self.headers)

    def _step(self) -> Done[Any] | Retry:
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def on_response(self, response: httpx.Response) -> Done[Any] | Retry:
        self.responses.append(response)
        return self._step()

    def on_request_error(self, exc: httpx.RequestError) -> Done[Any] | Retry:
        self.errors.append(exc)
        return self._step()
