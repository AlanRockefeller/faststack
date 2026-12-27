# -*- mode: python ; coding: utf-8 -*-

from __future__ import annotations

import importlib.metadata
import os
import re
import sys
import tomllib
from pathlib import Path

import certifi
from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from turbojpeg import TurboJPEG


ROOT = Path(SPECPATH).parent
APP_NAME = "FastStack"
BUNDLE_ID = "dev.faststack.FastStack"
PUBLISHER = "Alan Rockefeller"
ICONS = ROOT / "faststack" / "icons"  # made by packaging/make_icons.py


def project_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)["project"]["version"]


def windows_version_info():
    """What Windows shows in the properties of FastStack.exe and in Task Manager."""
    from PyInstaller.utils.win32 import versioninfo as vi

    version = project_version()
    numbers = [int(n) for n in re.match(r"\d+(?:\.\d+)*", version)[0].split(".")]
    numbers = tuple((numbers + [0, 0, 0, 0])[:4])
    strings = {
        "CompanyName": PUBLISHER,
        "FileDescription": APP_NAME,
        "FileVersion": version,
        "InternalName": APP_NAME,
        "OriginalFilename": f"{APP_NAME}.exe",
        "ProductName": APP_NAME,
        "ProductVersion": version,
    }
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            vi.StringFileInfo(
                [
                    vi.StringTable(
                        "040904B0", [vi.StringStruct(k, v) for k, v in strings.items()]
                    )
                ]
            ),
            vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])]),
        ],
    )


def existing_binary(
    path: str | os.PathLike[str],
    dest: str = ".",
) -> tuple[str, str] | None:
    candidate = Path(path)
    if candidate.is_file():
        return str(candidate), dest
    return None


def required_data_file(path: str | os.PathLike[str]) -> str:
    candidate = Path(path)
    if not candidate.is_file():
        raise FileNotFoundError(f"Required bundle resource not found: {candidate}")
    return str(candidate)


datas = [
    (str(ROOT / "faststack" / "qml"), "faststack/qml"),
    # The icon of the windows; the SVG is for the Linux menu entry.
    (str(ICONS / "*.png"), "faststack/icons"),
    (required_data_file(ICONS / "faststack.svg"), "faststack/icons"),
    # Bundle the README next to the package so Help > View Readme works in
    # the frozen macOS/Windows builds (see resources.faststack_readme_path).
    (required_data_file(ROOT / "README.md"), "faststack"),
    # Help > View Changelog uses the same local-first lookup and must keep
    # working in offline frozen builds.
    (required_data_file(ROOT / "ChangeLog.md"), "faststack"),
    # CA certificates for HTTPS; rthook_certificates.py points OpenSSL at them.
    (required_data_file(certifi.where()), "certifi"),
    # libjpeg-turbo's licence has to accompany the library bundled below.
    (
        required_data_file(ROOT / "packaging" / "licenses" / "libjpeg-turbo.txt"),
        "licenses",
    ),
]
# Ship faststack's own dist-info so importlib.metadata.version("faststack")
# resolves inside the frozen build. Without it the updater cannot tell which
# version is running and stops offering updates entirely (see
# faststack/updater.get_current_version).
try:
    datas += copy_metadata("faststack")
except Exception as exc:  # pragma: no cover - build-time diagnostics only
    raise RuntimeError("faststack distribution metadata is required") from exc

# keyring discovers its backends through entry points in its dist-info; without
# the metadata the frozen build sees no backend and the iNaturalist upload
# falls back to a plain file for its tokens.
try:
    datas += copy_metadata("keyring")
except Exception:  # pragma: no cover - keyring is optional at build time
    print("[faststack] keyring metadata not found; OS keyring will be unavailable")

# copy_metadata() copies whatever dist-info is *installed*, which can lag the
# checkout being frozen (a stale editable install, an old wheel in the build
# environment). Bundling that would make the frozen app report the wrong
# version and compare updates against it. Install the current checkout before
# running PyInstaller; refuse to build if the two disagree.
installed_version = importlib.metadata.version("faststack")
if installed_version != project_version():
    raise RuntimeError(
        f"Installed faststack metadata is {installed_version!r} but "
        f"pyproject.toml declares {project_version()!r}; reinstall the "
        'current checkout (pip install -e ".[bundle]") before building.'
    )

datas += collect_data_files(
    "PySide6",
    includes=[
        "Qt/qml/Qt/**",
        "Qt/qml/QtCore/**",
        "Qt/qml/QtQml/**",
        "Qt/qml/QtQuick/**",
        "Qt/qml/Qt5Compat/**",
    ],
)

# Without the native TurboJPEG library FastStack still runs, but decodes with
# Pillow, which is much slower in large folders. Users should not have to
# install it themselves, so a build without it is an error.
binaries = []
for candidate in (
    os.environ.get("FASTSTACK_TURBOJPEG_LIB"),
    os.environ.get("TURBOJPEG_LIB"),
    "C:/libjpeg-turbo64/bin/turbojpeg.dll",
    "C:/Program Files/libjpeg-turbo/bin/turbojpeg.dll",
    "/opt/homebrew/opt/jpeg-turbo/lib/libturbojpeg.dylib",
    "/usr/local/opt/jpeg-turbo/lib/libturbojpeg.dylib",
    "/usr/lib/x86_64-linux-gnu/libturbojpeg.so.0",
    "/usr/lib64/libturbojpeg.so.0",
    "/usr/lib/libturbojpeg.so.0",
):
    if candidate:
        binary = existing_binary(candidate)
        if binary is not None:
            # Raises if the library cannot be loaded (wrong architecture, ...).
            TurboJPEG(binary[0])
            print(f"[faststack] bundling TurboJPEG from {binary[0]}")
            binaries.append(binary)
            break
else:
    raise RuntimeError(
        "The TurboJPEG library was not found; install libjpeg-turbo or set "
        "FASTSTACK_TURBOJPEG_LIB to the full path of the library."
    )

# ---------------------------------------------------------------------------
# Bundle pruning
#
# FastStack's ENTIRE Qt surface is:
#   Python : QtCore, QtGui, QtWidgets, QtQml, QtQuick
#   QML    : QtQuick, QtQuick.Controls, QtQuick.Layouts,
#            QtQuick.Controls.Material, QtQuick.Window, QtCore,
#            QtQuick.Effects (MultiEffect, kept via qt6quickeffects below)
# Nothing below is reachable from that set, yet PyInstaller collects it all
# through PySide6's dependency graph. Measured on the shipped 1.6.8 Windows
# build: ~125 MB of a 240 MB download, of which QtWebEngine alone is 86.8 MB
# compressed (194 MB on disk) for a module the source never mentions.
#
# Re-check this list whenever a new `import` appears in faststack/qml/*.qml or
# a new `from PySide6.X` appears in the Python sources. The build prints what
# it dropped, and never drops a library whose stem is in KEEP_EXACT.
# ---------------------------------------------------------------------------
# Every pattern is fully qualified with its Qt prefix so it cannot match by
# accident ("location" alone would hit "relocation", "allocation", ...).
UNUSED_QT = [
    "qtwebengine", "qt6webengine",
    "qt3d", "qt63d",
    "qtquick3d", "qt6quick3d",
    "qtcharts", "qt6charts",
    "qtgraphs", "qt6graphs",
    "qtdatavisualization", "qt6datavisualization",
    "qtmultimedia", "qt6multimedia",
    "qtpdf", "qt6pdf",
    "qtlocation", "qt6location",
    "qtpositioning", "qt6positioning",
    "qtsensors", "qt6sensors",
    "qtbluetooth", "qt6bluetooth",
    "qtnfc", "qt6nfc",
    "qtserialport", "qt6serialport", "qtserialbus", "qt6serialbus",
    "qtremoteobjects", "qt6remoteobjects",
    "qtspatialaudio", "qt6spatialaudio",
    "qttexttospeech", "qt6texttospeech",
    "qtscxml", "qt6scxml",
    "qtstatemachine", "qt6statemachine",
    "qtsql", "qt6sql",
    "qttest", "qt6test",
    "qtdesigner", "qt6designer",
    "qthelp", "qt6help",
    "qtwebsockets", "qt6websockets",
    "qtwebchannel", "qt6webchannel",
]
# Non-Qt weight: OpenCV's video reader (FastStack opens no video), Pillow's
# AVIF codec (no AVIF support in the app), and Tcl/Tk (no tkinter anywhere).
UNUSED_OTHER = [
    "opencv_videoio_ffmpeg", "pil/_avif",
    "_tcl_data", "_tk_data", "tcl8", "tk8.", "_tkinter", "libtcl", "libtk",
]
# Exact library stems that must survive whatever the patterns above say.
# Substring matching would be wrong here: "qt6quick" is a substring of
# "qt6quick3d", so a substring keep-guard would protect the very module the
# pattern list is trying to drop. opengl32sw is the software OpenGL fallback
# that keeps FastStack running on a machine with no usable GPU driver -- 20 MB,
# and it stays.
KEEP_EXACT = {
    "qt6core", "qt6gui", "qt6widgets", "qt6qml", "qt6quick", "qt6network",
    "qt6opengl", "qt6openglwidgets", "qt6svg", "qt6svgwidgets", "qt6dbus",
    "qt6qmlmodels", "qt6qmlworkerscript", "qt6qmlmeta", "qt6quickcontrols2",
    "qt6quicktemplates2", "qt6quicklayouts", "qt6quickcontrols2impl",
    "qt6quickdialogs2", "qt6quickdialogs2quickimpl", "qt6quickdialogs2utils",
    "qt6quickeffects", "qt6quickshapes", "qt6quickparticles",
    "qtcore", "qtgui", "qtwidgets", "qtqml", "qtquick", "qtnetwork",
    "qtopengl", "qtsvg", "qtquickcontrols2", "qtquickwidgets",
    "opengl32sw", "libopengl32sw",
}


def _stem(path):
    """Library stem: basename, lowercased, with every extension removed
    (handles libfoo.so.6.5.0 as well as Foo.dll and Foo.cp313-win_amd64.pyd)."""
    base = str(path).replace("\\", "/").rsplit("/", 1)[-1].lower()
    # strip the macOS/Linux "lib" prefix so one keep-list covers all platforms
    if base.startswith("lib") and not base.startswith("libjpeg"):
        base = base[3:]
    return re.split(r"\.(?:so|dll|dylib|cp\d+|pyd|abi\d+|\d+)\b", base)[0]


def prune_bundle(entries, label):
    """Drop unreachable Qt modules and dead codecs from a TOC."""
    patterns = UNUSED_QT + UNUSED_OTHER
    kept, dropped = [], []
    for entry in entries:
        name = str(entry[0]).replace("\\", "/").lower()
        if _stem(name) in KEEP_EXACT:
            kept.append(entry)
            continue
        hit = next((p for p in patterns if p in name), None)
        if hit:
            dropped.append((entry, name, hit))
        else:
            kept.append(entry)
    if dropped:
        by_pattern = {}
        for entry, name, hit in dropped:
            try:
                size = os.path.getsize(entry[1])
            except (OSError, TypeError, IndexError):
                size = 0
            slot = by_pattern.setdefault(hit, [0, 0])
            slot[0] += 1
            slot[1] += size
        total = sum(v[1] for v in by_pattern.values())
        print(
            f"[faststack] pruned {len(dropped)} unreachable {label} entries, "
            f"{total / 1e6:.1f} MB uncompressed"
        )
        for hit in sorted(by_pattern, key=lambda h: -by_pattern[h][1]):
            count, size = by_pattern[hit]
            if size > 200_000:
                print(f"[faststack]     {hit:24s} {count:>4d} files {size / 1e6:7.1f} MB")
    return kept


hiddenimports = [
    "PIL.ImageCms",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickControls2",
    "PySide6.QtWidgets",
    "cv2",
    "turbojpeg",
    # iNaturalist upload keeps its tokens in the OS keyring; the backends are
    # found through entry points, which PyInstaller cannot see.
    "keyring",
    "keyring.backends.Windows",
    "keyring.backends.macOS",
    "keyring.backends.SecretService",
    "keyring.backends.kwallet",
    "keyring.backends.chainer",
    "keyring.backends.fail",
    "keyring.backends.null",
]

EXCLUDED_MODULES = [
    "tkinter",
    "_tkinter",
    "Tkinter",
    "pydoc_data",
] + [
    f"PySide6.Qt{name}"
    for name in (
        "WebEngineCore", "WebEngineWidgets", "WebEngineQuick", "WebChannel",
        "WebSockets", "Multimedia", "MultimediaWidgets", "Charts", "Graphs",
        "DataVisualization", "Pdf", "PdfWidgets", "Location", "Positioning",
        "Sensors", "Bluetooth", "Nfc", "SerialPort", "SerialBus",
        "RemoteObjects", "SpatialAudio", "TextToSpeech", "Scxml",
        "StateMachine", "Sql", "Test", "Designer", "Help", "Quick3D",
        "3DCore", "3DRender", "3DInput", "3DLogic", "3DAnimation",
        "3DExtras",
    )
]

a = Analysis(
    [str(ROOT / "faststack" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(ROOT / "packaging" / "rthook_certificates.py")],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=0,
)
a.binaries = prune_bundle(a.binaries, "binary")
a.datas = prune_bundle(a.datas, "data")

if sys.platform.startswith("linux"):
    # Fonts belong to the system: a bundled fontconfig reads the system's font
    # configuration, prints a warning for everything in it that is newer than
    # itself, and cannot use the system's font cache. Every desktop has both
    # libraries. They go together because fontconfig is built against freetype.
    # (Pillow's own copy, libfreetype-<hash>.so, is another file and stays.)
    system_font_libs = {"libfontconfig.so.1", "libfreetype.so.6"}
    a.binaries = [
        entry for entry in a.binaries if Path(entry[0]).name not in system_font_libs
    ]

pyz = PYZ(a.pure)

# The icon and version of the .exe file itself; other platforms have neither.
windows_options = (
    {
        "icon": required_data_file(ICONS / "faststack.ico"),
        "version": windows_version_info(),
    }
    if sys.platform == "win32"
    else {}
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    **windows_options,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=APP_NAME,
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=required_data_file(ICONS / "faststack.icns"),
        bundle_identifier=BUNDLE_ID,
        info_plist={
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": project_version(),
            "CFBundleVersion": project_version(),
            "NSHighResolutionCapable": True,
        },
    )
