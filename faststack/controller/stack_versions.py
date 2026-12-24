"""Improve Stack: stack in-camera focus stacks again and pick the best version.

Mixed into AppController (faststack/app.py); every method runs on the
controller instance. The stacking itself is in
faststack/imaging/stack_versions.py.

* "Improve Stack" (Actions menu) queues the current stacked JPG, or every
  stacked JPG in the batch. One daemon worker runs OpenFocus's command line on
  them, one at a time, while the app stays usable. Nothing in the photo's
  folder changes.
* On a photo with versions, V and Shift+V flip through them in the loupe, like
  the backup badges do (a view override of kind STACK_VERSION_KIND). A version
  can be looked at but not edited.
* Ctrl+Enter keeps the version shown: it replaces the JPG, with a -backup copy
  and an undo entry, as W does. The RAW version also puts its 16-bit scene
  develop next to the photo, which then opens in RAW mode. Choosing the
  camera's version keeps the photo and drops the others.
"""

from __future__ import annotations

import filecmp
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, Slot

from faststack.config import config
from faststack.imaging import raw_scene, stack_versions
from faststack.imaging.editor import _safe_replace, create_backup_file
from faststack.io.child_process import child_environment, log_tool_output
from faststack.io.helicon import openfocus_cli_command
from faststack.io.indexer import JPG_EXTENSIONS, RAW_EXTENSIONS
from faststack.io.utils import fsync_file, make_private_dir
from faststack.io.utils import normalize_path_key as norm_path

log = logging.getLogger(__name__)

STACK_VERSION_KIND = "stack_version"
# Undo entry for a photo replaced by a stack version; see undo_delete in app.py.
STACK_VERSION_ACTION = "stack_version"

_OPENFOCUS_TIMEOUT_SECONDS = 15 * 60
PICKS_LOG_NAME = "stack_picks.jsonl"


@dataclass
class StackJob:
    """One photo waiting for, or having, its versions made."""

    photo: Path
    key: str
    camera_original: Path
    run: StackRun
    process: Optional[subprocess.Popen] = None


@dataclass
class StackRun:
    """The queue since it was last empty or stopped, for "2 of 14".

    Each run has its own cancel: one started while a stopped run is still
    ending must not be stopped with it."""

    total: int = 0
    done: int = 0
    failed: list[str] = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event)


def _free_scene_backup_path(scene: Path) -> Path:
    """<stem>-linear-backup.tif, -backup2, ... : the first name not in use."""
    number = 1
    while True:
        suffix = "" if number == 1 else str(number)
        path = scene.with_name(f"{scene.stem}-backup{suffix}{scene.suffix}")
        if not path.exists():
            return path
        number += 1


class StackVersionsMixin:
    """Improve Stack and the version picker."""

    def _init_stack_versions(self) -> None:
        from faststack.logging_setup import get_app_data_dir
        from faststack.util.executors import create_daemon_threadpool_executor

        self._stack_versions_root = get_app_data_dir() / "stack_versions"
        self._stack_versions_executor = create_daemon_threadpool_executor(
            max_workers=1, thread_name_prefix="StackVersions"
        )
        # File copies for a pick must not wait behind a long stacking run.
        self._stack_pick_executor = create_daemon_threadpool_executor(
            max_workers=1, thread_name_prefix="StackPick"
        )
        self._stack_versions_lock = threading.Lock()
        self._stack_version_sets: dict[str, dict] = {}
        self._stack_jobs: dict[str, StackJob] = {}
        self._stack_run = StackRun()
        self._stack_pick_in_flight: Optional[str] = None
        queued = Qt.ConnectionType.QueuedConnection
        self._stackVersionsLoaded.connect(self._on_stack_versions_loaded, queued)
        self._stackVersionsProgress.connect(self._on_stack_versions_progress, queued)
        self._stackVersionsFinished.connect(self._on_stack_versions_finished, queued)
        self._stackPickStaged.connect(self._on_stack_pick_staged, queued)

        def load() -> None:
            try:
                found = stack_versions.load_all(self._stack_versions_root)
            except OSError:
                log.warning("Could not list stack versions", exc_info=True)
                return
            self._emit_stack_signal(self._stackVersionsLoaded, found)

        self._stack_pick_executor.submit(load)

    @staticmethod
    def _emit_stack_signal(signal, payload) -> None:
        try:
            signal.emit(payload)
        except RuntimeError:
            pass  # The controller is gone (app quitting).

    def _shutdown_stack_versions(self) -> None:
        """Stop the running OpenFocus; its half-made versions are dropped."""
        run = getattr(self, "_stack_run", None)
        if run is None:
            return
        run.cancel.set()
        self._stop_stack_processes()
        self._safe_shutdown_executor(
            self._stack_versions_executor, "stack versions", wait=False
        )
        self._safe_shutdown_executor(
            self._stack_pick_executor, "stack pick", wait=False
        )

    def _stop_stack_processes(self) -> None:
        with self._stack_versions_lock:
            running = [job.process for job in self._stack_jobs.values() if job.process]
        for process in running:
            self._stop_raw_process(process)

    # -- Starting --------------------------------------------------------------

    def _is_stacked_jpg_path(self, path: Path) -> bool:
        return (
            path.suffix.lower() in JPG_EXTENSIONS
            and self._STACKED_JPG_RE.search(path.name) is not None
        )

    def _camera_stack_original(self, photo: Path) -> Path:
        """The camera's own stack: the first backup FastStack made of the
        photo (-backup, before -backup2, ...), else the photo itself."""
        for suffix in ("-backup", "-backup1", "-backup-1"):
            backup = photo.with_name(f"{photo.stem}{suffix}{photo.suffix}")
            if backup.is_file():
                return backup
        return photo

    @Slot()
    def improve_stacks(self) -> None:
        """Stack the current stacked JPG, or those in the batch, again."""
        if self._shutting_down or not self.image_files:
            return
        photos: list[Path] = []
        for start, end in self.batches:
            photos.extend(
                self.image_files[i].path
                for i in range(max(0, start), min(end + 1, len(self.image_files)))
            )
        from_batch = bool(photos)
        if not from_batch and 0 <= self.current_index < len(self.image_files):
            photos = [self.image_files[self.current_index].path]
        stacks = [path for path in photos if self._is_stacked_jpg_path(path)]
        if not stacks:
            self.update_status_message(
                "No in-camera stacks in the batch."
                if from_batch
                else "This photo is not an in-camera stack."
            )
            return
        command, _cwd, error = openfocus_cli_command()
        if command is None:
            self.update_status_message(error, timeout=8000)
            return

        def being_stacked(path: Path) -> bool:
            job = self._stack_jobs.get(self._key(path))
            return job is not None and not job.run.cancel.is_set()

        waiting = [
            path
            for path in stacks
            if self._key(path) not in self._stack_version_sets
            and not being_stacked(path)
        ]
        if not waiting:
            if any(self._key(path) in self._stack_version_sets for path in stacks):
                self.update_status_message(
                    "Versions are ready: press V to compare them.", timeout=5000
                )
            else:
                self.update_status_message("Already being stacked.")
            return
        if not self._stack_jobs or self._stack_run.cancel.is_set():
            self._stack_run = StackRun()
        run = self._stack_run
        methods = stack_versions.methods_from_setting(
            config.get("stack_versions", "methods", fallback="")
        )
        for path in waiting:
            job = StackJob(
                path, self._key(path), self._camera_stack_original(path), run
            )
            with self._stack_versions_lock:
                self._stack_jobs[job.key] = job
            run.total += 1
            self._stack_versions_executor.submit(self._run_stack_job, job, methods)
        count = len(waiting)
        self._set_stack_versions_status(
            f"Improving {count} stack{'s' if count != 1 else ''}..."
        )

    @Slot()
    def cancel_improve_stacks(self) -> None:
        if not self._stack_jobs:
            return
        self._stack_run.cancel.set()
        self._stop_stack_processes()
        self._set_stack_versions_status("Stopping...")

    # -- Worker ----------------------------------------------------------------

    def _run_stack_job(self, job: StackJob, methods) -> None:
        cancel = job.run.cancel
        payload: dict[str, Any] = {"job": job}
        try:
            if cancel.is_set():
                raise stack_versions.StackingCancelled()
            root = self._stack_versions_root
            make_private_dir(root)
            if shutil.disk_usage(root).free < stack_versions.MIN_FREE_BYTES:
                raise RuntimeError(f"less than 3 GB free on the disk of {root}")
            jpg_frames = self._find_stack_input_jpgs(job.photo)
            raw_frames = self._find_stack_input_jpgs(
                job.photo, extensions=RAW_EXTENSIONS
            )
            if len(jpg_frames) < 2 and len(raw_frames) < 2:
                raise RuntimeError("its input frames were not found")
            payload["manifest"] = stack_versions.make_versions(
                photo=job.photo,
                camera_original=job.camera_original,
                jpg_frames=jpg_frames,
                raw_frames=raw_frames,
                methods=methods,
                root=root,
                run_openfocus=lambda args: self._run_openfocus(job, args),
                progress=lambda label: self._emit_stack_signal(
                    self._stackVersionsProgress, (job, label)
                ),
                cancelled=cancel.is_set,
            )
        except stack_versions.StackingCancelled:
            payload["cancelled"] = True
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.exception("Improve Stack failed for %s", job.photo)
            payload["error"] = str(exc) or type(exc).__name__
        self._emit_stack_signal(self._stackVersionsFinished, payload)

    def _run_openfocus(self, job: StackJob, args: list[str]) -> None:
        cancel = job.run.cancel
        command, cwd, error = openfocus_cli_command()
        if command is None:
            raise RuntimeError(error)
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "cwd": str(cwd),
            "env": child_environment(),
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
            )
        process = subprocess.Popen([*command, *args], shell=False, **popen_kwargs)
        if sys.platform != "win32":
            try:
                os.setpriority(os.PRIO_PROCESS, process.pid, 10)
            except OSError:
                pass
        with self._stack_versions_lock:
            job.process = process
        try:
            if cancel.is_set():
                self._stop_raw_process(process)
                raise stack_versions.StackingCancelled()
            try:
                output, _ = process.communicate(timeout=_OPENFOCUS_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self._stop_raw_process(process)
                raise RuntimeError("OpenFocus took too long") from None
        finally:
            with self._stack_versions_lock:
                job.process = None
        if cancel.is_set():
            raise stack_versions.StackingCancelled()
        log_tool_output("OpenFocus", output)
        if process.returncode != 0:
            lines = (output or b"").decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError(
                f"OpenFocus failed (exit code {process.returncode})"
                + (f": {lines[-1]}" if lines else "")
            )

    # -- Results (Qt thread) ---------------------------------------------------

    def _set_stack_versions_status(self, text: str) -> None:
        self.ui_state.stackVersionsStatus = text

    def _on_stack_versions_loaded(self, found: dict) -> None:
        if self._shutting_down:
            return
        for key, manifest in found.items():
            self._stack_version_sets.setdefault(key, manifest)
        if found:
            self.ui_state.stackVersionsChanged.emit()

    def _on_stack_versions_progress(self, payload) -> None:
        job, label = payload
        run = job.run
        if self._shutting_down or run.cancel.is_set():
            return
        count = f" {run.done + 1} of {run.total}" if run.total > 1 else ""
        self._set_stack_versions_status(
            f"Improving stack{count}: {job.photo.stem}, {label}..."
        )

    def _on_stack_versions_finished(self, payload: dict) -> None:
        job: StackJob = payload["job"]
        key, photo, run = job.key, job.photo, job.run
        with self._stack_versions_lock:
            # The photo may be queued again, in a run after a stopped one.
            queued_again = self._stack_jobs.get(key) is not job
            if not queued_again:
                del self._stack_jobs[key]
        if self._shutting_down:
            return
        run.done += 1
        manifest = payload.get("manifest")
        if manifest is not None and queued_again:
            # Done just before the stop; the later run makes its own.
            self._stack_pick_executor.submit(
                shutil.rmtree, Path(manifest["folder"]), True
            )
        elif manifest is not None:
            self._stack_version_sets[key] = manifest
            if manifest["failed"]:
                log.warning(
                    "Improve Stack: %s without %s", photo.name, manifest["failed"]
                )
        elif payload.get("error"):
            run.failed.append(f"{photo.stem}: {payload['error']}")
        self.ui_state.stackVersionsChanged.emit()
        if self._stack_jobs or run is not self._stack_run:
            return
        self._set_stack_versions_status("")
        if run.cancel.is_set():
            self.update_status_message("Improve Stack stopped.")
        elif run.failed:
            message = f"Improve Stack: {run.total - len(run.failed)} ready, "
            message += f"{len(run.failed)} failed ({run.failed[0]})"
            self.update_status_message(message, timeout=12000, color="#FFD54F")
        else:
            self.update_status_message(
                (
                    f"{run.total} stacks are ready to compare: "
                    "Actions > Next Improved Stack."
                    if run.total > 1
                    else f"{photo.stem} is ready to compare: press V."
                ),
                timeout=8000,
            )

    # -- Looking at versions -----------------------------------------------------

    def _current_stack_set(self) -> Optional[dict]:
        sets = getattr(self, "_stack_version_sets", None)
        if not sets:
            return None
        return sets.get(self._current_image_path_key())

    def _viewing_stack_version(self) -> bool:
        return getattr(self, "view_override_kind", None) == STACK_VERSION_KIND

    def get_stack_versions(self) -> list:
        """The current photo's versions for the picker: the photo as it is on
        disk first, then the camera's and OpenFocus's."""
        manifest = self._current_stack_set()
        if manifest is None:
            return []
        viewing = self.view_override_path if self._viewing_stack_version() else None
        entries = [{"id": "", "label": "Photo", "active": viewing is None}]
        for entry in manifest["versions"]:
            path = norm_path(Path(manifest["folder"]) / entry["file"])
            entries.append(
                {
                    "id": entry["id"],
                    "label": entry["label"],
                    "active": path == viewing,
                }
            )
        return entries

    def stack_versions_waiting(self) -> int:
        """Photos in the current list that have versions to compare."""
        sets = getattr(self, "_stack_version_sets", None)
        if not sets:
            return 0
        return sum(1 for key in sets if key in self._path_to_index)

    @Slot(str)
    def show_stack_version(self, version_id: str) -> None:
        """Show one version in the loupe; "" goes back to the photo."""
        manifest = self._current_stack_set()
        if manifest is None:
            return
        if version_id:
            if getattr(self.ui_state, "isCropping", False):
                self.update_status_message("Apply or cancel the crop first.")
                return
            if self._is_current_live_edit_session_dirty():
                self.update_status_message(
                    "This photo has unsaved edits: save them (Ctrl+S) or undo "
                    "them before comparing versions.",
                    timeout=6000,
                )
                return
            entry = next(
                (e for e in manifest["versions"] if e["id"] == version_id), None
            )
            path = Path(manifest["folder"]) / entry["file"] if entry else None
            if path is None or not path.is_file():
                self.update_status_message("That version's file is gone.")
                return
            self.view_override_path = norm_path(path)
            self.view_override_kind = STACK_VERSION_KIND
        elif self._viewing_stack_version():
            self.view_override_path = None
            self.view_override_kind = None
        else:
            return
        self._refresh_after_version_switch()

    def _refresh_after_version_switch(self) -> None:
        self.ui_refresh_generation += 1
        # Back on a photo in RAW mode, the loupe shows the editor's render, not
        # the decoded JPG: keep the last one valid, and render it again in case
        # there is none for the present zoom.
        scene_render = (
            not self.view_override_path and self._loupe_shows_scene_render()
        )
        if not self.view_override_path:
            with self._preview_lock:
                if (
                    self._last_rendered_preview is not None
                    and self._last_rendered_preview_index == self.current_index
                    and self._last_rendered_preview_session_key
                    == self._get_current_live_preview_session_key()
                ):
                    self._last_rendered_preview_gen = self.ui_refresh_generation
        self._maybe_decode_current_image(
            reason="stack-version",
            override_path=(
                Path(self.view_override_path) if self.view_override_path else None
            ),
        )
        self.ui_state.variantBadgesChanged.emit()
        self.ui_state.variantSaveHintChanged.emit()
        self.ui_state.stackVersionsChanged.emit()
        self.ui_state.currentImageSourceChanged.emit()
        if scene_render:
            self._kick_preview_worker()

    def _block_edit_of_stack_version(self) -> bool:
        """True (with a message) while a version is shown: edits would go to
        the photo, not to the version on screen."""
        if not self._viewing_stack_version():
            return False
        self.update_status_message(
            "This is a version to compare. Ctrl+Enter keeps it; then edit it.",
            timeout=5000,
        )
        return True

    def _step_stack_version(self, step: int) -> None:
        if getattr(self, "_is_grid_view_active", False):
            self.update_status_message("Open the photo first; V works in the image view.")
            return
        entries = self.get_stack_versions()
        if not entries:
            self.update_status_message(
                "No stack versions for this photo (Actions > Improve Stack)."
            )
            return
        active = next((i for i, e in enumerate(entries) if e["active"]), 0)
        self.show_stack_version(entries[(active + step) % len(entries)]["id"])

    @Slot()
    def next_stack_version(self) -> None:
        self._step_stack_version(1)

    @Slot()
    def previous_stack_version(self) -> None:
        self._step_stack_version(-1)

    @Slot()
    def next_improved_stack(self) -> None:
        """Go to the next photo that has versions to compare."""
        waiting = sorted(
            self._path_to_index[key]
            for key in self._stack_version_sets
            if key in self._path_to_index
        )
        if not waiting:
            self.update_status_message("No improved stacks to compare here.")
            return
        target = next((i for i in waiting if i > self.current_index), waiting[0])
        if target != self.current_index:
            self.jump_to_image(target)
        if getattr(self, "_is_grid_view_active", False):
            self.toggle_grid_view()

    # -- Keeping one -------------------------------------------------------------

    @Slot()
    def keep_stack_version(self) -> None:
        """Make the version on screen the photo."""
        manifest = self._current_stack_set()
        if manifest is None or not self._viewing_stack_version():
            self.update_status_message(
                "Press V to look at a stack version first."
                if manifest is not None
                else "No stack versions for this photo."
            )
            return
        shown = self.view_override_path
        entry = next(
            (
                e
                for e in manifest["versions"]
                if norm_path(Path(manifest["folder"]) / e["file"]) == shown
            ),
            None,
        )
        if entry is None:
            return
        key = self._current_image_path_key()
        photo = Path(self.image_files[self.current_index].path)
        if entry["id"] == stack_versions.CAMERA_ID:
            self._log_stack_pick(photo, manifest, entry["id"])
            self._drop_stack_versions(key)
            self.update_status_message(
                f"Kept {photo.name} as it is; the other versions are gone."
            )
            return
        if self._stack_pick_in_flight is not None:
            self.update_status_message("Still putting the last version in place.")
            return
        if self._block_if_saving(photo):
            return
        if self.raw_awb_pending_for_current():
            self.update_status_message("RAW white balance is still running.")
            return
        self._stack_pick_in_flight = key
        folder = Path(manifest["folder"])
        fingerprint = self._file_state_fingerprint(photo)
        scene_target = raw_scene.scene_path_for(photo)
        self.update_status_message(f"Putting {entry['label']} in place...")

        def stage() -> None:
            """Copy the files next to the photo; the swap is then a rename."""
            token = uuid.uuid4().hex[:8]
            payload: dict[str, Any] = {
                "key": key,
                "photo": photo,
                "entry": entry,
                "manifest": manifest,
                "fingerprint": fingerprint,
                "directory_key": self._key(photo.parent),
            }
            staged: list[Path] = []
            try:
                jpg = photo.with_name(f".{photo.stem}_{token}{photo.suffix}")
                staged.append(jpg)
                shutil.copyfile(folder / entry["file"], jpg)
                # Written out here: the swap on the GUI thread waits for it.
                fsync_file(jpg, strict=True)
                payload["jpg"] = jpg
                existing = raw_scene.read_scene_metadata(scene_target)
                # A develop of the photo's own RAW is not ours to replace.
                payload["scene_is_ours"] = (
                    not scene_target.exists()
                    or existing is not None
                    and "stack" in existing
                )
                if entry.get("scene") and payload["scene_is_ours"]:
                    scene = photo.with_name(f".{photo.stem}_{token}.tif")
                    staged.append(scene)
                    shutil.copyfile(folder / entry["scene"], scene)
                    fsync_file(scene, strict=True)
                    payload["scene"] = scene
            except OSError as exc:
                log.exception("Could not copy a stack version next to %s", photo)
                payload["error"] = str(exc)
                for path in staged:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        log.warning("Could not remove %s", path)
            self._emit_stack_signal(self._stackPickStaged, payload)

        try:
            self._stack_pick_executor.submit(stage)
        except RuntimeError:
            self._stack_pick_in_flight = None

    def _on_stack_pick_staged(self, payload: dict) -> None:
        self._stack_pick_in_flight = None
        try:
            error = payload.get("error") or self._apply_stack_pick(payload)
            if error and not self._shutting_down:
                self.update_status_message(
                    f"Version not used: {error}", timeout=8000, color="#FFD54F"
                )
        finally:
            for name in ("jpg", "scene"):
                if payload.get(name) is not None:
                    try:
                        payload[name].unlink(missing_ok=True)
                    except OSError:
                        log.warning("Could not remove %s", payload[name])

    def _apply_stack_pick(self, payload: dict) -> Optional[str]:
        """Swap the staged files in. Returns an error message, or None."""
        photo: Path = payload["photo"]
        key: str = payload["key"]
        entry: dict = payload["entry"]
        if self._shutting_down:
            return "FastStack is closing."
        if payload["directory_key"] != self._key(self.image_dir):
            return "another folder was opened."
        # "Discard all" works while the files are being copied, and has told
        # the user that the photo stays as it is.
        active = self._stack_version_sets.get(key)
        if active is None or active["folder"] != payload["manifest"]["folder"]:
            return f"the versions of {photo.name} were discarded."
        if self._file_state_fingerprint(photo) != payload["fingerprint"]:
            return f"{photo.name} changed meanwhile."
        if self._raw_awb_target_busy(photo, key):
            return f"{photo.name} is being saved."
        on_current = self._current_image_path_key() == key
        if on_current and self._is_current_live_edit_session_dirty(of_photo=True):
            return "the photo has unsaved edits."
        try:
            original_stat = photo.stat()
        except OSError as exc:
            return str(exc)
        backup = create_backup_file(photo)
        if backup is None:
            return f"could not back up {photo.name}."
        scene_target = raw_scene.scene_path_for(photo)
        self._suppress_watcher_paths(photo, backup, scene_target)
        # RAW mode must never show another version than the JPG does: the
        # 16-bit file and the JPG change together or not at all. An earlier
        # pick's 16-bit file is set aside, as the JPG is, for undo. The new one
        # goes in last: if FastStack is killed in between, the photo is left
        # without a 16-bit file rather than with that of another version.
        scene_backup: Optional[Path] = None
        # The edits made on that 16-bit file go with it. They also open on the
        # new one, whose first save would replace them.
        developed = self._stack_developed_path(photo)
        developed_backup: Optional[Path] = None
        developed_metadata: Optional[dict] = None
        jpg_replaced = scene_installed = False
        try:
            if payload["scene_is_ours"] and scene_target.exists():
                developed_metadata = self._capture_metadata_snapshot(
                    self.sidecar, developed
                )
                if payload.get("scene") is not None and developed.exists():
                    developed_backup = create_backup_file(developed)
                    if developed_backup is None:
                        raise OSError(f"{developed.name} could not be backed up")
                    self._suppress_watcher_paths(developed_backup)
                aside = _free_scene_backup_path(scene_target)
                scene_target.rename(aside)
                scene_backup = aside
            _safe_replace(payload["jpg"], photo)
            jpg_replaced = True
            if payload.get("scene") is not None:
                _safe_replace(payload["scene"], scene_target)
                scene_installed = True
        except OSError as exc:
            log.exception("Could not put a stack version in place of %s", photo)
            if jpg_replaced:
                try:
                    _safe_replace(backup, photo)
                except OSError:
                    log.exception("Could not put %s back", photo)
                    return (
                        f"its 16-bit file could not be written ({exc}). "
                        f"{photo.name} is the new version; the old one is "
                        f"{backup.name}."
                    )
            if scene_backup is not None:
                try:
                    scene_backup.rename(scene_target)
                except OSError:
                    log.exception("Could not put %s back", scene_target)
            if developed_backup is not None:
                developed_backup.unlink(missing_ok=True)
            backup.unlink(missing_ok=True)
            return f"could not replace {photo.name}: {exc}"
        try:
            # As FastStack's saves do: a folder sorted by date keeps its order.
            os.utime(photo, (original_stat.st_atime, original_stat.st_mtime))
        except OSError:
            log.warning("Could not restore timestamps on %s", photo)

        try:
            self._retire_pending_saves_for_photoshop(photo, photo)
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("Could not retire pending saves for %s", photo)
        meta = self.sidecar.get_metadata(photo)
        restacked_before = (meta.restacked, meta.restacked_date)
        meta.restacked = True
        meta.restacked_date = datetime.now().strftime("%Y-%m-%d")
        # The saved edits belong to the old picture, whose frame is smaller.
        metadata_before = self._mark_image_edited_in_sidecar(
            self.sidecar, photo, clear_saved_edit_state=True, background=True
        )
        undo = self._build_edit_undo_data(
            photo,
            backup,
            metadata_path=photo,
            metadata_before=metadata_before,
            sidecar=self.sidecar,
        )
        undo["stack_version"] = {
            "key": key,
            "manifest": payload["manifest"],
            "restacked": restacked_before,
            "scene_installed": scene_installed,
            "scene_backup": str(scene_backup) if scene_backup else None,
            "developed_backup": str(developed_backup) if developed_backup else None,
            "developed_metadata": developed_metadata,
            "mode": self._edit_source_mode_by_key.get(key),
        }
        self.undo_history.append((STACK_VERSION_ACTION, undo, time.time()))
        self._log_stack_pick(photo, payload["manifest"], entry["id"])
        log.info("Stack version %s replaced %s (backup %s)", entry["id"], photo, backup)

        self._drop_stack_versions(key, picked=entry["id"])
        self._use_edit_mode_for_stack(photo, "raw" if scene_installed else "jpeg")
        self._refresh_after_raw_awb(photo, on_current=on_current)
        self._auto_add_edited_to_batch_if_enabled(photo)
        self.update_status_message(
            f"{photo.name} is now version {entry['label']}"
            + (", editable in 16-bit" if scene_installed else "")
            + " (Ctrl+Z to undo).",
            timeout=6000,
        )
        return None

    def _use_edit_mode_for_stack(self, photo: Path, mode: str) -> None:
        """Open the photo in this mode from now on, starting with the next
        editor load; an editor still holding its old develop is dropped."""
        key = self._key(photo)
        self._edit_source_mode_by_key[key] = mode
        if self._raw_awb_editor_holds(raw_scene.scene_path_for(photo)):
            if self.ui_state.isEditorOpen:
                self.ui_state.isEditorOpen = False
            self.image_editor.clear()
            self._clear_live_edit_session_state()
        if self._current_image_path_key() == key:
            self._edit_mode_photo_key = None

    def _has_stack_scene(self, image_file) -> bool:
        """True for an improved stack picked in 16-bit: it has a scene develop
        but no RAW. Only looks on disk for photos marked restacked."""
        if not self._is_stacked_jpg_path(image_file.path):
            return False
        meta = self.sidecar.get_metadata(
            image_file.path, create=False, migrate=False
        )
        return bool(getattr(meta, "restacked", False)) and image_file.has_raw_scene

    def _undo_stack_version_pick(self, data: Any) -> str:
        """After undo put the backup back: the rest of what the pick changed.

        Returns what to tell the user."""
        message = "Undid the stack version (press V to compare again)."
        info = data.get("stack_version") if isinstance(data, dict) else None
        if not info:
            return message
        photo = Path(data["saved_path"])
        folder = Path(info["manifest"]["folder"])
        # A set made since the pick stays; it is waiting for a choice.
        newer = info["key"] in self._stack_version_sets
        # Another window's start can have cleaned up a picked set by now.
        kept = stack_versions.read_manifest(folder) is not None
        if not newer and not kept:
            message = "Undid the stack version. The other versions are gone."
        if info["scene_installed"]:
            developed = self._stack_developed_path(photo)
            if developed.exists() and not info["scene_backup"]:
                # Edits made on the picked RAW version; picking it again
                # opens with them.
                message += f" Its edits stay in {developed.name}."
            scene = raw_scene.scene_path_for(photo)
            try:
                scene.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Could not remove %s", scene, exc_info=True)
                message += f" Its 16-bit file {scene.name} could not be removed: {exc}"
        mode = "jpeg"
        if info["scene_backup"]:
            scene_backup = Path(info["scene_backup"])
            scene = raw_scene.scene_path_for(photo)
            try:
                # Not over a develop made since, nor over one that could not
                # be removed above.
                if scene.exists():
                    raise FileExistsError(f"{scene.name} is in the way")
                scene_backup.rename(scene)
                mode = info["mode"] or "raw"
                if info["scene_installed"]:
                    message += self._undo_stack_developed(data)
            except OSError as exc:
                log.warning("Could not restore %s", scene, exc_info=True)
                message += f" Its 16-bit file is still {scene_backup.name}: {exc}"
        self._use_edit_mode_for_stack(photo, mode)
        sidecar = data.get("sidecar") or self.sidecar
        meta = sidecar.get_metadata(photo)
        meta.restacked, meta.restacked_date = info["restacked"]
        self._persist_sidecar(sidecar)
        if not newer and kept:
            manifest = {k: v for k, v in info["manifest"].items() if k != "picked"}
            try:
                stack_versions.write_manifest(folder, manifest)
            except OSError:
                log.warning("Could not restore %s", folder, exc_info=True)
            self._stack_version_sets[info["key"]] = manifest
            self.ui_state.stackVersionsChanged.emit()
        return message

    @staticmethod
    def _stack_developed_path(photo: Path) -> Path:
        """Where edits of the photo's 16-bit file are saved."""
        return photo.with_name(f"{photo.stem}-developed.jpg")

    def _undo_stack_developed(self, data: dict) -> str:
        """The version before this one was 16-bit too: give it back its own
        edits, and keep a copy of those made on this one.

        Returns what to add to the message."""
        info = data["stack_version"]
        developed = self._stack_developed_path(Path(data["saved_path"]))
        before = Path(info["developed_backup"]) if info["developed_backup"] else None
        note = ""
        try:
            if before is not None and not before.exists():
                return f" The edits of the version before it are gone ({before.name})."
            if developed.exists():
                if before is None or not filecmp.cmp(before, developed, shallow=False):
                    aside = create_backup_file(developed)
                    if aside is None:
                        raise OSError(f"{developed.name} could not be backed up")
                    self._suppress_watcher_paths(aside)
                    note = f" Its edits are in {aside.name}."
                self._suppress_watcher_paths(developed)
                if before is None:
                    developed.unlink()
            if before is not None:
                _safe_replace(before, developed)
        except OSError as exc:
            log.warning("Could not restore %s", developed, exc_info=True)
            where = f"; those of the version before are in {before.name}" if before else ""
            return f" Its edits are still in {developed.name}{where}: {exc}"
        self._invalidate_decoded_path(developed, force=True)
        self._restore_metadata_snapshot(
            data.get("sidecar") or self.sidecar,
            developed,
            info["developed_metadata"],
        )
        return note

    @Slot()
    def discard_stack_versions(self) -> None:
        """Drop the current photo's versions; the photo stays as it is."""
        key = self._current_image_path_key()
        if key is None or key not in self._stack_version_sets:
            return
        self._drop_stack_versions(key)
        self.update_status_message("Stack versions discarded; the photo is unchanged.")

    def _drop_stack_versions(self, key: str, *, picked: str = "") -> None:
        """Take a photo's versions out of the picker.

        After a pick the files stay for a day (marked in the manifest), so
        Ctrl+Z can bring the versions back; otherwise they are deleted.
        """
        manifest = self._stack_version_sets.pop(key, None)
        if self._viewing_stack_version() and self._current_image_path_key() == key:
            self.view_override_path = None
            self.view_override_kind = None
            self._refresh_after_version_switch()
        else:
            self.ui_state.stackVersionsChanged.emit()
        if manifest is None:
            return
        folder = Path(manifest["folder"])
        if not picked:
            self._stack_pick_executor.submit(shutil.rmtree, folder, True)
            return
        try:
            stack_versions.write_manifest(folder, {**manifest, "picked": picked})
        except OSError:
            log.warning("Could not mark %s as picked", folder, exc_info=True)

    def _log_stack_pick(self, photo: Path, manifest: dict, version_id: str) -> None:
        """Remember what won, on this computer only: enough of these could
        teach FastStack to choose by itself."""
        record = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "photo": photo.name,
            "frames": manifest.get("frames"),
            "offered": [entry["id"] for entry in manifest["versions"]],
            "picked": version_id,
        }
        try:
            path = self._stack_versions_root.parent / PICKS_LOG_NAME
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
        except OSError:
            log.warning("Could not record the stack pick", exc_info=True)
