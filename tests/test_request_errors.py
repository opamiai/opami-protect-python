"""Unit tests for APIConnectionError, APITimeoutError and _request_errors (TS-19)."""

from __future__ import annotations

import ast
import pickle
from pathlib import Path

import httpx
import pytest

import opami_protect
from opami_protect import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    OpamiProtectError,
    _request_errors,
)
from opami_protect._request_errors import error_from_request_error, was_sent

NOT_SENT = {"ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError"}
TIMEOUTS = {"ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout"}
LEAVES = [
    httpx.ConnectTimeout,
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.PoolTimeout,
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.CloseError,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
    httpx.RemoteProtocolError,
    httpx.DecodingError,
    httpx.TooManyRedirects,
]
SECRETS = ["SECRET-MSG-4b1d", "opk_SECRETKEY", "SECRET-TEXT", "x.example"]


def _build(cls: type[httpx.RequestError]) -> httpx.RequestError:
    request = httpx.Request(
        "POST",
        "https://x.example/v1/detect",
        headers={"Authorization": "Bearer opk_SECRETKEY"},
        content=b"SECRET-TEXT",
    )
    return cls("SECRET-MSG-4b1d", request=request)


def _expected(name: str) -> tuple[type[APIConnectionError], str, str]:
    timeout = name in TIMEOUTS
    sent = name not in NOT_SENT
    if timeout and sent:
        msg = f"Timed out waiting for Opami Protect ({name})."
    elif timeout:
        msg = f"Timed out connecting to Opami Protect ({name}). The request was not sent."
    elif sent:
        msg = f"The connection to Opami Protect failed ({name})."
    else:
        msg = f"Could not connect to Opami Protect ({name}). The request was not sent."
    full = msg + (" The call may have run." if sent else "")
    return (APITimeoutError if timeout else APIConnectionError), msg, full


@pytest.mark.parametrize("cls", LEAVES, ids=lambda c: c.__name__)
def test_mapping(cls: type[httpx.RequestError]) -> None:
    exc = _build(cls)
    name = cls.__name__
    err = error_from_request_error(exc)
    err_cls, message, full = _expected(name)
    assert type(err) is err_cls
    assert was_sent(exc) is (name not in NOT_SENT)
    assert err.may_have_run == was_sent(exc)
    assert err.message == message
    assert str(err) == full
    assert str(err).count("The call may have run.") == (1 if was_sent(exc) else 0)
    for secret in SECRETS:
        assert secret not in str(err)
        assert secret not in repr(err)
        assert secret not in repr(err.args)
    assert err.status is None
    assert err.code is None
    assert err.request_id is None
    assert err.retry_after is None


def _leaves(cls: type[httpx.RequestError]) -> set[type[httpx.RequestError]]:
    subs = [s for s in cls.__subclasses__() if s.__module__.split(".")[0] == "httpx"]
    if not subs:
        return {cls}
    found: set[type[httpx.RequestError]] = set()
    for sub in subs:
        found |= _leaves(sub)
    return found


def test_every_httpx_leaf_is_covered() -> None:
    assert _leaves(httpx.RequestError) <= set(LEAVES)


def test_unknown_transport_error_counts_as_sent() -> None:
    class Novel(httpx.TransportError):
        pass

    assert was_sent(Novel("m")) is True


def test_class_tree() -> None:
    assert issubclass(APITimeoutError, APIConnectionError)
    for cls in (APIConnectionError, APITimeoutError):
        assert issubclass(cls, APIError)
        assert issubclass(cls, OpamiProtectError)
        assert not issubclass(cls, APIStatusError)
        assert "__init__" not in cls.__dict__
        assert "__str__" not in cls.__dict__
        err = cls("m")
        assert err.status is None
        assert err.code is None
        assert err.request_id is None
        assert err.retry_after is None


def test_str_args_pickle() -> None:
    assert str(APIConnectionError("m")) == "m"
    assert APIConnectionError("m").args == ("m",)
    for cls in (APIConnectionError, APITimeoutError):
        for flag in (True, False):
            back = pickle.loads(pickle.dumps(cls("m", may_have_run=flag)))
            assert type(back) is cls
            assert back.message == "m"
            assert back.may_have_run is flag


def test_exports() -> None:
    assert "APIConnectionError" in opami_protect.__all__
    assert "APITimeoutError" in opami_protect.__all__
    assert "was_sent" not in opami_protect.__all__
    assert "error_from_request_error" not in opami_protect.__all__


def _is_name_of_type_call(node: ast.Name, parent: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    if not (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Name)
        and parent.func.id == "type"
        and parent.args == [node]
        and not parent.keywords
    ):
        return False
    grand = parents.get(parent)
    return isinstance(grand, ast.Attribute) and grand.attr == "__name__"


def test_exc_is_used_only_safely() -> None:
    path = Path(_request_errors.__file__)
    tree = ast.parse(path.read_text())
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    seen = 0
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and node.id == "exc"):
            continue
        parent = parents[node]
        if isinstance(parent, ast.arg):
            continue
        seen += 1
        ok = _is_name_of_type_call(node, parent, parents)
        if (
            isinstance(parent, ast.Call)
            and isinstance(parent.func, ast.Name)
            and parent.args
            and parent.args[0] is node
        ):
            if parent.func.id == "isinstance":
                ok = True
            if parent.func.id == "was_sent" and len(parent.args) == 1 and not parent.keywords:
                ok = True
        assert ok, f"unsafe use of exc at line {node.lineno}"
    assert seen >= 3


def test_imports() -> None:
    tree = ast.parse(Path(_request_errors.__file__).read_text())
    banned = {"_core", "_detect", "_retry", "_client", "_async_client"}
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom):
            names = (node.module or "").split(".") + [a.name for a in node.names]
        elif isinstance(node, ast.Import):
            names = [p for a in node.names for p in a.name.split(".")]
        assert not banned & set(names)
