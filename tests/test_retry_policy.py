import ast
from pathlib import Path
from typing import Any

import pytest

from opami_protect import _core
from opami_protect._config import check_max_retries
from opami_protect._errors import APIStatusError, ModelBusyError, RateLimitedError
from opami_protect._retry import backoff_delay, retry_delay

SRC = Path(__file__).resolve().parent.parent / "src" / "opami_protect" / "_retry.py"


def make(code: str, retry_after: int | None) -> APIStatusError:
    cls = ModelBusyError if code == "model_busy" else RateLimitedError
    return cls("m", status=429, code=code, retry_after=retry_after)


def jitter(monkeypatch: pytest.MonkeyPatch, value: float) -> None:
    monkeypatch.setattr(_core, "_jitter", lambda: value)


CODES = ["rate_limited", "model_busy"]


@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize(("ra", "want"), [(2, 2.0), (0, 0.0), (60, 60.0), (61, None), (120, None)])
def test_retry_after(code: str, ra: int, want: float | None) -> None:
    assert retry_delay(make(code, ra), retries_done=0, max_retries=2) == want


@pytest.mark.parametrize("code", CODES)
def test_backoff_without_retry_after(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    jitter(monkeypatch, 0)
    assert retry_delay(make(code, None), retries_done=0, max_retries=2) == 0.5
    assert retry_delay(make(code, None), retries_done=1, max_retries=2) == 1.0


@pytest.mark.parametrize(("done", "mx"), [(0, 0), (2, 2), (5, 5)])
def test_budget_used_up(done: int, mx: int) -> None:
    assert retry_delay(make("rate_limited", 2), retries_done=done, max_retries=mx) is None


def test_budget_left() -> None:
    assert retry_delay(make("rate_limited", 2), retries_done=1, max_retries=2) == 2.0


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "invalid_request"),
        (401, "key_expired"),
        (402, "insufficient_credit"),
        (403, "forbidden"),
        (404, None),
        (409, "idempotency_key_reused"),
        (413, "text_too_long"),
        (500, None),
        (429, "unknown_thing"),
        (429, None),
    ],
)
def test_not_retried(status: int, code: str | None) -> None:
    err = APIStatusError("m", status=status, code=code, retry_after=2)
    assert retry_delay(err, retries_done=0, max_retries=2) is None


def test_error_unchanged() -> None:
    err = RateLimitedError("msg", status=429, code="rate_limited", request_id="r1", retry_after=2)
    retry_delay(err, retries_done=0, max_retries=2)
    assert (err.retry_after, err.status, err.code, err.message, err.request_id) == (
        2,
        429,
        "rate_limited",
        "msg",
        "r1",
    )


def test_backoff_table(monkeypatch: pytest.MonkeyPatch) -> None:
    jitter(monkeypatch, 0)
    got = [backoff_delay(n) for n in range(6)]
    assert got == [0.5, 1.0, 2.0, 4.0, 8.0, 8.0]
    assert backoff_delay(10_000) == 8.0


def test_backoff_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    jitter(monkeypatch, 0.5)
    assert backoff_delay(0) == 0.5 * 0.875
    jitter(monkeypatch, 1 - 1e-12)
    assert backoff_delay(0) > 0.75 * 0.5


def test_backoff_patch_reaches(monkeypatch: pytest.MonkeyPatch) -> None:
    jitter(monkeypatch, 0)
    assert backoff_delay(0) == 0.5
    jitter(monkeypatch, 0.5)
    assert backoff_delay(0) == 0.4375


def test_backoff_real_jitter() -> None:
    for i in range(1000):
        n = i % 7
        base = min(0.5 * 2 ** min(n, 4), 8.0)
        d = backoff_delay(n)
        assert 0.75 * base < d <= base <= 8.0


@pytest.mark.parametrize("v", [0, 2, 10])
def test_check_ok(v: int) -> None:
    assert check_max_retries(v) == v


def test_check_int_subclass() -> None:
    class MyInt(int):
        pass

    out = check_max_retries(MyInt(3))
    assert out == 3
    assert type(out) is int


def test_check_negative() -> None:
    with pytest.raises(ValueError, match="^max_retries must be 0 or more$") as ei:
        check_max_retries(-1)
    assert ei.value.__context__ is None


@pytest.mark.parametrize("v", [True, False, 2.0, "2", None])
def test_check_type(v: Any) -> None:
    with pytest.raises(TypeError, match="^max_retries must be an int$") as ei:
        check_max_retries(v)
    assert ei.value.__context__ is None


def test_retry_imports() -> None:
    banned = {"httpx", "time", "anyio", "random", "logging"}
    bad_mods = {"_detect", "_client", "_async_client"}
    tree = ast.parse(SRC.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in banned
                assert a.name not in {f"opami_protect.{m}" for m in bad_mods}
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod.split(".")[0] not in banned
            if node.level == 1 and mod:
                assert mod not in bad_mods | {"_core"}
            if node.level == 0:
                assert mod not in {f"opami_protect.{m}" for m in bad_mods | {"_core"}}
            if node.level == 1 and not mod:
                assert not {a.name for a in node.names} & bad_mods


# TS-21 (T-46): 408 with any code, and 503 service_unavailable / access_check_unavailable.

TS21_CASES = [
    (408, "request_timeout"),
    (408, "brand_new_code"),
    (408, None),
    (503, "service_unavailable"),
    (503, "access_check_unavailable"),
]
TS21_IDS = [f"{s}-{c}" for s, c in TS21_CASES]


def make_status(status: int, code: str | None, retry_after: int | None = None) -> APIStatusError:
    return APIStatusError("m", status=status, code=code, retry_after=retry_after)


@pytest.mark.parametrize(("status", "code"), TS21_CASES, ids=TS21_IDS)
@pytest.mark.parametrize("ra", [None, 30])
def test_ts21_backoff(
    status: int, code: str | None, ra: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    jitter(monkeypatch, 0)
    err = make_status(status, code, ra)
    assert retry_delay(err, retries_done=0, max_retries=2) == 0.5
    assert retry_delay(err, retries_done=1, max_retries=2) == 1.0
    assert err.retry_after == ra


@pytest.mark.parametrize("code", ["model_unavailable", "brand_new_code", None])
def test_ts21_503_not_retried(code: str | None) -> None:
    assert retry_delay(make_status(503, code), retries_done=0, max_retries=2) is None
    assert retry_delay(make_status(503, code, 30), retries_done=0, max_retries=2) is None


@pytest.mark.parametrize(("status", "code"), TS21_CASES, ids=TS21_IDS)
@pytest.mark.parametrize(("done", "mx"), [(0, 0), (1, 1), (2, 2), (5, 5)])
def test_ts21_budget_used_up(status: int, code: str | None, done: int, mx: int) -> None:
    assert retry_delay(make_status(status, code), retries_done=done, max_retries=mx) is None
