"""Copies of JPGs handed to the image editor (P), until it saves over them.

The editor saves over the JPG whenever it likes, or never. So the JPG is copied
to FastStack's own data folder first, and only becomes a ``-backup`` beside the
photo once the editor has replaced it: opening a photo to look at it leaves
nothing in the photo's folder.

Every copy has a small record on disk. An editor may save after FastStack has
quit or gone to another folder; the original is then put beside the photo the
next time its folder is opened (see settle).
"""

from __future__ import annotations

import filecmp
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection, Optional

from faststack.io.utils import atomic_write_text, fsync_directory, make_private_dir

log = logging.getLogger(__name__)

FOLDER_NAME = "editor_originals"
# A copy whose JPG the editor has not touched by then is dropped.
MAX_AGE_SECONDS = 30 * 24 * 60 * 60

# Folders are settled on workers, everything else runs on the GUI thread. One
# lock per photo folder, held while its files are looked at: a drive that stopped
# answering must not hold up photos elsewhere. Never take a second one.
_folder_locks: dict[str, threading.RLock] = {}
_folder_locks_guard = threading.Lock()


@dataclass(frozen=True)
class HeldOriginal:
    """A copy of a JPG as it was when it was handed to the image editor."""

    copy: Path
    record: Path
    jpg: Path
    size: int
    mtime_ns: int
    held_at: float
    device: Optional[int]  # st_dev of the drive the JPG was on


def _root() -> Path:
    from faststack.logging_setup import get_app_data_dir

    return get_app_data_dir() / FOLDER_NAME


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _lock_for(jpg: Path) -> threading.RLock:
    with _folder_locks_guard:
        return _folder_locks.setdefault(_path_key(jpg.parent), threading.RLock())


def hold(jpg: Path) -> Optional[HeldOriginal]:
    """Copy *jpg* to the data folder. None (logged) when that fails."""
    root = _root()
    name = uuid.uuid4().hex
    copy = root / f"{name}{jpg.suffix}"
    record = root / f"{name}.json"
    with _lock_for(jpg):
        try:
            make_private_dir(root)
            stat = jpg.stat()
            with open(jpg, "rb") as src, open(copy, "xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            shutil.copystat(jpg, copy)
            held = HeldOriginal(
                copy,
                record,
                jpg,
                stat.st_size,
                stat.st_mtime_ns,
                time.time(),
                stat.st_dev,
            )
            atomic_write_text(
                record,
                json.dumps(
                    {
                        "jpg": os.path.abspath(jpg),
                        "copy": copy.name,
                        "size": held.size,
                        "mtime_ns": held.mtime_ns,
                        "held_at": held.held_at,
                        "device": held.device,
                    }
                ),
            )
            fsync_directory(root)
            return held
        except OSError:
            log.exception("Could not copy %s before the image editor", jpg)
            for path in (copy, record):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            return None


def drop(held: HeldOriginal) -> None:
    """Delete a copy that is not needed."""
    with _lock_for(held.jpg):
        _remove(held)


def _remove(held: HeldOriginal) -> None:
    # The copy first: a record without a copy is tidied up by _load_all.
    for path in (held.copy, held.record):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not remove %s", path)


def _load_all() -> list[HeldOriginal]:
    """Every held copy. Needs no lock: it reads only the data folder, where a
    copy is there before its record and gone before it."""
    found: list[HeldOriginal] = []
    try:
        records = sorted(_root().glob("*.json"))
    except OSError:
        return found
    for record in records:
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            held = HeldOriginal(
                record.with_name(Path(data["copy"]).name),
                record,
                Path(data["jpg"]),
                int(data["size"]),
                int(data["mtime_ns"]),
                float(data["held_at"]),
                data.get("device"),
            )
        except FileNotFoundError:
            continue  # dropped meanwhile
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("Unreadable record of an editor original: %s", record)
            continue
        if held.copy.is_file():
            found.append(held)
        else:
            _remove(held)
    return found


def _is_unchanged(held: HeldOriginal) -> bool:
    """Whether the JPG is still what was copied. Raises OSError if it is gone."""
    stat = held.jpg.stat()
    if stat.st_size != held.size:
        return False
    if stat.st_mtime_ns == held.mtime_ns:
        return True
    return filecmp.cmp(held.copy, held.jpg, shallow=False)


def _has_same_content(held: HeldOriginal) -> bool:
    """Compare every byte. filecmp remembers results by size and time, which is
    what an editor may have left the same."""
    filecmp.clear_cache()
    return filecmp.cmp(held.copy, held.jpg, shallow=False)


def _drive_is_connected(held: HeldOriginal) -> bool:
    """Whether the JPG's folder is there, on the drive the JPG was on: the
    mount point of a drive that is not connected can be a folder too."""
    try:
        return held.jpg.parent.stat().st_dev == held.device
    except OSError:
        return False


def find(jpg: Path) -> Optional[HeldOriginal]:
    """The copy of *jpg* as it is now, if one is held: pressing P again uses it."""
    key = _path_key(jpg)
    with _lock_for(jpg):
        for held in _load_all():
            try:
                if _path_key(held.jpg) == key and _has_same_content(held):
                    return held
            except OSError:
                continue
    return None


def _identical_backup(
    held: HeldOriginal, in_use: Collection[Path]
) -> Optional[Path]:
    """A backup beside the photo with the same content (a FastStack save after
    P makes its own). Never the photo itself, whose name can end in -backup
    too, nor a file in in_use: undo moves a backup away when it restores it."""
    taken = {_path_key(path) for path in in_use}
    stem = re.sub(r"-backup(-?\d+)?$", "", held.jpg.stem, flags=re.IGNORECASE)
    pattern = re.compile(
        re.escape(stem) + r"-backup(-?\d+)?" + re.escape(held.jpg.suffix),
        re.IGNORECASE,
    )
    with os.scandir(held.jpg.parent) as entries:
        for entry in entries:
            if (
                pattern.fullmatch(entry.name)
                and _path_key(entry.path) not in taken
                and entry.stat().st_size == held.size
                and not (
                    held.jpg.exists() and os.path.samefile(entry.path, held.jpg)
                )
                and filecmp.cmp(entry.path, held.copy, shallow=False)
            ):
                return Path(entry.path)
    return None


def put_beside(
    held: HeldOriginal, *, in_use: Collection[Path] = ()
) -> Optional[Path]:
    """The editor replaced the JPG: make the copy its ``-backup``. None (and
    the copy is kept) when the photo's folder cannot be written.

    in_use: backups that Ctrl+Z will need, each for its own step."""
    from faststack.imaging.editor import create_backup_file

    with _lock_for(held.jpg):
        try:
            backup = _identical_backup(held, in_use)
        except OSError:
            backup = None
        if backup is None:
            backup = create_backup_file(held.jpg, source=held.copy)
        if backup is None:
            return None
        drop(held)
        log.info("The original of %s is now %s", held.jpg, backup)
        return backup


def settle(
    folder: Optional[Path] = None,
    *,
    skip: Collection[Path] = (),
    wanted: Callable[[], bool] = lambda: True,
) -> int:
    """Finish the copies nothing is waiting for any more.

    A JPG that was replaced gets its original back as a backup; a copy that was
    not needed for MAX_AGE_SECONDS is dropped. With *folder*, only that
    folder's photos (*skip*: copies and backups still in use). Without, every
    old copy. Stops once it is no longer *wanted*: by then an editor may have
    been given one of the copies listed here.
    Returns how many backups were made.
    """
    folder_key = _path_key(folder) if folder is not None else None
    made = 0
    for held in _load_all():
        old = time.time() - held.held_at > MAX_AGE_SECONDS
        if held.copy in skip:
            continue
        if folder_key is None:
            if not old:
                continue
        elif _path_key(held.jpg.parent) != folder_key:
            continue
        with _lock_for(held.jpg):
            if not wanted():
                break
            if not held.copy.is_file():
                continue  # finished by another thread since it was listed
            try:
                if not held.jpg.exists():
                    # Deleted or renamed, or on a drive that is not connected.
                    if old and _drive_is_connected(held):
                        drop(held)
                elif _is_unchanged(held) and (
                    # Before the copy goes for good, look at the content: an
                    # editor could keep both the size and the time.
                    not old
                    or _has_same_content(held)
                ):
                    if old:
                        drop(held)
                elif put_beside(held, in_use=skip) is not None:
                    made += 1
            except OSError as exc:
                log.warning("Could not check %s: %s", held.jpg, exc)
    return made
