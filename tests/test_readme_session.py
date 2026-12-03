import socket
from collections.abc import Iterator
from typing import NoReturn

import httpx
import pytest

from tests._fake_detect import Entry, FakeDetect
from tests._readme import block_after, read_readme

HEADING = "## Long texts and many documents"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeDetect]:
    """Answer POST /v1/detect with FakeDetect at the httpx transport; block sockets."""
    fake = FakeDetect([Entry("Ana Silva"), Entry("Rui Costa")], max_chars=20_000)

    def handle(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        return fake(request)

    def blocked(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("the README test must not open a network connection")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.delenv("OPAMI_BASE_URL", raising=False)
    monkeypatch.setenv("OPAMI_API_KEY", "opk_readme_test_key")
    yield fake


def test_long_texts_example_runs_and_restores(
    fake: FakeDetect, capsys: pytest.CaptureFixture[str]
) -> None:
    code = block_after(read_readme(), HEADING, "python")
    namespace: dict[str, object] = {"__name__": "__main__"}
    exec(compile(code, "README.md#long-texts", "exec"), namespace)

    long_document = namespace["long_document"]
    second_document = namespace["second_document"]
    assert isinstance(long_document, str) and isinstance(second_document, str)
    assert len(long_document) > 20_000
    assert len(fake.requests) >= 3  # two or more parts, then the second document
    assert all(len(text) <= 20_000 for text in fake.texts)
    assert fake.texts[-1] == second_document
    out = capsys.readouterr().out.rstrip("\n")
    prefix = "Here is your draft: "  # what the example's call_model adds
    assert out == prefix + long_document + "\n" + prefix + second_document
    assert out.replace(prefix, "") == long_document + "\n" + second_document
