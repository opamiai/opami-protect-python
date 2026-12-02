"""Unit tests for the API error tree and error_from_response (TS-18, R-18). Offline, no client."""

from __future__ import annotations

import pickle
import subprocess
import sys

import httpx
import pytest
from typing_extensions import assert_type

import opami_protect
from opami_protect import APIError, APIStatusError, BadRequestError, OpamiProtectError
from opami_protect._errors import _CODE_CLASSES, _STATUS_CLASSES, error_from_response
from tests._error_table import ERROR_ROWS, GROUP_CODES

ROW_IDS = [f"{status}-{code}" for status, code, _, _ in ERROR_ROWS]
RETRY_ROWS = [row for row in ERROR_ROWS if row[0] in (429, 503)]
GROUP_NAMES = sorted({group for _, _, group, _ in ERROR_ROWS})


def _cls(name: str) -> type[APIStatusError]:
    cls = getattr(opami_protect, name)
    assert isinstance(cls, type) and issubclass(cls, APIStatusError)
    return cls


def _response(status: int, code: str, *, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "error": {"code": code, "message": f"m-{code}"},
            "request_id": f"req-{code}",
        },
        headers=headers,
    )


# --- Tree -----------------------------------------------------------------


@pytest.mark.parametrize(("status", "code", "group_name", "code_name"), ERROR_ROWS, ids=ROW_IDS)
def test_tree(status: int, code: str, group_name: str, code_name: str) -> None:
    group = _cls(group_name)
    cls = _cls(code_name)
    for base in (group, APIStatusError, APIError, OpamiProtectError, Exception):
        assert issubclass(cls, base)
    if code in GROUP_CODES:
        assert cls is group
    else:
        assert cls is not group
        assert cls.__bases__ == (group,)
        assert "__init__" not in cls.__dict__


@pytest.mark.parametrize("group_name", GROUP_NAMES)
def test_group_classes_are_direct_status_errors(group_name: str) -> None:
    group = _cls(group_name)
    assert group.__bases__ == (APIStatusError,)
    assert "__init__" not in group.__dict__


def test_group_codes_are_the_group_class() -> None:
    rows = {code: (group, name) for _, code, group, name in ERROR_ROWS}
    for code in GROUP_CODES:
        group, name = rows[code]
        assert group == name


def test_base_classes() -> None:
    assert APIStatusError.__bases__ == (APIError,)
    assert APIError.__bases__ == (OpamiProtectError,)


@pytest.mark.parametrize(("status", "code", "group_name", "code_name"), ERROR_ROWS, ids=ROW_IDS)
def test_naming_rule(status: int, code: str, group_name: str, code_name: str) -> None:
    expected = "".join(p[:1].upper() + p[1:].lower() for p in code.split("_")) + "Error"
    assert code_name == expected


def test_tables_match_error_rows() -> None:
    assert len(ERROR_ROWS) == 30
    source = {key: cls.__name__ for key, cls in _CODE_CLASSES.items()}
    copy = {(status, code): name for status, code, _, name in ERROR_ROWS}
    assert source == copy
    assert set(_STATUS_CLASSES) == {400, 401, 402, 403, 408, 409, 413, 429, 503}
    groups = {status: group for status, _, group, _ in ERROR_ROWS}
    assert {s: c.__name__ for s, c in _STATUS_CLASSES.items()} == groups


def test_tables_are_read_only() -> None:
    with pytest.raises(TypeError):
        _STATUS_CLASSES[404] = APIStatusError  # type: ignore[index]
    with pytest.raises(TypeError):
        _CODE_CLASSES[(404, "x")] = APIStatusError  # type: ignore[index]


# --- Mapping (R-18) -------------------------------------------------------


@pytest.mark.parametrize(("status", "code", "group_name", "code_name"), ERROR_ROWS, ids=ROW_IDS)
def test_mapping(status: int, code: str, group_name: str, code_name: str) -> None:
    err = error_from_response(_response(status, code))
    assert type(err) is getattr(opami_protect, code_name)
    assert isinstance(err, APIStatusError)
    assert isinstance(err, OpamiProtectError)
    assert err.status == status
    assert err.code == code
    assert err.message == f"m-{code}"
    assert err.request_id == f"req-{code}"
    assert err.retry_after is None


def test_known_code_with_other_status_gets_status_group() -> None:
    err = error_from_response(_response(409, "invalid_request"))
    assert type(err) is opami_protect.ConflictError
    assert err.code == "invalid_request"


# --- Retry-After ----------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "group_name", "code_name"),
    RETRY_ROWS,
    ids=[f"{s}-{c}" for s, c, _, _ in RETRY_ROWS],
)
def test_retry_after_on_429_and_503(
    status: int, code: str, group_name: str, code_name: str
) -> None:
    err = error_from_response(_response(status, code, headers={"Retry-After": "7"}))
    assert type(err) is getattr(opami_protect, code_name)
    assert err.retry_after == 7
    assert error_from_response(_response(status, code)).retry_after is None


@pytest.mark.parametrize(("value", "expected"), [("7", 7), (" 7 ", 7), ("0", 0)])
def test_retry_after_valid(value: str, expected: int) -> None:
    err = error_from_response(_response(429, "rate_limited", headers={"Retry-After": value}))
    assert err.retry_after == expected


@pytest.mark.parametrize(
    "value",
    ["Wed, 21 Oct 2026 07:28:00 GMT", "-1", "1.5", "", "７", "12345678901"],
)
def test_retry_after_invalid(value: str) -> None:
    # Header values as UTF-8 bytes: httpx refuses a non-ASCII str value ("７").
    resp = httpx.Response(
        429,
        json={"error": {"code": "rate_limited", "message": "m"}},
        headers=[(b"Retry-After", value.encode("utf-8"))],
    )
    assert resp.headers.get("retry-after") == value
    assert error_from_response(resp).retry_after is None


def test_retry_after_on_any_status() -> None:
    err = error_from_response(_response(401, "key_expired", headers={"Retry-After": "7"}))
    assert err.retry_after == 7


# --- Defensive parsing ----------------------------------------------------


def test_non_json_body() -> None:
    err = error_from_response(httpx.Response(502, content=b"<html>bad gateway</html>"))
    assert type(err) is APIStatusError
    assert err.status == 502
    assert err.code is None
    assert err.message == "HTTP 502"
    assert err.__cause__ is None
    assert err.__context__ is None
    assert "bad gateway" not in str(err)
    assert "bad gateway" not in repr(err)


@pytest.mark.parametrize(
    "body",
    [[], {"error": "x"}, {"error": {"code": 5}}],
    ids=["list", "error-str", "code-int"],
)
def test_malformed_json_body(body: object) -> None:
    err = error_from_response(httpx.Response(400, json=body))
    assert type(err) is BadRequestError
    assert err.code is None
    assert err.message == "HTTP 400"
    assert err.request_id is None


def test_deep_nesting() -> None:
    err = error_from_response(httpx.Response(400, content=b"[" * 100_000))
    assert type(err) is BadRequestError
    assert err.code is None
    assert err.__context__ is None


def test_request_id_header_fallback() -> None:
    resp = httpx.Response(
        401,
        json={"error": {"code": "unauthorized", "message": "m"}},
        headers={"x-request-id": "req_h"},
    )
    assert error_from_response(resp).request_id == "req_h"


def test_request_id_body_wins_over_header() -> None:
    resp = _response(401, "unauthorized", headers={"x-request-id": "req_h"})
    assert error_from_response(resp).request_id == "req-unauthorized"


def test_empty_request_id_falls_back_to_header() -> None:
    resp = httpx.Response(
        401,
        json={"error": {"code": "unauthorized", "message": "m"}, "request_id": ""},
        headers={"x-request-id": "req_h"},
    )
    assert error_from_response(resp).request_id == "req_h"


# --- str / repr / args ----------------------------------------------------


def test_str_repr_args_full() -> None:
    err = error_from_response(
        httpx.Response(
            401,
            json={
                "error": {"code": "key_expired", "message": "Key expired."},
                "request_id": "req_abc",
                "echo": "SECRET-TEXT",
            },
        )
    )
    assert str(err) == "401 key_expired: Key expired. (request_id req_abc)"
    assert repr(err) == (
        "KeyExpiredError(status=401, code='key_expired', message='Key expired.', "
        "request_id='req_abc', retry_after=None, may_have_run=False)"
    )
    assert err.args == (str(err),)
    for text in (str(err), repr(err), repr(err.args)):
        assert "SECRET-TEXT" not in text


def test_str_without_code_and_request_id() -> None:
    err = APIStatusError("m", status=502)
    assert str(err) == "502: m"
    assert repr(err) == (
        "APIStatusError(status=502, code=None, message='m', request_id=None, retry_after=None, may_have_run=False)"
    )
    assert err.args == ("502: m",)


def test_str_without_code_with_request_id() -> None:
    err = APIStatusError("m", status=502, request_id="r", retry_after=3)
    assert str(err) == "502: m (request_id r)"
    assert repr(err) == (
        "APIStatusError(status=502, code=None, message='m', request_id='r', retry_after=3, may_have_run=False)"
    )


def test_str_with_code_without_request_id() -> None:
    err = opami_protect.KeyExpiredError("expired", status=401, code="key_expired")
    assert str(err) == "401 key_expired: expired"
    assert err.args == ("401 key_expired: expired",)


def test_status_none() -> None:
    assert str(APIError("m")) == "m"
    assert str(APIError("m", request_id="r")) == "m (request_id r)"
    assert str(APIError("m", code="c")) == "m"
    assert APIError("m").args == ("m",)
    assert repr(APIError("m")) == (
        "APIError(status=None, code=None, message='m', request_id=None, retry_after=None, may_have_run=False)"
    )


# --- Read-only ------------------------------------------------------------


@pytest.mark.parametrize("attr", ["status", "code", "message", "request_id", "retry_after"])
def test_read_only(attr: str) -> None:
    err = error_from_response(_response(401, "key_expired"))
    with pytest.raises(AttributeError):
        setattr(err, attr, 1)


def test_status_assignment_raises() -> None:
    err = APIStatusError("m", status=400)
    with pytest.raises(AttributeError):
        err.status = 1  # type: ignore[misc]


# --- Pickle ---------------------------------------------------------------


def _fields(err: APIError) -> tuple[object, ...]:
    return (err.status, err.code, err.message, err.request_id, err.retry_after)


def _pickle_cases() -> list[APIError]:
    cases: list[APIError] = [
        APIError("m"),
        APIStatusError("m", status=500, code="c", request_id="r", retry_after=7),
    ]
    seen: set[str] = set()
    for status, code, group_name, code_name in ERROR_ROWS:
        for name in (group_name, code_name):
            if name in seen:
                continue
            seen.add(name)
            cases.append(
                _cls(name)(f"m-{code}", status=status, code=code, request_id="r", retry_after=7)
            )
    return cases


PICKLE_CASES = _pickle_cases()


@pytest.mark.parametrize("protocol", [2, pickle.HIGHEST_PROTOCOL])
@pytest.mark.parametrize("err", PICKLE_CASES, ids=[type(e).__name__ for e in PICKLE_CASES])
def test_pickle_round_trip(err: APIError, protocol: int) -> None:
    copy = pickle.loads(pickle.dumps(err, protocol=protocol))
    assert type(copy) is type(err)
    assert _fields(copy) == _fields(err)
    assert str(copy) == str(err)
    assert copy.args == err.args


def test_pickle_cases_cover_every_class() -> None:
    names = {type(e).__name__ for e in PICKLE_CASES}
    assert names >= {name for row in ERROR_ROWS for name in row[2:]}
    assert {"APIError", "APIStatusError"} <= names


def test_no_setstate() -> None:
    assert "__setstate__" not in APIError.__dict__


# --- Exports and import ---------------------------------------------------


def test_exports() -> None:
    names = {name for row in ERROR_ROWS for name in row[2:]} | {
        "APIError",
        "APIStatusError",
    }
    assert len(names) == 37
    for name in names:
        assert hasattr(opami_protect, name)
        assert name in opami_protect.__all__
    assert "error_from_response" not in opami_protect.__all__
    assert "_STATUS_CLASSES" not in opami_protect.__all__
    assert "_CODE_CLASSES" not in opami_protect.__all__


def test_errors_module_does_not_load_httpx() -> None:
    # `import opami_protect._errors` runs the package __init__, which loads the
    # clients and so httpx. Load the module file on its own to check that
    # _errors.py itself imports httpx only for type checking.
    src = opami_protect._errors.__file__
    assert src is not None
    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('_errors_alone', {src!r})\n"
        "assert spec is not None and spec.loader is not None\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "assert 'httpx' not in sys.modules, 'httpx loaded'\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


# --- Typing (checked by mypy) ---------------------------------------------


def test_status_types() -> None:
    assert_type(APIStatusError("m", status=400).status, int)
    assert_type(APIError("m").status, int | None)
    assert_type(APIError("m").code, str | None)
    assert_type(APIError("m").request_id, str | None)
    assert_type(APIError("m").retry_after, int | None)
    assert_type(APIError("m").message, str)
