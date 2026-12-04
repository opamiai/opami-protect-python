import json
import socket
from collections.abc import Iterator
from typing import NoReturn

import httpx
import pytest

from opami_protect import _config
from tests._readme import block_after, fenced_blocks, read_readme

# Values shown on the console quickstart (console/app/docs/page.tsx, read 20 Nov 2026).
# A change there reaches this SDK as a task; this test does not read the console repo.
CONSOLE_BASE_URL = "https://api-protect.opami.ai"
CONSOLE_KEY_ENV = "OPAMI_API_KEY"
CONSOLE_MODEL = "protect-v1"

TEST_KEY = "opk_readme_test_key"

BODY_QUICKSTART = {
    "request_id": "req_readme_1",
    "model": "protect-v1",
    "usage": {"characters": 39, "cost_eur": "0.00003900"},
    "placeholder_text": "Write to [PERSON_1] at [EMAIL_1].",
    "placeholders": [
        {
            "placeholder": "[PERSON_1]",
            "entity_id": "person.name#1",
            "type": "person.name.full",
            "text": "Zoë Müller",
        },
        {
            "placeholder": "[EMAIL_1]",
            "entity_id": "contact.email#1",
            "type": "contact.email",
            "text": "zoe@example.com",
        },
    ],
    "detections": [
        {
            "text": "Zoë Müller",
            "type": "person.name.full",
            "start": 9,
            "end": 19,
            "entity_id": "person.name#1",
        },
        {
            "text": "zoe@example.com",
            "type": "contact.email",
            "start": 23,
            "end": 38,
            "entity_id": "contact.email#1",
        },
    ],
}

_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


@pytest.fixture
def mocked_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[httpx.Request]]:
    """Answer the Opami API at the httpx transport classes; block sockets.

    Yields the list of recorded requests. The async README test reuses it.
    """
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST" and str(request.url) == f"{CONSOLE_BASE_URL}/v1/detect":
            return httpx.Response(200, json=BODY_QUICKSTART)
        return httpx.Response(599)

    def fake(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        return handler(request)

    async def afake(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return handler(request)

    def blocked(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("the README test must not open a network connection")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", afake)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    for name in _PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.delenv("OPAMI_BASE_URL", raising=False)
    monkeypatch.setenv(CONSOLE_KEY_ENV, TEST_KEY)
    yield requests


def _quickstart() -> str:
    return block_after(read_readme(), "## Quickstart", "python")


def _example_output() -> str:
    readme = read_readme()
    section = readme.split("## Quickstart", 1)[1].split("\n## ", 1)[0]
    blocks = fenced_blocks(section)
    seen_python = False
    for lang, code in blocks:
        if lang == "python":
            seen_python = True
        elif lang == "text" and seen_python:
            return code
    raise AssertionError("no text block after the quickstart python block")


def test_quickstart_runs_unchanged(
    mocked_api: list[httpx.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    exec(compile(_quickstart(), "README.md#quickstart", "exec"), {"__name__": "__main__"})

    assert len(mocked_api) == 1
    request = mocked_api[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api-protect.opami.ai/v1/detect"
    assert request.headers["authorization"] == f"Bearer {TEST_KEY}"
    assert json.loads(request.content) == {
        "model": "protect-v1",
        "text": "Write to Zoë Müller at zoe@example.com.",
        "output": "placeholders",
    }
    assert capsys.readouterr().out.rstrip("\n") == _example_output().rstrip("\n")


def test_restore_later_runs_unchanged(
    mocked_api: list[httpx.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    namespace: dict[str, object] = {"__name__": "__main__"}
    exec(compile(_quickstart(), "README.md#quickstart", "exec"), namespace)
    later = block_after(read_readme(), "### Restore later", "python")
    exec(compile(later, "README.md#restore-later", "exec"), namespace)

    assert len(mocked_api) == 1
    lines = capsys.readouterr().out.rstrip("\n").splitlines()
    assert lines[-1] == _example_output().rstrip("\n").splitlines()[-1]


def test_console_constants() -> None:
    readme = read_readme()
    for value in (CONSOLE_BASE_URL, CONSOLE_KEY_ENV, CONSOLE_MODEL):
        assert value in readme
    code = _quickstart()
    assert CONSOLE_KEY_ENV in code
    assert f'"{CONSOLE_MODEL}"' in code
    assert _config.DEFAULT_BASE_URL == CONSOLE_BASE_URL


def test_four_steps_in_order() -> None:
    code = _quickstart()
    protect = code.index(".protect(")
    model = code.index("call_model(protected.text)")
    restore = code.index(".restore(answer)")
    assert protect < model < restore


def test_async_block_runs_unchanged(
    mocked_api: list[httpx.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    code = block_after(read_readme(), "## Async", "python")
    exec(compile(code, "README.md#async", "exec"), {"__name__": "__main__"})

    assert len(mocked_api) == 1
    request = mocked_api[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api-protect.opami.ai/v1/detect"
    assert request.headers["authorization"] == f"Bearer {TEST_KEY}"
    assert json.loads(request.content) == {
        "model": "protect-v1",
        "text": "Write to Zoë Müller at zoe@example.com.",
        "output": "placeholders",
    }
    assert capsys.readouterr().out.rstrip("\n") == _example_output().rstrip("\n")


def _intro_blocks() -> tuple[str, str]:
    readme = read_readme()
    intro = readme.split("\n## Install\n", 1)[0]
    blocks = [code for lang, code in fenced_blocks(intro) if lang == "python"]
    assert len(blocks) == 1
    return blocks[0], intro


def test_intro_example_runs(
    mocked_api: list[httpx.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = _intro_blocks()
    exec(compile(code, "README.md#intro", "exec"), {"__name__": "__main__"})

    assert len(mocked_api) == 1
    assert mocked_api[0].headers["authorization"] == f"Bearer {TEST_KEY}"
    assert json.loads(mocked_api[0].content)["model"] == "protect-v1"
    expected = [line.split("  # ", 1)[1] for line in code.splitlines() if "print(" in line]
    assert capsys.readouterr().out.splitlines() == expected
