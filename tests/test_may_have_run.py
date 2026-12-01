"""Unit tests for may_have_run, MAY_HAVE_RUN_NOTE and with_may_have_run (TS-21 §1)."""

from __future__ import annotations

import copy
import pickle

import pytest

import opami_protect
from opami_protect import APIError, APIStatusError, KeyExpiredError
from opami_protect._errors import MAY_HAVE_RUN_NOTE, _rebuild_error, with_may_have_run
from tests._error_table import ERROR_ROWS


def _make_all(**extra: bool) -> list[APIError]:
    errors: list[APIError] = [
        APIError("m", code="c", request_id="r", retry_after=4, **extra),
        APIStatusError("m", status=500, code="c", request_id="r", retry_after=4, **extra),
    ]
    for status, code, _, name in ERROR_ROWS:
        cls = getattr(opami_protect, name)
        errors.append(
            cls(f"m-{code}", status=status, code=code, request_id="r", retry_after=4, **extra)
        )
    return errors


def _fields(err: APIError) -> tuple[object, ...]:
    return (type(err), err.status, err.code, err.message, err.request_id, err.retry_after)


def test_defaults_and_read_only() -> None:
    assert APIError("m").may_have_run is False
    assert APIStatusError("m", status=400).may_have_run is False
    assert KeyExpiredError("m", status=401, code="key_expired").may_have_run is False
    assert APIError("m", may_have_run=True).may_have_run is True
    err = APIError("m")
    with pytest.raises(AttributeError):
        err.may_have_run = True  # type: ignore[misc]


def test_str_repr_args() -> None:
    err = APIStatusError("m", status=408, code="request_timeout", request_id="r", may_have_run=True)
    assert str(err) == "408 request_timeout: m (request_id r) The call may have run."
    assert err.message == "m"
    assert err.args == (str(err),)
    assert "may_have_run=True" in repr(err)
    plain = APIStatusError("m", status=408, code="request_timeout", request_id="r")
    assert MAY_HAVE_RUN_NOTE not in str(plain)


def test_with_may_have_run() -> None:
    for err in _make_all():
        new = with_may_have_run(err)
        assert new is not err
        assert _fields(new) == _fields(err)
        assert new.may_have_run is True
        assert err.may_have_run is False
        assert str(with_may_have_run(new)).count(MAY_HAVE_RUN_NOTE) == 1
        assert new.args == (str(new),)
        assert new.__cause__ is None
        assert new.__context__ is None
        assert new.__traceback__ is None


def test_with_may_have_run_drops_cause() -> None:
    try:
        try:
            raise ValueError("x")
        except ValueError as exc:
            raise APIError("m") from exc
    except APIError as err:
        assert err.__cause__ is not None
        new = with_may_have_run(err)
    assert new.__cause__ is None
    assert new.__context__ is None
    assert new.__traceback__ is None


@pytest.mark.parametrize("protocol", [2, pickle.HIGHEST_PROTOCOL])
def test_pickle_roundtrip(protocol: int) -> None:
    for err in _make_all(may_have_run=True):
        back = pickle.loads(pickle.dumps(err, protocol))
        assert _fields(back) == _fields(err)
        assert back.may_have_run is True
        assert str(back) == str(err)


def test_copy_and_reduce() -> None:
    for err in _make_all(may_have_run=True):
        clone = copy.copy(err)
        assert _fields(clone) == _fields(err)
        assert clone.may_have_run is True
        args = err.__reduce__()[1]
        assert len(args) == 7
        assert args[-1] is True


def test_rebuild_six_arguments() -> None:
    assert _rebuild_error(APIError, "m", None, None, None, None).may_have_run is False


def test_no_setstate_and_not_exported() -> None:
    assert "__setstate__" not in APIError.__dict__
    assert "MAY_HAVE_RUN_NOTE" not in opami_protect.__all__
    assert "with_may_have_run" not in opami_protect.__all__
