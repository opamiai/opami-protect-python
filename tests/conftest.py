import time
from collections.abc import Iterator

import anyio
import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def advance(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeClock]:
    fake = FakeClock()

    def fake_sleep(seconds: float) -> None:
        fake.advance(seconds)

    async def fake_anyio_sleep(delay: float) -> None:
        fake.advance(delay)

    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(anyio, "sleep", fake_anyio_sleep)
    yield fake
