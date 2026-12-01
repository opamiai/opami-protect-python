from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

SUPPORTED: tuple[str, ...] = ("3.10", "3.11", "3.12", "3.13", "3.14")
FILTERS = (
    "error::DeprecationWarning:opami_protect",
    "error::PendingDeprecationWarning:opami_protect",
)

_PREFIX = "Programming Language :: Python :: "
_VERSION_CLASSIFIER = re.compile(r"^Programming Language :: Python :: (3\.\d+)$")


def _table(root: Any, *path: str) -> Any:
    node = root
    for key in path:
        if not isinstance(node, Mapping) or key not in node:
            return None
        node = node[key]
    return node


def version_problems(
    requires_python: str | None,
    classifiers: Sequence[str],
    pyproject: Mapping[str, Any],
) -> list[str]:
    problems: list[str] = []
    minimum = SUPPORTED[0]

    expected = ">=" + minimum
    if requires_python is None:
        problems.append("requires-python: metadata value is missing")
    elif requires_python != expected:
        problems.append(f"requires-python: metadata is {requires_python!r}, expected {expected!r}")
    source = _table(pyproject, "project", "requires-python")
    if source is None:
        problems.append("requires-python: missing from pyproject [project]")
    elif not isinstance(source, str):
        problems.append("requires-python: pyproject value is not a string")
    elif "<" in source:
        problems.append(f"requires-python: pyproject value {source!r} has an upper bound")

    listed = {m.group(1) for c in classifiers if (m := _VERSION_CLASSIFIER.match(c))}
    for version in SUPPORTED:
        if version not in listed:
            problems.append(f"classifiers: missing {_PREFIX}{version}")
    for version in sorted(listed - set(SUPPORTED)):
        problems.append(f"classifiers: unexpected {_PREFIX}{version}")
    if _PREFIX + "3 :: Only" not in classifiers:
        problems.append(f"classifiers: missing {_PREFIX}3 :: Only")
    for c in classifiers:
        if c.startswith("License ::"):
            problems.append(f"classifiers: {c!r} must not be present (PEP 639 licence expression)")

    mypy_version = _table(pyproject, "tool", "mypy", "python_version")
    if mypy_version != minimum:
        problems.append(f"mypy: python_version is {mypy_version!r}, expected {minimum!r}")

    ruff_target = _table(pyproject, "tool", "ruff", "target-version")
    ruff_expected = "py" + minimum.replace(".", "")
    if ruff_target != ruff_expected:
        problems.append(f"ruff: target-version is {ruff_target!r}, expected {ruff_expected!r}")

    filters = _table(pyproject, "tool", "pytest", "ini_options", "filterwarnings")
    present = list(filters) if isinstance(filters, list) else []
    for entry in FILTERS:
        if entry not in present:
            problems.append(f"filterwarnings: missing {entry!r}")

    return problems


def interpreter_problem(expected: str, actual: tuple[int, int]) -> str | None:
    if expected not in SUPPORTED:
        return f"interpreter: {expected} is not in SUPPORTED"
    if f"{actual[0]}.{actual[1]}" != expected:
        return f"interpreter: expected {expected}, running {actual[0]}.{actual[1]}"
    return None
