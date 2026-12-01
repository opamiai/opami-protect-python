import ast
import re
from pathlib import Path

import pytest

import opami_protect
from opami_protect import _config
from opami_protect._config import (
    _HTTP_LOCAL_ONLY,
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
    USER_AGENT,
    build_headers,
    normalize_base_url,
    resolve_base_url,
)
from opami_protect._errors import OpamiProtectError


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("https://x.example", "https://x.example"),
        ("https://x.example/", "https://x.example"),
        ("https://x.example//", "https://x.example"),
        (" https://x.example/ ", "https://x.example"),
        ("https://x.example/proxy/", "https://x.example/proxy"),
        (DEFAULT_BASE_URL, DEFAULT_BASE_URL),
    ],
)
def test_normalize_ok(given: str, expected: str) -> None:
    assert normalize_base_url(given) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "x.example",
        "ftp://x.example",
        "https://x.example?a=1",
        "https://x.example#f",
        123,
    ],
)
def test_normalize_rejects(bad: object) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        normalize_base_url(bad)
    assert ei.value.__cause__ is None
    assert ei.value.__context__ is None
    if bad == 123:
        assert str(ei.value) == "base_url must be a string"


@pytest.mark.parametrize(
    "bad",
    [
        "https://secretuser:secretpass@x.example",
        "ftp://secrethost.example",
        "secrethost.example",
        "https://secrethost.example?secretq=1",
        "https://secrethost.example#secretfrag",
    ],
)
def test_not_echoed(bad: str) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        normalize_base_url(bad)
    for text in (str(ei.value), repr(ei.value)):
        assert bad not in text
        for token in (
            "secretuser",
            "secretpass",
            "secrethost",
            "secretq",
            "secretfrag",
        ):
            assert token not in text


def test_build_headers() -> None:
    assert build_headers("opk_a") == {
        "Authorization": "Bearer opk_a",
        "Content-Type": "application/json",
        "User-Agent": f"opami-protect-python/{opami_protect.__version__}",
    }


def test_constants() -> None:
    assert re.match(r"^opami-protect-python/\d+\.\d+\.\d+", USER_AGENT)
    assert DEFAULT_TIMEOUT == 65.0
    assert _config.DETECT_PATH == "/v1/detect"


def test_resolve_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPAMI_BASE_URL", raising=False)
    assert resolve_base_url(None) == DEFAULT_BASE_URL
    monkeypatch.setenv("OPAMI_BASE_URL", "https://y.example")
    assert resolve_base_url(None) == "https://y.example"
    assert resolve_base_url("https://x.example/") == "https://x.example"
    monkeypatch.setenv("OPAMI_BASE_URL", "")
    assert resolve_base_url(None) == DEFAULT_BASE_URL
    monkeypatch.setenv("OPAMI_BASE_URL", "secrethost.example")
    with pytest.raises(OpamiProtectError) as ei:
        resolve_base_url(None)
    assert "secrethost" not in str(ei.value)
    assert "secrethost" not in repr(ei.value)


def test_environ_only_in_resolvers() -> None:
    src = Path(opami_protect.__file__).parent
    allowed = {"resolve_api_key", "resolve_base_url"}
    for path in src.rglob("*.py"):
        tree = ast.parse(path.read_text())
        allowed_nodes: set[int] = set()
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name in allowed:
                allowed_nodes.update(id(n) for n in ast.walk(fn))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in ("environ", "getenv")
                and id(node) not in allowed_nodes
            ):
                raise AssertionError(f"{path}:{node.lineno}")


@pytest.mark.parametrize(
    "bad",
    [
        "https://xn--zz.example",
        "https://xn--secrethost-9ja.example",
        "https://@x.example",
    ],
)
def test_idna_and_empty_userinfo_rejected(bad: str) -> None:
    with pytest.raises(OpamiProtectError) as ei:
        normalize_base_url(bad)
    err = ei.value
    assert err.__cause__ is None
    assert err.__context__ is None
    assert "secrethos" not in str(err)
    assert "secrethos" not in repr(err)


def test_idna_env_not_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_BASE_URL", "https://xn--secrethost-9ja.example")
    with pytest.raises(OpamiProtectError) as ei:
        resolve_base_url(None)
    assert "secrethos" not in str(ei.value)
    assert "secrethos" not in repr(ei.value)


LOCAL_OK = [
    "http://localhost:8080",
    "http://LOCALHOST",
    "http://127.0.0.1",
    "http://127.1.2.3:9",
    "http://[::1]:8000/proxy",
    "http://[0:0:0:0:0:0:0:1]",
    "http://127.0.0.1/",
]

HTTP_REFUSED = [
    "http://secrethost.example",
    "http://10.0.0.5",
    "http://0.0.0.0",
    "http://localhost.example",
    "http://localhost.",
    "http://127.1",
    "http://2130706433",
    "http://0x7f.0.0.1",
    "http://[::ffff:127.0.0.1]",
    "http://[::1%251]",
    "http://127.0.0.1.example",
]


@pytest.mark.parametrize("given", LOCAL_OK)
def test_http_local_accepted(given: str) -> None:
    assert normalize_base_url(given) == given.rstrip("/")
    assert resolve_base_url(given) == given.rstrip("/")


@pytest.mark.parametrize("bad", HTTP_REFUSED)
def test_http_non_local_refused(bad: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPAMI_BASE_URL", raising=False)
    for call in (
        lambda: normalize_base_url(bad),
        lambda: resolve_base_url(bad),
        lambda: _via_env(monkeypatch, bad),
    ):
        with pytest.raises(OpamiProtectError) as ei:
            call()
        err = ei.value
        assert str(err) == _HTTP_LOCAL_ONLY
        assert err.__cause__ is None
        assert err.__context__ is None
        assert "secrethost" not in str(err)
        assert "secrethost" not in repr(err)


def _via_env(monkeypatch: pytest.MonkeyPatch, value: str) -> str:
    monkeypatch.setenv("OPAMI_BASE_URL", value)
    return resolve_base_url(None)


def test_http_env_refused_but_argument_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAMI_BASE_URL", "http://x.example")
    assert resolve_base_url("https://y.example") == "https://y.example"


def test_http_userinfo_keeps_existing_message() -> None:
    with pytest.raises(OpamiProtectError) as ei:
        normalize_base_url("http://user@x.example")
    assert str(ei.value) != _HTTP_LOCAL_ONLY
    assert "user info" in str(ei.value)
