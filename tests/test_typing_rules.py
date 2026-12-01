"""Source rules from TS-2: py.typed, no type-ignore, __all__, guarded typing_extensions."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import opami_protect

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "opami_protect"
IGNORE_RE = re.compile(r"#\s*(type|pyright):\s*ignore")


def _py_files() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def test_py_typed_exists_and_empty() -> None:
    marker = PKG / "py.typed"
    assert marker.is_file()
    assert marker.read_bytes() == b""


def test_no_type_ignore_comments() -> None:
    files = _py_files()
    hits = [
        f"{f.relative_to(ROOT)}:{n}"
        for f in files
        for n, line in enumerate(f.read_text("utf-8").splitlines(), 1)
        if IGNORE_RE.search(line)
    ]
    assert not hits, "type/pyright ignore found: " + ", ".join(hits)


def test_all_names_resolve() -> None:
    assert "__version__" in opami_protect.__all__
    assert "restore" in opami_protect.__all__
    for name in opami_protect.__all__:
        getattr(opami_protect, name)


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def unguarded_typing_extensions(source: str) -> list[int]:
    """Line numbers of typing_extensions imports not inside an `if TYPE_CHECKING:` body."""
    lines: list[int] = []

    def visit(node: ast.AST, guarded: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                if (
                    any(a.name.split(".")[0] == "typing_extensions" for a in child.names)
                    and not guarded
                ):
                    lines.append(child.lineno)
            elif isinstance(child, ast.ImportFrom):
                if (
                    child.level == 0
                    and (child.module or "").split(".")[0] == "typing_extensions"
                    and not guarded
                ):
                    lines.append(child.lineno)
            elif isinstance(child, ast.If) and _is_type_checking(child.test):
                for stmt in child.body:
                    visit_stmt(stmt, True)
                for stmt in child.orelse:
                    visit_stmt(stmt, guarded)
            else:
                visit(child, guarded)

    def visit_stmt(stmt: ast.stmt, guarded: bool) -> None:
        wrapper = ast.Module(body=[stmt], type_ignores=[])
        visit(wrapper, guarded)

    visit(ast.parse(source), False)
    return lines


def test_typing_extensions_only_under_type_checking() -> None:
    hits = [
        f"{f.relative_to(ROOT)}:{n}"
        for f in _py_files()
        for n in unguarded_typing_extensions(f.read_text("utf-8"))
    ]
    assert not hits, "unguarded typing_extensions import: " + ", ".join(hits)


def test_typing_extensions_check_self_test() -> None:
    src = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from typing_extensions import Self\n"
        "import typing_extensions\n"
    )
    assert unguarded_typing_extensions(src) == [4]
    src2 = "import typing\nif typing.TYPE_CHECKING:\n    import typing_extensions\n"
    assert unguarded_typing_extensions(src2) == []
