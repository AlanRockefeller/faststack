"""The icon files, and the names the app and its installer have to agree on."""

import re
import tomllib
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from faststack import identity
from faststack.resources import faststack_package_dir

ROOT = Path(__file__).resolve().parents[2]
ICONS = faststack_package_dir() / "icons"
INSTALLER = (ROOT / "packaging" / "faststack.iss").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_installer_uses_the_names_the_app_uses():
    # Different IDs would give a pinned and a running FastStack two buttons.
    ids = re.findall(r'AppUserModelID: "([^"]+)"', INSTALLER)
    assert ids == [identity.WINDOWS_APP_ID] * 2
    assert f"AppMutex={identity.WINDOWS_RUNNING_MUTEX}\n" in INSTALLER


def test_installer_stays_per_user_and_leaves_settings_alone():
    assert "PrivilegesRequired=lowest\n" in INSTALLER
    assert "DefaultDirName={localappdata}\\Programs\\FastStack\n" in INSTALLER
    assert "[UninstallDelete]" not in INSTALLER


def test_windows_icon_has_a_frame_for_every_scaling():
    with Image.open(ICONS / "faststack.ico") as ico:
        sizes = {width for width, _height in ico.info["sizes"]}
    assert {16, 20, 24, 32, 40, 48, 64, 128, 256} <= sizes


def test_window_icon_files_are_there_and_packaged(qapp):
    sizes = {size.width() for size in identity.application_icon().availableSizes()}
    assert {16, 32, 48, 256, 512} <= sizes
    with (ROOT / "pyproject.toml").open("rb") as f:
        package_data = tomllib.load(f)["tool"]["setuptools"]["package-data"]
    assert "icons/*" in package_data["faststack"]
