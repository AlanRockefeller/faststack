#!/usr/bin/env python3
"""Install, upgrade and uninstall FastStack silently, and check each result.

    python packaging/check_installer.py artifacts/FastStack-windows-x64-setup.exe

For the build machine. It works on the real per-user install location, so it
refuses to run where FastStack is already installed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import winreg
from pathlib import Path

LOCAL = Path(os.environ["LOCALAPPDATA"])
ROAMING = Path(os.environ["APPDATA"])
APP = LOCAL / "Programs" / "FastStack"
SHORTCUT = ROAMING / "Microsoft/Windows/Start Menu/Programs/FastStack.lnk"
# The Desktop can be elsewhere than in the profile, for example in OneDrive.
with winreg.OpenKey(
    winreg.HKEY_CURRENT_USER,
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
) as _folders:
    _desktop = winreg.QueryValueEx(_folders, "Desktop")[0]
DESKTOP_SHORTCUT = Path(os.path.expandvars(_desktop)) / "FastStack.lnk"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def installed_entries() -> list[dict[str, str]]:
    """FastStack's entries in Settings > Installed apps."""
    found = []
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                values = {}
                for j in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _type = winreg.EnumValue(key, j)
                    values[name] = value
                if values.get("DisplayName") == "FastStack":
                    found.append(values)
    return found


def check(condition: object, what: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {what}")
    print(f"ok: {what}")


def run(program: Path | str, *arguments: str) -> int:
    return subprocess.run([str(program), *SILENT, *arguments], timeout=600).returncode


def main() -> None:
    setup = Path(sys.argv[1]).resolve()
    if installed_entries() or APP.exists():
        raise SystemExit("FastStack is already installed here; not touching it")

    check(run(setup) == 0, "installs without administrator rights")
    check((APP / "FastStack.exe").is_file(), f"is in {APP}")
    entries = installed_entries()
    check(len(entries) == 1, "has one entry in Installed apps")
    entry = entries[0]
    print(entry)
    check(entry["Publisher"] == "Alan Rockefeller", "publisher")
    check(entry["DisplayVersion"], "version")
    check(entry["DisplayIcon"].endswith("FastStack.exe"), "icon")
    link = SHORTCUT.read_bytes()
    check(b"FastStack.exe" in link, "Start menu shortcut")
    check("FastStack.FastStack".encode("utf-16-le") in link, "its taskbar identity")
    check(not DESKTOP_SHORTCUT.exists(), "no desktop shortcut unless asked for")

    # What a user could have, and what an older version could have left.
    settings = ROAMING / "faststack" / "installer-check.ini"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("kept")
    photos = [APP / "My photos" / "photo.jpg", APP / "_internal" / "photo.jpg"]
    photos[0].parent.mkdir()
    for photo in photos:
        photo.write_text("kept")
    stale = [
        APP / "_internal" / "faststack-0.0.1.dist-info" / "METADATA",
        APP / "_internal" / "faststack.egg-info" / "left-over.txt",
    ]
    for path in stale:
        path.parent.mkdir(exist_ok=True)
        path.write_text("Version: 0.0.1")

    check(run(setup, "/TASKS=desktopicon") == 0, "installs over itself")
    check(len(installed_entries()) == 1, "still one entry in Installed apps")
    check(DESKTOP_SHORTCUT.is_file(), "desktop shortcut when asked for")
    links = [p.name for p in SHORTCUT.parent.rglob("*.lnk") if "FastStack" in p.name]
    check(links == ["FastStack.lnk"], "still one Start menu shortcut")
    check(not any(p.exists() for p in stale), "an older version's metadata is gone")
    # faststack-<version>.dist-info, or faststack.egg-info for an editable install.
    metadata = [p.name for p in (APP / "_internal").glob("faststack*-info")]
    check(len(metadata) == 1, f"the new version's metadata is there: {metadata}")
    check(all(p.is_file() for p in photos), "photos are kept")
    check(settings.is_file(), "settings are kept")

    uninstaller = entry["UninstallString"].strip('"')
    check(run(uninstaller) == 0, "uninstalls")
    # The uninstaller hands over to a copy of itself and may return early.
    deadline = time.monotonic() + 60
    while (APP / "unins000.exe").exists() and time.monotonic() < deadline:
        time.sleep(0.5)
    check(not installed_entries(), "is gone from Installed apps")
    check(not SHORTCUT.exists() and not DESKTOP_SHORTCUT.exists(), "shortcuts are gone")
    left = {p for p in APP.rglob("*") if p.is_file()}
    check(left == set(photos), "only the user's photos are left")
    check(settings.is_file(), "settings are still kept")

    for photo in photos:
        photo.unlink()
        photo.parent.rmdir()
    APP.rmdir()
    settings.unlink()


if __name__ == "__main__":
    main()
