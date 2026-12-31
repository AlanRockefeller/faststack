"""Shift+Enter: stack the defined stacks and open the results in the image editor.

Mixed into AppController (faststack/app.py); every method runs on the
controller instance.

Enter opens the focus stacker's own window on each stack. This runs OpenFocus's
command line instead (method B), in the background and one stack at a time, and
saves the result next to the photos:

* RAW frames give a 16-bit TIFF, plus a JPG of the same name: the photo list
  holds JPGs and RAWs only, so the JPG is what the list shows.
* JPG frames give a JPG.

When a stack is done its file's path is on the clipboard, the image editor has
it open, and the loupe shows it, listed right after the stack's last photo.

The stacks are cleared when the run starts, as Enter does. One that fails, is
stopped, or is cut short by quitting is marked again. The photos count as
stacked once their result is saved, so there is nothing else to undo.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import uuid
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QApplication

from faststack.imaging import stack_versions
from faststack.imaging.editor import _safe_replace
from faststack.io.exif_restore import build_payload, donor_tags
from faststack.io.helicon import openfocus_cli_command
from faststack.io.indexer import RAW_EXTENSIONS
from faststack.io.sidecar import SidecarManager
from faststack.io.utils import make_private_dir

log = logging.getLogger(__name__)

# OpenFocus's own name for method B at its default radius and smoothing, which
# is what the command line runs with.
RESULT_TAG = "OpenFocusB_R8_S4"
_METHOD = stack_versions.StackMethod("openfocus_b", "B", "openfocus_b")
_RESULT_STEM_RE = re.compile(rf"_{RESULT_TAG}(?:-\d+)?$")
# Quitting waits this long for a result that is just being saved.
_SAVE_WAIT_SECONDS = 10


@dataclass
class QuickStackRun:
    """The queue since it was last empty or stopped, for "2 of 3"."""

    total: int = 0
    done: int = 0
    cancel: threading.Event = field(default_factory=threading.Event)


@dataclass
class QuickStackJob:
    files: list[Path]  # what OpenFocus gets
    photos: list[Path]  # the list entries they belong to
    directory: Path
    run: QuickStackRun
    future: Any = None
    process: Any = None  # set by _run_openfocus()
    work_dir: Optional[Path] = None
    # Set when quitting stops waiting for it: it must not appear any more.
    abandoned: threading.Event = field(default_factory=threading.Event)
    # The names of (the file to edit, the JPG for the photo list), and the same
    # once both are saved.
    target: Optional[tuple[Path, Path]] = None
    made: Optional[tuple[Path, Path]] = None


def stacked_tiff_for(jpg_path: Path) -> Optional[Path]:
    """The 16-bit TIFF a stack's JPG was made from, if it is still there."""
    if not _RESULT_STEM_RE.search(jpg_path.stem):
        return None
    tiff = jpg_path.with_suffix(".tif")
    return tiff if tiff.is_file() else None


def _result_stem(last_frame: Path) -> str:
    """A name no file in the folder has. Sorted by name it comes right after the
    last frame ("_" sorts after the "." of its extension)."""
    taken = {Path(name).stem.casefold() for name in os.listdir(last_frame.parent)}
    base = f"{last_frame.stem}_{RESULT_TAG}"
    stem, number = base, 2
    while stem.casefold() in taken:
        stem = f"{base}-{number}"
        number += 1
    return stem


def _put_in_folder(
    made: Path,
    target: Path,
    abandoned: threading.Event,
    mtime_ns: Optional[int] = None,
) -> None:
    """Copy a finished file into the photo folder; it appears there whole, with
    its file date, or not at all once ``abandoned`` is set."""

    def still_free() -> None:
        if target.exists():
            raise RuntimeError(f"{target.name} already exists")
        # Last: looking at a slow drive can take longer than quitting waits.
        if abandoned.is_set():
            raise stack_versions.StackingCancelled()

    # Not an image extension: neither the watcher nor a scan picks it up.
    part = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        shutil.copyfile(made, part)
        if mtime_ns is not None:
            os.utime(part, ns=(mtime_ns, mtime_ns))
        _safe_replace(part, target, check=still_free)
    finally:
        part.unlink(missing_ok=True)


def _write_jpg(stacked: Path, jpg: Path, frames: list[Path], photos: list[Path]) -> None:
    """The JPG of OpenFocus's output, with the EXIF of the stack's last photo."""
    import numpy as np
    from PIL import Image

    if stacked.suffix == ".tif":
        import tifffile

        with tifffile.TiffFile(str(stacked)) as tif:
            page = tif.pages[0]
            data = page.asarray()
            icc_tag = page.tags.get(34675)
            icc = bytes(icc_tag.value) if icc_tag is not None else None
        if data.dtype != np.uint16 or data.ndim != 3 or data.shape[2] < 3:
            raise RuntimeError(f"unexpected RAW stack ({data.dtype}, {data.shape})")
        # The rounded value / 257, without a float copy of the whole picture.
        rgb = Image.fromarray(
            ((data[:, :, :3].astype(np.uint32) + 128) // 257).astype(np.uint8)
        )
    else:
        with Image.open(stacked) as img:
            rgb = img.convert("RGB")
        with Image.open(frames[0]) as first:
            icc = first.info.get("icc_profile")
    tags = donor_tags(photos[-1]) or donor_tags(frames[-1])
    # OpenFocus writes upright pixels.
    exif = build_payload(tags, 1, rgb.size) if tags is not None else None
    stack_versions._save_jpg(rgb, jpg, exif, icc)


class QuickStackMixin:
    """Shift+Enter (``stack_and_edit``)."""

    def _init_quick_stack(self) -> None:
        from faststack.util.executors import create_daemon_threadpool_executor

        # Not Improve Stack's worker: that one can be busy for an hour.
        self._quick_stack_executor = create_daemon_threadpool_executor(
            max_workers=1, thread_name_prefix="QuickStack"
        )
        self._quick_stack_jobs: list[QuickStackJob] = []
        self._quick_stack_run = QuickStackRun()
        # A result to show as soon as a folder scan has listed it.
        self._quick_stack_to_show: Optional[Path] = None
        queued = Qt.ConnectionType.QueuedConnection
        self._quickStackStarted.connect(self._on_quick_stack_started, queued)
        self._quickStackFinished.connect(self._on_quick_stack_finished, queued)

    def _shutdown_quick_stack(self) -> None:
        """Stop OpenFocus, record a stack that was just saved, and put the
        unfinished ones back for next time."""
        jobs = getattr(self, "_quick_stack_jobs", None)
        if jobs is None:
            return
        self._quick_stack_run.cancel.set()
        for job in jobs:
            job.run.cancel.set()
        self._stop_quick_stack_processes()
        self._safe_shutdown_executor(
            self._quick_stack_executor, "quick stack", wait=False
        )
        for job in jobs:
            try:
                job.future.exception(timeout=_SAVE_WAIT_SECONDS)
            except CancelledError:
                pass  # never started
            except TimeoutError:
                job.abandoned.set()  # a drive that is slow or does not answer
                # The JPG comes last. If it is there, only the drive's
                # confirmation is missing.
                if job.target and job.target[1].exists():
                    job.made = job.target
            if job.made:
                self._record_quick_stack(job, notify=False)
            else:
                self._put_back_quick_stack(job, notify=False)
            if job.work_dir is not None:
                shutil.rmtree(job.work_dir, ignore_errors=True)
        jobs.clear()

    def _stop_quick_stack_processes(self) -> None:
        with self._stack_versions_lock:
            running = [job.process for job in self._quick_stack_jobs if job.process]
        for process in running:
            self._stop_raw_process(process)

    # -- Starting --------------------------------------------------------------

    @Slot()
    def stack_and_edit(self) -> None:
        """Stack every defined stack and open each result in the image editor."""
        if self._shutting_down:
            return
        command, _cwd, error = openfocus_cli_command()
        if command is None:
            self.update_status_message(error, timeout=8000)
            return
        snapshot = self._filter_identity_snapshot if self._filter_enabled else None
        if not self.stacks and not (snapshot and snapshot["stack_groups"]):
            self.update_status_message(
                "Already stacking."
                if self._quick_stack_jobs
                else "No stacks: mark one with [ on its first photo and ] on its last."
            )
            return
        if not self._quick_stack_jobs or self._quick_stack_run.cancel.is_set():
            self._quick_stack_run = QuickStackRun()
        single = []

        def queue(files: list[Path]) -> bool:
            if len(files) < 2:
                single.append(files)
                return False
            self._queue_quick_stack(files)
            return True

        self._run_defined_stacks(True, queue)
        if single:
            self.update_status_message(
                "A stack needs at least two photos.", timeout=6000, color="#FFD54F"
            )
        self._show_quick_stack_progress()

    def _queue_quick_stack(self, files: list[Path]) -> None:
        by_file: dict[Path, Path] = {}
        for image in [*self.image_files, *self._all_images]:
            by_file.setdefault(image.path, image.path)
            if image.raw_pair:
                by_file.setdefault(image.raw_pair, image.path)
        photos = [by_file.get(path, path) for path in files]
        run = self._quick_stack_run
        job = QuickStackJob(files, photos, self.image_dir, run)
        run.total += 1
        self._quick_stack_jobs.append(job)
        job.future = self._quick_stack_executor.submit(self._run_quick_stack_job, job)

    @Slot()
    def cancel_quick_stacks(self) -> None:
        if not self._quick_stack_jobs:
            return
        self._quick_stack_run.cancel.set()
        self._stop_quick_stack_processes()
        self.ui_state.quickStackStatus = "Stopping..."

    # -- Worker ----------------------------------------------------------------

    def _run_quick_stack_job(self, job: QuickStackJob) -> None:
        payload: dict[str, Any] = {"job": job}
        cancel = job.run.cancel
        try:
            if cancel.is_set():
                raise stack_versions.StackingCancelled()
            self._emit_stack_signal(self._quickStackStarted, job)
            job.made = self._make_quick_stack(job)
        except stack_versions.StackingCancelled:
            payload["cancelled"] = True
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.exception("Stacking %s failed", job.files[-1])
            payload["error"] = str(exc) or type(exc).__name__
        finally:
            if job.work_dir is not None:
                shutil.rmtree(job.work_dir, ignore_errors=True)
        self._emit_stack_signal(self._quickStackFinished, payload)

    def _make_quick_stack(self, job: QuickStackJob) -> tuple[Path, Path]:
        """Returns (the file to edit, the JPG for the photo list)."""
        root = self._stack_versions_root
        make_private_dir(root)
        if shutil.disk_usage(root).free < stack_versions.MIN_FREE_BYTES:
            raise RuntimeError(f"less than 3 GB free on the disk of {root}")
        # In Improve Stack's folder, which removes what a crash leaves behind.
        job.work_dir = stack_versions.new_versions_dir(root, job.photos[-1])
        job.work_dir.mkdir(parents=True)
        from_raw = any(path.suffix.lower() in RAW_EXTENSIONS for path in job.files)
        stacked = job.work_dir / ("stack.tif" if from_raw else "stack.png")
        self._run_openfocus(
            job,
            stack_versions.openfocus_args(_METHOD, job.files, stacked, job.work_dir),
        )
        if not stacked.is_file() or stacked.stat().st_size == 0:
            raise RuntimeError("OpenFocus wrote no picture")
        made_jpg = job.work_dir / "stack.jpg"
        _write_jpg(stacked, made_jpg, job.files, job.photos)
        # Sorted by date, the result comes right after its last photo.
        taken_ns = job.photos[-1].stat().st_mtime_ns + 1_000_000
        if job.run.cancel.is_set():
            raise stack_versions.StackingCancelled()

        stem = _result_stem(job.files[-1])
        jpg = job.directory / f"{stem}.jpg"
        output = job.directory / f"{stem}.tif" if from_raw else jpg
        job.target = (output, jpg)
        # The TIFF first: once the JPG is listed, both are there.
        if from_raw:
            _put_in_folder(stacked, output, job.abandoned)
        try:
            _put_in_folder(made_jpg, jpg, job.abandoned, taken_ns)
        except Exception:
            if from_raw:
                output.unlink(missing_ok=True)
            raise
        return output, jpg

    # -- Results (Qt thread) ---------------------------------------------------

    def _show_quick_stack_progress(self) -> None:
        if not self._quick_stack_jobs:
            self.ui_state.quickStackStatus = ""
            return
        job = self._quick_stack_jobs[0]
        run = job.run
        if run.cancel.is_set():
            return
        count = f" {run.done + 1} of {run.total}" if run.total > 1 else ""
        self.ui_state.quickStackStatus = (
            f"Stacking{count}: {len(job.files)} photos, "
            f"{job.files[0].stem} to {job.files[-1].stem}..."
        )

    def _on_quick_stack_started(self, _job: QuickStackJob) -> None:
        if not self._shutting_down:
            self._show_quick_stack_progress()

    def _on_quick_stack_finished(self, payload: dict) -> None:
        job: QuickStackJob = payload["job"]
        if self._shutting_down or job not in self._quick_stack_jobs:
            return
        self._quick_stack_jobs.remove(job)
        job.run.done += 1
        self._show_quick_stack_progress()
        if job.made:
            recorded = self._record_quick_stack(job)
            self._open_quick_stack(job, *job.made, recorded=recorded)
            return
        put_back = self._put_back_quick_stack(job)
        if payload.get("cancelled"):
            message = "Stacking stopped"
        else:
            message = f"Stacking failed: {payload['error'][:200]}"
        if not put_back:
            message += (
                f". The stack was {job.files[0].name} to {job.files[-1].name} "
                f"in {job.directory.name}."
            )
        elif self._quick_stack_folder_is_open(job):
            message += "; the stack is marked again."
        else:
            message += f"; the stack is marked again in {job.directory.name}."
        self.update_status_message(message, timeout=15000, color="#FFD54F")

    def _quick_stack_folder_is_open(self, job: QuickStackJob) -> bool:
        return self._key(job.directory) == self._key(self.image_dir)

    def _record_quick_stack(self, job: QuickStackJob, *, notify: bool = True) -> bool:
        """The job's photos have been stacked together. False when that could
        not be saved."""
        if not self._quick_stack_folder_is_open(job):
            # As the folder is now: it may have been open again since.
            sidecar = SidecarManager(job.directory, None)
            self._mark_stacked(sidecar, job.photos, job.files)
            return self._persist_sidecar(sidecar, notify=False)
        self._mark_stacked(self.sidecar, job.photos, job.files)
        if not notify:
            return self._persist_sidecar(notify=False)
        self._queue_sidecar_write()
        self._metadata_cache_index = (-1, -1)
        self.dataChanged.emit()
        self.sync_ui_state()
        return True

    def _put_back_quick_stack(self, job: QuickStackJob, *, notify: bool = True) -> bool:
        """Mark the job's stack again. False when that did not work: its photos
        are not next to each other any more, or belong or are next to a stack
        marked since. Opening the folder would drop all of its stacks then."""
        if not self._quick_stack_folder_is_open(job):
            sidecar = SidecarManager(job.directory, None)
            return sidecar.mark_stack(job.photos) and self._persist_sidecar(
                sidecar, notify=False
            )

        snapshot = self._filter_identity_snapshot if self._filter_enabled else None
        if snapshot is not None:
            images = self._sorted_all_images_for_identity()
            groups = snapshot["stack_groups"]
        else:
            images = self.image_files
            groups = self._resolve_ranges_to_paths(self.stacks)
        order = {self._key(image.path): i for i, image in enumerate(images)}
        marked = self._rebuild_ranges_from_paths_map(groups, order)
        ranges = self._rebuild_ranges_from_paths_map([job.photos], order)
        if len(ranges) != 1:
            return False
        start, end = ranges[0]
        if [start, end] in marked:
            return True  # marked again meanwhile
        if (
            start == end
            or self._stack_identity_projection_blocked
            or any(a <= end + 1 and start <= b + 1 for a, b in marked)
        ):
            return False
        if snapshot is not None:
            groups.append(list(job.photos))
        self.stacks.extend(self._rebuild_ranges_from_paths([job.photos]))
        self.stacks.sort()
        self._persist_stack_state(background=notify)
        self._metadata_cache_index = (-1, -1)
        if notify:
            self.dataChanged.emit()
            self.ui_state.stackSummaryChanged.emit()
            self.sync_ui_state()
        return True

    def _open_quick_stack(
        self, job: QuickStackJob, output: Path, jpg: Path, *, recorded: bool
    ) -> None:
        log.info("Stacked %d photos as %s", len(job.files), output)
        # Before the editor takes the focus: some Wayland compositors accept a
        # clipboard only from the focused window.
        self._cancel_pending_clipboard_image()
        QApplication.clipboard().setText(str(output))
        error = self._open_result_in_image_editor(output, jpg)
        message = f"Stacked as {output.name}; path copied. "
        message += error or "Opened in the image editor."
        if not recorded:
            message += (
                f" Its photos could not be flagged as stacked in {job.directory.name}."
            )
        self.update_status_message(
            message,
            timeout=10000,
            color="#FFD54F" if error or not recorded else "",
        )
        if self._key(job.directory) != self._key(self.image_dir):
            return
        self._quick_stack_to_show = jpg
        if not self._show_finished_quick_stack():
            # Not listed yet: _on_index_scan_ready() calls again.
            self._maybe_start_index_scan()

    def _show_finished_quick_stack(self) -> bool:
        """Show the finished stack if it is listed. False: ask again later."""
        path = self._quick_stack_to_show
        if path is None:
            return True
        if self._key(path.parent) != self._key(self.image_dir):
            self._quick_stack_to_show = None  # another folder was opened
            return True
        index = self._path_to_index.get(self._key(path))
        if index is None:
            if any(self._key(image.path) == self._key(path) for image in self._all_images):
                self._quick_stack_to_show = None  # hidden by the filter
                return True
            return False
        self._quick_stack_to_show = None
        if (
            self._dialog_open
            or self.ui_state.isCropping
            or self.ui_state.isBrushMode
            or self._is_current_live_edit_session_dirty()
        ):
            # Going to another photo now would end what the user is doing.
            log.info("Not switching to %s: an edit or a dialog is open", path.name)
            return True
        if index != self.current_index:
            self._set_current_index(
                index, direction=1 if index > self.current_index else -1
            )
        self._set_grid_view_active(False)
        return True
