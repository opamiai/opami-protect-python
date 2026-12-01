from __future__ import annotations

import copy
import importlib.metadata
import os
import sys
import warnings
from typing import Any

import pytest

from tests._pyproject import load_pyproject
from tests._python_support import (
    FILTERS,
    SUPPORTED,
    interpreter_problem,
    version_problems,
)

GOOD_CLASSIFIERS = [
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3 :: Only",
    "Programming Language :: Python :: 3.10",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
    "Programming Language :: Python :: 3.14",
]
GOOD_PYPROJECT: dict[str, Any] = {
    "project": {"requires-python": ">=3.10"},
    "tool": {
        "mypy": {"python_version": "3.10"},
        "ruff": {"target-version": "py310"},
        "pytest": {"ini_options": {"filterwarnings": list(FILTERS)}},
    },
}
GOOD: tuple[str | None, list[str], dict[str, Any]] = (
    ">=3.10",
    GOOD_CLASSIFIERS,
    GOOD_PYPROJECT,
)


def _with(
    requires: str | None = ">=3.10",
    classifiers: list[str] | None = None,
    edit: Any = None,
) -> tuple[str | None, list[str], dict[str, Any]]:
    pyproject = copy.deepcopy(GOOD_PYPROJECT)
    if edit is not None:
        edit(pyproject)
    return (
        requires,
        list(GOOD_CLASSIFIERS if classifiers is None else classifiers),
        pyproject,
    )


def _drop(items: list[str], value: str) -> list[str]:
    return [i for i in items if i != value]


MUTATIONS = [
    ("requires-python-39", _with(requires=">=3.9"), "requires-python:"),
    ("requires-python-none", _with(requires=None), "requires-python:"),
    (
        "pyproject-upper-bound",
        _with(edit=lambda p: p["project"].update({"requires-python": ">=3.10,<3.15"})),
        "requires-python:",
    ),
    (
        "no-312",
        _with(classifiers=_drop(GOOD_CLASSIFIERS, "Programming Language :: Python :: 3.12")),
        "classifiers:",
    ),
    (
        "extra-39",
        _with(classifiers=[*GOOD_CLASSIFIERS, "Programming Language :: Python :: 3.9"]),
        "classifiers:",
    ),
    (
        "no-only",
        _with(classifiers=_drop(GOOD_CLASSIFIERS, "Programming Language :: Python :: 3 :: Only")),
        "classifiers:",
    ),
    (
        "licence-classifier",
        _with(classifiers=[*GOOD_CLASSIFIERS, "License :: OSI Approved :: MIT License"]),
        "classifiers:",
    ),
    (
        "mypy-311",
        _with(edit=lambda p: p["tool"]["mypy"].update({"python_version": "3.11"})),
        "mypy:",
    ),
    ("mypy-missing", _with(edit=lambda p: p["tool"].pop("mypy")), "mypy:"),
    (
        "ruff-py311",
        _with(edit=lambda p: p["tool"]["ruff"].update({"target-version": "py311"})),
        "ruff:",
    ),
    (
        "filter-removed",
        _with(edit=lambda p: p["tool"]["pytest"]["ini_options"]["filterwarnings"].pop()),
        "filterwarnings:",
    ),
]


def test_supported_floor() -> None:
    assert SUPPORTED[0] == "3.10"


def test_real_files() -> None:
    meta = importlib.metadata.metadata("opami-protect")
    problems = version_problems(
        meta["Requires-Python"], meta.get_all("Classifier") or [], load_pyproject()
    )
    assert problems == []


def test_good_fixture() -> None:
    assert version_problems(*GOOD) == []


def test_empty_pyproject_reports_without_raising() -> None:
    problems = version_problems(None, [], {})
    for prefix in (
        "requires-python:",
        "classifiers:",
        "mypy:",
        "ruff:",
        "filterwarnings:",
    ):
        assert any(p.startswith(prefix) for p in problems)


@pytest.mark.parametrize(("case", "args", "prefix"), MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_mutation(case: str, args: tuple[Any, ...], prefix: str) -> None:
    problems = version_problems(*args)
    assert problems
    assert any(p.startswith(prefix) for p in problems)


def test_filters_error_for_own_package() -> None:
    with pytest.raises(DeprecationWarning):
        warnings.warn_explicit("x", DeprecationWarning, "f.py", 1, module="opami_protect._fake")
    with warnings.catch_warnings(record=True) as rec:
        warnings.warn_explicit("x", DeprecationWarning, "f.py", 1, module="httpx")
    assert len(rec) == 1
    assert rec[0].category is DeprecationWarning


def test_interpreter_matches() -> None:
    assert interpreter_problem("3.10", (3, 10)) is None


def test_interpreter_mismatch() -> None:
    message = interpreter_problem("3.11", (3, 10))
    assert message is not None
    assert "3.11" in message
    assert "3.10" in message


def test_interpreter_not_supported() -> None:
    message = interpreter_problem("3.9", (3, 9))
    assert message is not None
    assert "not in SUPPORTED" in message


@pytest.mark.skipif(
    "OPAMI_EXPECT_PYTHON" not in os.environ,
    reason="OPAMI_EXPECT_PYTHON is not set; the interpreter guard runs from scripts/test_all_pythons.sh and CI",
)
def test_running_expected_interpreter() -> None:
    expected = os.environ["OPAMI_EXPECT_PYTHON"]
    assert interpreter_problem(expected, sys.version_info[:2]) is None
