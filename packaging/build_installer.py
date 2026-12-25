#!/usr/bin/env python3
"""Build the Windows installer from a finished PyInstaller build.

    python -m PyInstaller packaging/faststack.spec --noconfirm --clean
    python packaging/build_installer.py

Writes artifacts/FastStack-windows-x64-setup.exe. Needs Inno Setup 6.6 or newer
(winget install JRSoftware.InnoSetup); set ISCC to the full path of ISCC.exe if
it is not in the usual place.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "FastStack"
OUTPUT = ROOT / "artifacts"


def find_iscc() -> str:
    candidates = [os.environ.get("ISCC"), shutil.which("iscc")]
    for variable, folder in (
        ("ProgramFiles(x86)", ""),
        ("ProgramFiles", ""),
        ("LOCALAPPDATA", "Programs"),
    ):
        if base := os.environ.get(variable):
            candidates.append(str(Path(base, folder, "Inno Setup 6", "ISCC.exe")))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit("ISCC.exe was not found; install Inno Setup 6.6 or set ISCC")


def compiler_arguments() -> list[str]:
    with (ROOT / "pyproject.toml").open("rb") as f:
        version = tomllib.load(f)["project"]["version"]
    # Windows wants plain numbers in the file version: 1.8.0rc1 becomes 1.8.0.
    numeric = re.match(r"\d+(?:\.\d+){0,3}", version)[0]
    return [
        f"/DAppVersion={version}",
        f"/DNumericVersion={numeric}",
        f"/DSourceDir={DIST}",
        f"/DOutputDir={OUTPUT}",
        str(ROOT / "packaging" / "faststack.iss"),
    ]


def main() -> int:
    if not (DIST / "FastStack.exe").is_file():
        raise SystemExit(f"{DIST / 'FastStack.exe'} is missing; run PyInstaller first")
    return subprocess.run([find_iscc(), *compiler_arguments()]).returncode


if __name__ == "__main__":
    sys.exit(main())
