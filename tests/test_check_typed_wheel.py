"""The typed-wheel check: exact py.typed members, nothing else."""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_typed_wheel.py"
spec = importlib.util.spec_from_file_location("check_typed_wheel", SCRIPT)
assert spec is not None and spec.loader is not None
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def _wheel(tmp: Path, members: list[str]) -> Path:
    path = tmp / "opami_protect-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        for m in members:
            zf.writestr(m, "")
    return path


def _sdist(tmp: Path, members: list[str]) -> Path:
    path = tmp / "opami_protect-0.1.0.tar.gz"
    with tarfile.open(path, "w:gz") as tf:
        for m in members:
            tf.addfile(tarfile.TarInfo(m), io.BytesIO(b""))
    return path


def test_both_present_exit_0(tmp_path: Path) -> None:
    w = _wheel(tmp_path, ["opami_protect/py.typed"])
    s = _sdist(tmp_path, ["opami_protect-0.1.0/src/opami_protect/py.typed"])
    assert check.main([str(w), str(s)]) == 0


def test_missing_members_one_line_each(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = _wheel(tmp_path, ["opami_protect/__init__.py"])
    s = _sdist(tmp_path, ["opami_protect-0.1.0/src/opami_protect/__init__.py"])
    assert check.main([str(w), str(s)]) == 1
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert "missing opami_protect/py.typed" in lines[0]


def test_script_has_no_venv_or_mypy() -> None:
    text = SCRIPT.read_text("utf-8")
    for word in ("venv", "mypy", "subprocess", "quickstart"):
        assert word not in text
