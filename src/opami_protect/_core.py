"""Shared, I/O-free call core used by both clients (TS-6).

A call object holds the arguments, the Idempotency-Key and the attempt count,
and decides what each response means. It never does I/O, sleeps or reads the
clock, and this module has no JSON encoder (``_detect.encode_json`` is the
only one).

Other modules must ``from . import _core`` and call ``_core.new_idempotency_key()``
and ``_core._jitter()`` at call time. They must never write
``from ._core import _jitter`` or ``from ._core import new_idempotency_key``:
that binds the original function, so test patches would not reach it.
"""

import random
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar

import httpx

T = TypeVar("T", covariant=True)
R = TypeVar("R")


@dataclass(frozen=True)
class RequestSpec:
    method: str
    path: str
    content: bytes = field(repr=False)
    headers: Mapping[str, str]  # per-call headers only


@dataclass(frozen=True)
class Done(Generic[T]):
    value: T


@dataclass(frozen=True)
class Retry:
    delay: float  # seconds, >= 0


class Call(Protocol[T]):
    def next_request(self) -> RequestSpec: ...

    def on_response(self, response: httpx.Response) -> Done[T] | Retry: ...

    def on_request_error(self, exc: httpx.RequestError) -> Done[T] | Retry: ...


def new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _jitter() -> float:
    return random.random()
