"""Check that built dist files ship the PEP 561 py.typed marker."""

from __future__ import annotations

import re
import sys
import tarfile
import zipfile
from pathlib import Path


def check_markers(dists: list[Path]) -> list[str]:
    missing: list[str] = []
    for dist in dists:
        name = dist.name
        if name.endswith(".whl"):
            with zipfile.ZipFile(dist) as zf:
                members = set(zf.namelist())
            want = "opami_protect/py.typed"
        else:
            m = re.fullmatch(r"opami_protect-(.+)\.tar\.gz", name)
            if m is None:
                missing.append(f"{name}: not a wheel or opami_protect sdist")
                continue
            with tarfile.open(dist, "r:gz") as tf:
                members = set(tf.getnames())
            want = f"opami_protect-{m.group(1)}/src/opami_protect/py.typed"
        if want not in members:
            missing.append(f"{name}: missing {want}")
    return missing


def main(argv: list[str]) -> int:
    dists = [Path(a).resolve() for a in argv]
    if not dists:
        print("usage: check_typed_wheel.py DIST_FILE...")
        return 1
    missing = check_markers(dists)
    if missing:
        for line in missing:
            print(line)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
