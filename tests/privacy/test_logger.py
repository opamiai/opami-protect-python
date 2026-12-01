"""R-23 (TS-23 sections 1-4): the logger, the retry debug record, RequestSpec repr, source rules."""

import ast
import logging
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from opami_protect import APIStatusError, AsyncOpamiProtect, OpamiProtect, _core
from opami_protect._core import RequestSpec
from opami_protect._log import RETRY_MESSAGE, log_retry

SRC = Path(__file__).resolve().parents[2] / "src" / "opami_protect"
OK = {
    "request_id": "r1",
    "model": "protect-v1",
    "detections": [],
    "usage": {"characters": 1, "cost_eur": "0.0001"},
}
Reply = Callable[[int], httpx.Response]


def err(status: int, code: str, retry_after: str | None = None) -> Reply:
    def reply(i: int) -> httpx.Response:
        headers = {} if retry_after is None else {"Retry-After": retry_after}
        return httpx.Response(
            status,
            json={"error": {"code": code, "message": "m"}, "request_id": f"req-{i}"},
            headers=headers,
        )

    return reply


def ok(i: int) -> httpx.Response:
    return httpx.Response(200, json=OK)


def connect_error(i: int) -> httpx.Response:
    raise httpx.ConnectError("boom")


async def run(
    cls: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    replies: list[Reply],
) -> tuple[list[tuple[Any, ...]], list[float], Exception | None]:
    monkeypatch.setattr(_core, "_jitter", lambda: 0.0)
    sleeps: list[float] = []
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        i = count
        count += 1
        return replies[i](i)

    error: Exception | None = None
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        if cls is OpamiProtect:
            monkeypatch.setattr(cls, "_sleep", lambda self, s: sleeps.append(s))
            client = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
            try:
                client.detect("x")
            except (APIStatusError, httpx.RequestError, Exception) as exc:
                error = exc
            finally:
                client.close()
        else:

            async def fake(self: Any, s: float) -> None:
                sleeps.append(s)

            monkeypatch.setattr(cls, "_sleep", fake)
            aclient = cls(api_key="opk_test", _transport=httpx.MockTransport(handler))
            try:
                await aclient.detect("x")
            except Exception as exc:
                error = exc
            finally:
                await aclient.aclose()
    records = [(r.msg, r.args) for r in caplog.records if r.name == "opami_protect"]
    return records, sleeps, error


def test_log_retry_record(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        log_retry(method="POST", path="/v1/detect", status=429, attempt=1, wait=2.0, request_id="r")
    recs = [r for r in caplog.records if r.name == "opami_protect"]
    assert len(recs) == 1
    r = recs[0]
    assert r.levelno == logging.DEBUG
    assert r.msg is RETRY_MESSAGE
    assert r.args == ("POST", "/v1/detect", 429, 1, 2.0, "r")
    assert r.getMessage() == (
        "retrying POST /v1/detect after HTTP 429 on attempt 1; waiting 2.000 s (request_id r)"
    )


CLIENTS = [OpamiProtect, AsyncOpamiProtect]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_one_retry_one_record(
    cls: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    records, sleeps, error = await run(
        cls, monkeypatch, caplog, [err(429, "rate_limited", "2"), ok]
    )
    assert error is None
    assert sleeps == [2.0]
    assert [a for _, a in records] == [("POST", "/v1/detect", 429, 1, 2.0, "req-0")]
    assert all(m is RETRY_MESSAGE for m, _ in records)


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_exhausted_retries_no_third_record(
    cls: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    r = err(429, "rate_limited", "1")
    records, _, error = await run(cls, monkeypatch, caplog, [r, r, r, ok])
    assert isinstance(error, APIStatusError)
    assert [a for _, a in records] == [
        ("POST", "/v1/detect", 429, 1, 1.0, "req-0"),
        ("POST", "/v1/detect", 429, 2, 1.0, "req-1"),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_408_record(
    cls: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    records, sleeps, error = await run(cls, monkeypatch, caplog, [err(408, "request_timeout"), ok])
    assert error is None
    assert len(records) == 1
    assert len(sleeps) == 1
    assert records[0][1] == ("POST", "/v1/detect", 408, 1, sleeps[0], "req-0")


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("replies", [[ok], [err(400, "invalid_request")]])
async def test_no_retry_no_record(
    cls: Any,
    replies: list[Reply],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    records, _, _ = await run(cls, monkeypatch, caplog, replies)
    assert records == []


@pytest.mark.anyio
@pytest.mark.parametrize("cls", CLIENTS)
async def test_connect_retry_no_record(
    cls: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    records, sleeps, error = await run(cls, monkeypatch, caplog, [connect_error, ok])
    assert records == []
    assert len(sleeps) == 1
    assert error is None


@pytest.mark.anyio
async def test_sync_async_identical(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    replies = [err(429, "rate_limited", "1"), err(408, "request_timeout"), ok]
    sync, _, _ = await run(OpamiProtect, monkeypatch, caplog, replies)
    asyn, _, _ = await run(AsyncOpamiProtect, monkeypatch, caplog, replies)
    assert sync == asyn
    assert len(sync) == 2


def test_request_spec_repr_hides_content() -> None:
    spec = RequestSpec("POST", "/v1/detect", b"SECRET-BODY", {"Idempotency-Key": "k"})
    assert "SECRET-BODY" not in repr(spec)
    assert spec == RequestSpec("POST", "/v1/detect", b"SECRET-BODY", {"Idempotency-Key": "k"})
    assert spec != RequestSpec("POST", "/v1/detect", b"OTHER", {"Idempotency-Key": "k"})


def test_logger_setup_in_subprocess() -> None:
    code = (
        "import logging, opami_protect\n"
        "lg = logging.getLogger('opami_protect')\n"
        "assert len(lg.handlers) == 1 and type(lg.handlers[0]) is logging.NullHandler, lg.handlers\n"
        "assert lg.level == logging.NOTSET\n"
        "assert logging.root.handlers == []\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def _trees() -> list[tuple[Path, ast.Module]]:
    return [(p, ast.parse(p.read_text())) for p in sorted(SRC.rglob("*.py"))]


def test_only_log_imports_logging() -> None:
    for path, tree in _trees():
        found = any(
            (isinstance(n, ast.Import) and any(a.name.split(".")[0] == "logging" for a in n.names))
            or (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "logging")
            for n in ast.walk(tree)
        )
        assert found == (path.name == "_log.py"), path


def test_log_module_rules() -> None:
    tree = ast.parse((SRC / "_log.py").read_text())
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "logger"
        and n.func.attr != "addHandler"
    ]
    assert len(calls) == 1
    call = calls[0]
    assert isinstance(call.func, ast.Attribute) and call.func.attr == "debug"
    assert isinstance(call.args[0], ast.Name) and call.args[0].id == "RETRY_MESSAGE"
    assert call.keywords == []
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "log_retry")
    a = fn.args
    assert a.args == [] and a.posonlyargs == [] and a.vararg is None and a.kwarg is None
    assert [k.arg for k in a.kwonlyargs] == [
        "method",
        "path",
        "status",
        "attempt",
        "wait",
        "request_id",
    ]


def test_no_print_or_std_streams() -> None:
    for path, tree in _trees():
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                assert n.func.id != "print", path
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                assert not (n.value.id == "sys" and n.attr in ("stdout", "stderr")), path


def test_warnings_warn_literal_only() -> None:
    for path, tree in _trees():
        for n in ast.walk(tree):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "warn"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "warnings"
            ):
                assert n.args and isinstance(n.args[0], ast.Constant), path
                assert isinstance(n.args[0].value, str), path


def test_log_not_exported() -> None:
    import opami_protect

    assert not any("log" in name.lower() for name in opami_protect.__all__)
