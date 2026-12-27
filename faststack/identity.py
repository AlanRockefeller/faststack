"""How the desktop recognises FastStack: its icon and its application identity."""

from __future__ import annotations

import logging
import sys

from PySide6.QtGui import QIcon

from faststack.resources import faststack_package_dir

log = logging.getLogger(__name__)

# Windows groups taskbar buttons, and picks their icon, by this ID. The
# installer writes the same one into its shortcuts (packaging/faststack.iss):
# if they differ, a pinned FastStack and the running one are two buttons.
WINDOWS_APP_ID = "FastStack.FastStack"

# The installer and uninstaller ask to close FastStack while this mutex exists
# (AppMutex in packaging/faststack.iss).
WINDOWS_RUNNING_MUTEX = "FastStackIsRunning"

# Name of the Linux menu entry (faststack.desktop), which is where a Wayland
# desktop looks up a window's icon.
DESKTOP_FILE_NAME = "faststack"

_running_mutex = None


def claim_windows_identity() -> None:
    """Give this process FastStack's taskbar identity; call before any window."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(WINDOWS_APP_ID)
        )
    except (AttributeError, OSError) as e:
        log.warning("Could not set the taskbar identity: %s", e)

    # Only a packaged build has files an installer could want to replace.
    global _running_mutex
    if getattr(sys, "frozen", False) and _running_mutex is None:
        try:
            create_mutex = ctypes.windll.kernel32.CreateMutexW
            create_mutex.argtypes = (
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_wchar_p,
            )
            create_mutex.restype = ctypes.c_void_p
            # Never closed: Windows releases it when the process ends.
            _running_mutex = create_mutex(None, False, WINDOWS_RUNNING_MUTEX)
        except (AttributeError, OSError) as e:
            log.warning("Could not create the running-instance mutex: %s", e)


def application_icon() -> QIcon:
    """The icon in every size there is, so that no desktop has to scale it far."""
    icon = QIcon()
    files = sorted((faststack_package_dir() / "icons").glob("faststack-*.png"))
    for path in files:
        icon.addFile(str(path))
    if not files:
        log.warning("FastStack's icon files were not found")
    return icon
