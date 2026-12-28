"""Tell which drive a path is on, without asking that drive."""

import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple, Union

log = logging.getLogger(__name__)

_NETWORK_TYPES = frozenset(
    {
        "afs",
        "ceph",
        "cifs",
        "davfs",
        "fuse.cephfs",
        "fuse.davfs",
        "fuse.davfs2",
        "fuse.glusterfs",
        "fuse.gvfsd-fuse",
        "fuse.rclone",
        "fuse.s3fs",
        "fuse.smbnetfs",
        "fuse.sshfs",
        "glusterfs",
        "ncpfs",
        "nfs",
        "nfs4",
        "smb3",
        "smbfs",
    }
)
# Mounts change rarely; the grid asks once per thumbnail.
_MOUNTS_MAX_AGE_SECONDS = 5.0

_lock = threading.Lock()
_mounts: List[Tuple[str, bool]] = []  # (mount point, is network), longest first
_mounts_read_at = float("-inf")


def _parse_mountinfo(text: str) -> List[Tuple[str, bool]]:
    """Mount points from /proc/self/mountinfo, longest first.

    Of several mounts on one point the last one listed is on top.
    """
    mounts = {}
    for line in text.splitlines():
        left, separator, right = line.partition(" - ")
        fields = left.split(" ")
        if not separator or len(fields) < 5:
            continue
        # Spaces and the like are written as octal: "\040".
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        mounts[point] = right.split(" ", 1)[0] in _NETWORK_TYPES
    return sorted(mounts.items(), key=lambda item: len(item[0]), reverse=True)


def _current_mounts() -> List[Tuple[str, bool]]:
    global _mounts, _mounts_read_at
    with _lock:
        now = time.monotonic()
        if now - _mounts_read_at > _MOUNTS_MAX_AGE_SECONDS:
            _mounts_read_at = now
            try:
                with open("/proc/self/mountinfo", encoding="utf-8") as f:
                    _mounts = _parse_mountinfo(f.read())
            except (OSError, ValueError) as e:
                log.debug("Could not read the mount list: %s", e)
                _mounts = []
        return _mounts


def drive_of(path: Union[str, Path]) -> Tuple[str, bool]:
    """(mount point, share or drive letter, whether it is a network drive).

    Network drives are recognised on Linux and Windows. Symbolic links are not
    followed, because that would ask the drive.
    """
    text = os.path.abspath(str(path))
    if sys.platform == "win32":
        root = os.path.splitdrive(text)[0].casefold() + "\\"
        if root.startswith("\\\\?\\unc\\"):
            root = "\\\\" + root[8:]  # the long spelling of \\server\share
        if root.startswith("\\\\"):
            return root, not root.startswith(("\\\\?\\", "\\\\.\\"))
        try:
            import ctypes

            drive_remote = 4
            return root, ctypes.windll.kernel32.GetDriveTypeW(root) == drive_remote
        except (AttributeError, OSError):
            return root, False
    if sys.platform == "darwin":
        parts = text.split("/")
        if len(parts) > 2 and parts[1] == "Volumes":
            return "/".join(parts[:3]), False
    if sys.platform.startswith("linux"):
        for point, is_network in _current_mounts():
            if text == point or text.startswith(point.rstrip("/") + "/"):
                return point, is_network
    return "/", False


def network_drive(path: Union[str, Path]) -> Optional[str]:
    """The network drive *path* is on, or None."""
    drive, is_network = drive_of(path)
    return drive if is_network else None
