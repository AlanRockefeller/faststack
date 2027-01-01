"""Handing the current image to the external image editor (Photoshop, GIMP)
and the unsaved-edits prompt around it.

Mixed into AppController (faststack/app.py); every method runs on the
controller instance.
"""

import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import (
    Slot,
)
from PySide6.QtWidgets import (
    QApplication,
)

from faststack.config import DEFAULT_CONFIG, config, detect_image_editor_path
from faststack.controller.quick_stack import stacked_tiff_for
from faststack.io.arguments import parse_external_arguments
from faststack.io.child_process import launch_with_relayed_output
from faststack.io.executable_validator import validate_executable_path
from faststack.io.exif_restore import DonorTags, donor_tags, frame_of, restore_exif
from faststack.io import editor_originals
from faststack.io.indexer import RAW_EXTENSIONS
from faststack.io.sidecar import SidecarManager

log = logging.getLogger(__name__)


_PHOTOSHOP_HANDOFF_MAX_AGE_SECONDS = 24 * 60 * 60
_JPEG_SUFFIXES = frozenset({".jpg", ".jpeg", ".jpe"})

# Raws PhotoCraft opens only as the camera's embedded JPEG preview (Canon CR3).
# It gets FastStack's developed TIFF instead. PhotoCraft 0.24.6 and later
# decode compressed Olympus ORF themselves.
PHOTOCRAFT_UNDECODED_RAWS = frozenset({".cr3"})


def is_photocraft_editor(editor_path: str) -> bool:
    """True for PhotoCraft's executable (photocraft, photocraft.exe)."""
    return Path(editor_path).stem.lower() == "photocraft"


# Undo entry for a JPG the image editor saved over; app.py restores its backup.
IMAGE_EDITOR_EDIT_ACTION = "image_editor_edit"

# _track_photoshop_handoff's default: fingerprint the JPG when it is called.
_SAMPLE_NOW = object()


@dataclass
class PhotoshopHandoffState:
    jpg_path: Path
    baseline_fingerprint: Optional[tuple[int, int, int, int, int]]
    launched_at: float
    # The JPG as it was before the handoff (its backup once the editor saves
    # over it), and the edit metadata then, for Ctrl+Z.
    original: Optional[editor_originals.HeldOriginal] = None
    metadata_path: Optional[Path] = None
    metadata_before: Optional[dict] = None


@dataclass
class ExifRestoreFrame:
    """A camera frame handed to the image editor: JPGs of it that the editor
    saves without EXIF (PhotoCraft saves none) get it back."""

    handed_key: Optional[str]  # the JPG that was handed over
    snapshot: Optional[DonorTags]  # its EXIF when it was handed over
    launched_at: float


class ImageEditorHandoffMixin:
    # ------------------------------------------------------------------
    # Restoring the EXIF the editor dropped

    def _track_exif_restore(self, jpg_path: Path, source_path: Path) -> None:
        """Remember the frame handed to the editor, and the EXIF it has now:
        once the editor saves over a JPG with no RAW beside it, no other copy
        of that EXIF is left."""
        if not config.getboolean("photoshop", "restore_exif", fallback=True):
            return
        snapshot = donor_tags(jpg_path) if jpg_path.is_file() else None
        if snapshot is None and source_path != jpg_path:
            snapshot = donor_tags(source_path)
        frame_key = (self._key(jpg_path.parent), frame_of(jpg_path))
        self._exif_restore_frames[frame_key] = ExifRestoreFrame(
            handed_key=self._key(jpg_path),
            snapshot=snapshot,
            launched_at=time.monotonic(),
        )

    def _schedule_exif_restores(self, changed_paths: set) -> None:
        """JPGs of a handed-over frame that changed: put back missing EXIF.

        Runs on the GUI thread; the file work is done in the background and
        only writes a JPG with no capture time and no camera in its EXIF.
        """
        frames = self._exif_restore_frames
        if not frames or not changed_paths:
            return
        cutoff = time.monotonic() - _PHOTOSHOP_HANDOFF_MAX_AGE_SECONDS
        for frame_key in [k for k, f in frames.items() if f.launched_at < cutoff]:
            frames.pop(frame_key, None)
        if not config.getboolean("photoshop", "restore_exif", fallback=True):
            return
        for changed in changed_paths:
            if changed is None:
                continue
            path = Path(changed)
            if path.suffix.lower() not in _JPEG_SUFFIXES:
                continue
            frame = frames.get((self._key(path.parent), frame_of(path)))
            if frame is None:
                continue
            key = self._key(path)
            if key in self._exif_restore_inflight:
                continue
            with self._suppressed_paths_lock:
                if self._saving_path_keys.get(key):
                    continue  # FastStack itself is writing it
            fingerprint = self._file_state_fingerprint(path)
            if fingerprint is None:
                continue
            # Once per version of the file: a write that did not take must
            # not loop through the watcher.
            attempt = (key, fingerprint)
            if attempt in self._exif_restore_attempted:
                continue
            self._exif_restore_attempted.add(attempt)
            self._exif_restore_inflight.add(key)
            try:
                future = self._exif_restore_executor.submit(
                    restore_exif, path, frame.snapshot, key == frame.handed_key
                )
            except RuntimeError:
                self._exif_restore_inflight.discard(key)
                return  # shutting down
            future.add_done_callback(
                lambda f, key=key: self._exifRestoreDone.emit(key, f)
            )

    def _on_exif_restore_done(self, key: str, future: Any) -> None:
        self._exif_restore_inflight.discard(key)
        if getattr(self, "_shutting_down", False):
            return
        try:
            result = future.result()
        except Exception:
            log.exception("Restoring EXIF failed")
            return
        if result is None:
            return
        # The EXIF panel cached what the file said before.
        for cache_key in [k for k in self._exif_brief_cache if key in k]:
            self._exif_brief_cache.pop(cache_key, None)
        if self.image_files and 0 <= self.current_index < len(self.image_files):
            context = self._exif_brief_context_key(self.current_index)
            if key in context:
                self._exif_pending_path = context
                self._read_exif_deferred()
        self.update_status_message(
            f"{result.path.name} came back from the editor without EXIF: "
            f"capture time, GPS and camera restored from {result.source}."
        )

    def _track_photoshop_handoff(
        self,
        jpg_path: Path,
        original: Optional[editor_originals.HeldOriginal] = None,
        metadata_path: Optional[Path] = None,
        metadata_before: Optional[dict] = None,
        baseline_fingerprint: Any = _SAMPLE_NOW,
    ) -> None:
        """Remember the JPG that Photoshop is expected to overwrite.

        baseline_fingerprint: the JPG as sampled before the editor was
        started (an editor that saves at once must not match it; None: there
        was no JPG); sampled now when not given."""
        key = self._key(jpg_path)
        if not key:
            return
        if baseline_fingerprint is _SAMPLE_NOW:
            baseline_fingerprint = self._file_state_fingerprint(jpg_path)
        self._photoshop_handoffs[key] = PhotoshopHandoffState(
            jpg_path=jpg_path,
            baseline_fingerprint=baseline_fingerprint,
            launched_at=time.monotonic(),
            original=original,
            metadata_path=metadata_path,
            metadata_before=metadata_before,
        )

    def _pending_handoff(self, jpg_path: Path) -> Optional[PhotoshopHandoffState]:
        """An earlier handoff of this JPG that the editor has not saved over
        yet, with its copy still there: pressing P again reuses it."""
        handoffs = getattr(self, "_photoshop_handoffs", None) or {}
        state = handoffs.get(self._key(jpg_path))
        if (
            state is None
            or state.original is None
            or time.monotonic() - state.launched_at > _PHOTOSHOP_HANDOFF_MAX_AGE_SECONDS
            or not state.original.copy.is_file()
            or self._file_state_fingerprint(jpg_path) != state.baseline_fingerprint
        ):
            return None
        return state

    def _consume_photoshop_overwrites(self, changed_paths: set) -> list[Path]:
        """Return Photoshop handoffs whose JPG now differs from their baseline."""
        if not changed_paths:
            return []

        cutoff = time.monotonic() - _PHOTOSHOP_HANDOFF_MAX_AGE_SECONDS
        self._photoshop_handoffs = {
            key: state
            for key, state in self._photoshop_handoffs.items()
            if state.launched_at >= cutoff
        }

        overwritten: list[Path] = []
        for changed_path in changed_paths:
            if changed_path is None:
                continue
            key = self._key(changed_path)
            state = self._photoshop_handoffs.get(key)
            if state is None:
                continue
            current = self._file_state_fingerprint(state.jpg_path)
            if current is None or current == state.baseline_fingerprint:
                continue
            overwritten.append(state.jpg_path)
            self._photoshop_handoffs.pop(key, None)
            if state.original is not None and state.original.copy.is_file():
                # Like a FastStack save: the original becomes a backup beside
                # the photo, and Ctrl+Z puts it back.
                backup_path = editor_originals.put_beside(
                    state.original, in_use=self._originals_undo_needs()
                )
                if backup_path is None:
                    backup_path = state.original.copy
                    self.update_status_message(
                        f"Could not write a backup beside {state.jpg_path.name}. "
                        "Ctrl+Z restores it once its folder can be written; "
                        f"until then the original is {backup_path}.",
                        timeout=10000,
                    )
                else:
                    self._index_rescan_needed = True  # for its backup badge
                self.undo_history.append(
                    (
                        IMAGE_EDITOR_EDIT_ACTION,
                        self._build_edit_undo_data(
                            state.jpg_path,
                            backup_path,
                            metadata_path=state.metadata_path,
                            metadata_before=state.metadata_before,
                            sidecar=self.sidecar,
                        ),
                        time.time(),
                    )
                )
        # Saves over a JPG whose handoff is no longer tracked (a day old, or
        # from before the folder was left and opened again).
        in_use = self._originals_undo_needs() | {
            state.original.copy
            for state in self._photoshop_handoffs.values()
            if state.original is not None
        }
        if editor_originals.settle(self.image_dir, skip=in_use):
            self._index_rescan_needed = True
        return overwritten

    def _originals_undo_needs(self) -> set[Path]:
        """The files Ctrl+Z would restore, whatever made them. One of them is
        still a held copy when no backup could be written beside the photo; it
        must stay put."""
        return {
            Path(data["backup_path"])
            for _action, data, _when in self.undo_history
            if isinstance(data, dict) and data.get("backup_path")
        }

    def _persist_photoshop_overwrite_batches(self, paths: list[Path]) -> int:
        """Persist auto-batch flags before the watcher rebuilds runtime ranges."""
        if not paths or not self.ui_state.autoAddEditedToBatch:
            return 0

        added = 0
        for path in paths:
            meta = self.sidecar.get_metadata(path)
            if not meta.batch:
                meta.batch = True
                self._auto_batched_keys.add(self._key(path))
                added += 1
            self._keep_batched_if_not_undoable(path, path)
        if added:
            if not self._persist_sidecar():
                return 0
        return added

    def _retire_pending_saves_for_photoshop(
        self,
        image_path: Path,
        handoff_path: Path,
        *,
        dry_run: bool = False,
    ) -> bool:
        """Drop deferred FastStack saves when Photoshop takes ownership.

        With ``dry_run`` nothing is changed; the return value says whether
        there is anything that would be dropped.
        """
        image_key = self._key(image_path)
        handoff_key = self._key(handoff_path)
        handoff_keys = {key for key in (image_key, handoff_key) if key is not None}

        def request_matches(request: Any, fallback_target: Any = None) -> bool:
            if not isinstance(request, dict):
                return False
            context = request.get("context", {})
            if image_key is not None and context.get("save_image_key") == image_key:
                return True
            target = context.get("target") or fallback_target
            try:
                return bool(target and self._key(Path(target)) in handoff_keys)
            except (OSError, TypeError, ValueError):
                return False

        retired_requests = 0
        for save_image_key, request in list(self._pending_edit_save_requests.items()):
            if save_image_key in handoff_keys or request_matches(request):
                if not dry_run:
                    self._pending_edit_save_requests.pop(save_image_key, None)
                retired_requests += 1

        for target, request in list(self._pending_save_recovery.items()):
            if request_matches(request, target):
                if not dry_run:
                    self._pending_save_recovery.pop(target, None)
                retired_requests += 1

        cleared_persisted_state = False
        cleanup_saved = True
        metadata_paths: dict[str, Path] = {}
        for path in (image_path, handoff_path):
            metadata_key = self.sidecar.metadata_key_for_path(path)
            if metadata_key:
                metadata_paths.setdefault(metadata_key, path)
        for path in metadata_paths.values():
            meta = self.sidecar.get_metadata(path, create=False)
            edit_state = getattr(meta, "edit_state", None) if meta is not None else None
            if (
                isinstance(edit_state, dict)
                and edit_state.get("status") == "pending_save"
            ):
                if not dry_run:
                    meta.edit_state = None
                cleared_persisted_state = True
        if dry_run:
            return bool(retired_requests or cleared_persisted_state)
        if cleared_persisted_state:
            cleanup_saved = self._persist_sidecar()

        if retired_requests or cleared_persisted_state:
            log.info(
                "Image editor handoff retired %d deferred save request(s)%s",
                retired_requests,
                " and persisted pending edit state" if cleared_persisted_state else "",
            )
        return bool(retired_requests or cleared_persisted_state) and cleanup_saved

    def _discard_current_live_edits_for_photoshop(self) -> bool:
        """Discard dirty FastStack state after handing the image to Photoshop."""
        if not self._is_current_live_edit_session_dirty():
            return False

        if self.ui_state.isCropping:
            self.ui_state.isCropRotating = False
            self.ui_state.isCropping = False
            self._clear_crop_mode_snapshot()

        self._clear_active_auto_adjust_state(
            "Image editor handoff discarded unsaved FastStack edits",
            clear_editor=False,
        )
        if self.image_editor:
            self.image_editor.reset_edits()
        self._restore_removed_color_chart()
        if hasattr(self.ui_state, "reset_editor_state"):
            self.ui_state.reset_editor_state()

        self._clear_live_edit_session_state()
        self._hq_preview_timer.stop()
        with self._preview_lock:
            self._preview_token += 1
            self._preview_pending = False
            cancel_event = self._preview_refinement_cancel
            if cancel_event is not None:
                cancel_event.set()
            self._clear_last_rendered_preview_locked()

        if self.ui_state.isEditorOpen:
            self.ui_state.isEditorOpen = False
        elif self.image_editor:
            self.image_editor.clear()

        if 0 <= self.current_index < len(self.image_files):
            current_path = self.image_files[self.current_index].path
            self._invalidate_decoded_path(current_path, force=True)
        self.prefetcher.update_prefetch(self.current_index)
        self.sync_ui_state()
        # The cover frame was dropped with the rest; decode it again.
        self._restart_quality_decode_timer()
        if self.ui_state.isHistogramVisible:
            self.update_histogram()

        log.info("Discarded unsaved FastStack edits for image editor handoff")
        return True

    def _resolve_image_editor_path(self) -> Optional[str]:
        """Return the configured image editor, or detect one if it is missing.

        A configured path that exists is always used. Otherwise look for
        Photoshop, then GIMP. Remember the detected path only when the
        configured value is empty or the bundled default placeholder, so a
        temporarily unavailable custom path remains saved.
        """
        configured = config.get("photoshop", "exe")
        if configured:
            expanded = os.path.expanduser(os.path.expandvars(configured.strip('" ')))
            if os.path.isfile(expanded):
                return expanded

        detected = detect_image_editor_path()
        if detected:
            log.info(
                "Image editor path %r not found; using detected %s",
                configured,
                detected,
            )
            if not configured or configured == DEFAULT_CONFIG["photoshop"]["exe"]:
                config.set("photoshop", "exe", detected)
                config.save()
        return detected

    @Slot()
    def edit_in_photoshop(self):
        self._edit_in_image_editor(confirm_unsaved=True)

    def _image_editor_prompt_image_key(self) -> Optional[str]:
        if not (0 <= self.current_index < len(self.image_files)):
            return None
        return self._key(self.image_files[self.current_index].path)

    def _prompt_before_image_editor_handoff(
        self,
        image_path: Path,
        jpg_path: Path,
        editor_path: Path,
    ) -> bool:
        """Ask before a handoff would discard FastStack edits. True = asked."""
        live_dirty = self._is_current_live_edit_session_dirty()
        other_pending = self._retire_pending_saves_for_photoshop(
            image_path,
            jpg_path,
            dry_run=True,
        )
        if not (live_dirty or other_pending):
            return False

        self._image_editor_prompt = {
            "image_key": self._key(image_path),
            "can_save": live_dirty,
        }
        message = (
            "This image has FastStack edits that are not saved. The image "
            "editor saves over the JPG, so FastStack has to drop unsaved "
            "edits when it hands the image over."
        )
        if live_dirty and editor_path != jpg_path:
            message += (
                f"\n\nThe editor will open {editor_path.name}, so saved "
                "FastStack edits will not show up there."
            )
        self.ui_state.imageEditorUnsavedPromptRequested.emit(message, live_dirty)
        return True

    @Slot(str)
    def resolve_image_editor_unsaved_prompt(self, choice: str) -> None:
        """QML: the user's answer to the unsaved-edits handoff prompt.

        ``choice`` is "save", "discard" or "cancel".
        """
        prompt = getattr(self, "_image_editor_prompt", None)
        self._image_editor_prompt = None
        if prompt is None or choice not in ("save", "discard"):
            return
        if self._image_editor_prompt_image_key() != prompt.get("image_key"):
            self.update_status_message(
                "The current image changed, so the image editor was not opened.",
                timeout=4000,
            )
            return
        if choice == "discard":
            self._edit_in_image_editor(confirm_unsaved=False)
            return
        if not prompt.get("can_save"):
            return

        request, outcome = self._save_current_session_async(
            saving_status="Saving before opening the image editor..."
        )
        if request is None:
            if outcome == "nothing":
                # Nothing left to save (the edits were neutral); hand over.
                self._edit_in_image_editor(confirm_unsaved=False)
            return
        context = request["context"]
        self._image_editor_after_save = {
            "request_id": context.get("save_request_id"),
            "image_keys": {
                key
                for key in (
                    prompt.get("image_key"),
                    (
                        self._key(Path(context["target"]))
                        if context.get("target")
                        else None
                    ),
                )
                if key
            },
        }

    def _continue_image_editor_after_save(self, save_result: dict) -> None:
        """Launch the image editor once its "Save first" save has finished."""
        pending = getattr(self, "_image_editor_after_save", None)
        if pending is None or save_result.get("save_request_id") != pending.get(
            "request_id"
        ):
            return
        if self._shutting_down:
            self._image_editor_after_save = None
            return
        if not save_result.get("success"):
            if self._save_target_is_in_flight(save_result.get("target")):
                return  # The save handler queued its automatic retry.
            self._image_editor_after_save = None
            self.update_status_message(
                "Save failed, so the image editor was not opened.",
                timeout=5000,
            )
            return
        self._image_editor_after_save = None
        if self._image_editor_prompt_image_key() not in pending.get("image_keys", ()):
            self.update_status_message(
                "Image saved. The image editor was not opened because the "
                "current image changed.",
                timeout=5000,
            )
            return
        # Ask again if new edits were made while the save ran.
        self._edit_in_image_editor(confirm_unsaved=True)

    def _develop_raw_then_open_image_editor(
        self, image_file: Any, confirm_unsaved: bool
    ) -> None:
        """Develop the current RAW, then open the image editor on the TIFF."""
        if self._is_raw_development_in_flight(image_file):
            # Started from Develop RAW: its completion loads the FastStack
            # editor, so leave it alone rather than taking it over.
            self.update_status_message(
                "The RAW is still developing. Press P again when it is done."
            )
            return
        self._image_editor_after_develop = {
            "develop_key": self._raw_development_key_for_image(image_file),
            "image_key": self._key(image_file.path),
            "confirm_unsaved": confirm_unsaved,
            # The edits a "Discard" answer covered; any made while the RAW
            # develops were not covered, so the prompt is shown again.
            "edit_revision": self._get_current_preview_session_provenance(),
        }
        if not self._develop_raw_backend():
            self._image_editor_after_develop = None
            return
        self.update_status_message(
            "Developing RAW for the image editor... please wait."
        )

    def _cancel_image_editor_after_develop_unless(self, path: Any) -> None:
        """Navigation: moving to any other photo cancels a pending hand-over,
        so coming back before the develop finishes does not open the editor.
        A list rebuild that stays on the same photo keeps it."""
        pending = getattr(self, "_image_editor_after_develop", None)
        if pending is not None and self._key(path) != pending.get("image_key"):
            self._image_editor_after_develop = None

    def _continue_image_editor_after_develop(self, result: Any) -> bool:
        """Open the image editor after its RAW develop. True = handled here."""
        pending = getattr(self, "_image_editor_after_develop", None)
        if pending is None or pending.get("develop_key") != result.develop_key:
            return False
        self._image_editor_after_develop = None
        if not result.success:
            return False  # The caller reports the failure.
        if self._image_editor_prompt_image_key() != pending.get("image_key"):
            self.update_status_message(
                "RAW developed. The image editor was not opened because the "
                "current image changed.",
                timeout=5000,
            )
            return True
        image_file = self.image_files[self.current_index]
        if not self.is_valid_working_tif(image_file.working_tif_path):
            # Never develop again from here: that could loop.
            self.update_status_message(
                "RAW developed, but its TIFF is missing, so the image editor "
                "was not opened."
            )
            return True
        confirm_unsaved = bool(pending.get("confirm_unsaved"))
        if (
            not confirm_unsaved
            and self._get_current_preview_session_provenance()
            != pending.get("edit_revision")
        ):
            confirm_unsaved = True
        self._edit_in_image_editor(confirm_unsaved=confirm_unsaved)
        return True

    def _open_result_in_image_editor(self, path: Path, jpg_path: Path) -> str:
        """Open a file FastStack just made. Returns "" or what went wrong.

        jpg_path is the photo list's JPG of it. As after P it counts as edited,
        and when the editor saves over it, FastStack reloads it, keeps the
        original as a backup and puts back EXIF the editor dropped.
        """
        editor = self._resolve_image_editor_path()
        if not editor:
            return "No image editor found: set the Image Editor path in Settings."
        is_valid, error_msg = validate_executable_path(
            editor, app_type="image_editor", allow_custom_paths=True
        )
        if not is_valid:
            return f"Image editor validation failed: {error_msg}"
        try:
            arguments = parse_external_arguments(config.get("photoshop", "args") or "")
        except ValueError as exc:
            log.error("Invalid image editor args format: %s", exc)
            return "Invalid image editor arguments configured."
        folder_is_open = self._key(jpg_path.parent) == self._key(self.image_dir)
        sidecar = (
            self.sidecar if folder_is_open else SidecarManager(jpg_path.parent, None)
        )
        metadata_before = self._capture_metadata_snapshot(sidecar, jpg_path)
        baseline = self._file_state_fingerprint(jpg_path)
        original = editor_originals.hold(jpg_path)
        if original is None:
            return "It could not be backed up, so the image editor was not opened."
        try:
            launch_with_relayed_output(
                [editor, *arguments, str(path)],
                name=Path(editor).stem,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.exception("Error launching image editor")
            editor_originals.drop(original)
            return f"Failed to open the image editor: {exc}"
        self._track_photoshop_handoff(
            jpg_path,
            original=original,
            metadata_path=jpg_path,
            metadata_before=metadata_before,
            baseline_fingerprint=baseline,
        )
        self._track_exif_restore(jpg_path, path)
        self._mark_handed_to_image_editor(sidecar, jpg_path)
        if folder_is_open:
            self._queue_sidecar_write()
            self._metadata_cache_index = (-1, -1)
            self.dataChanged.emit()
            self.sync_ui_state()
        elif not self._persist_sidecar(sidecar, notify=False):
            return (
                "Opened in the image editor, but it could not be marked as edited "
                f"in {jpg_path.parent.name}."
            )
        return ""

    @staticmethod
    def _mark_handed_to_image_editor(sidecar: SidecarManager, photo: Path) -> None:
        meta = sidecar.get_metadata(photo)
        meta.edited = True
        meta.edited_date = datetime.now().strftime("%Y-%m-%d")
        meta.raw_developed = False

    def _edit_in_image_editor(self, *, confirm_unsaved: bool) -> None:
        if not self.image_files:
            self.update_status_message("No image to edit.")
            return

        current_image_path = self.image_files[self.current_index].path
        if self._block_if_saving(current_image_path):
            return

        # Prefer RAW file if it exists, otherwise use JPG
        image_file = self.image_files[self.current_index]
        jpg_path = image_file.path
        if jpg_path.suffix.lower() in RAW_EXTENSIONS:
            # RAW-only entries have no JPEG path in the index yet. Photoshop's
            # handoff target (also copied to the clipboard) is the same-stem
            # JPEG that will replace the RAW-only entry after the watcher scan.
            jpg_path = jpg_path.with_suffix(".jpg")

        # Handle backup images: strip -backup, -backup2, -backup-1, etc. to find original RAW
        original_stem = jpg_path.stem
        # Remove -backup with optional digits or -backup-digits (handles both formats)
        original_stem = re.sub(
            r"-backup(-?\d+)?$", "", original_stem, flags=re.IGNORECASE
        )

        # Look for RAW file with the original stem
        raw_path = None
        if image_file.raw_pair and image_file.raw_pair.exists():
            # Use the paired RAW if it exists
            raw_path = image_file.raw_pair
        else:
            # Search for RAW file manually by original stem. Cameras usually
            # write upper-case extensions (.ORF, .CR2), which a case-sensitive
            # filesystem will not match against the lower-case table.
            for ext in RAW_EXTENSIONS:
                for candidate_ext in dict.fromkeys((ext, ext.upper())):
                    potential_raw = jpg_path.parent / f"{original_stem}{candidate_ext}"
                    if potential_raw.exists():
                        raw_path = potential_raw
                        break
                if raw_path is not None:
                    break

        stacked_tiff = stacked_tiff_for(jpg_path)
        if raw_path and raw_path.exists():
            current_image_path = raw_path
            log.info("Using RAW file for image editor: %s", raw_path)
        elif stacked_tiff is not None:
            # A RAW stack made with Shift+Enter: the JPG is only its preview.
            current_image_path = stacked_tiff
            log.info("Using stacked TIFF for image editor: %s", stacked_tiff)
        else:
            current_image_path = jpg_path
            log.info(
                "Using JPG file for image editor (no RAW found): %s", current_image_path
            )

        photoshop_exe = self._resolve_image_editor_path()
        photoshop_args = config.get("photoshop", "args")
        if not photoshop_exe:
            self.update_status_message(
                "No image editor found. Set the Image Editor path in Settings."
            )
            log.error("No image editor configured or detected")
            return

        # GIMP has no native camera-RAW support (it only redirects to a RAW
        # developer plug-in when one is installed), so hand it the JPG. Keep the
        # RAW for RAW-only entries, whose same-stem JPG does not exist yet.
        editor_name = Path(photoshop_exe).name.lower()
        is_gimp = editor_name.startswith("gimp") or editor_name.startswith("org.gimp.")
        if (
            is_gimp
            and current_image_path not in (jpg_path, stacked_tiff)
            and jpg_path.is_file()
        ):
            current_image_path = jpg_path
            log.info("Using JPG file for GIMP: %s", current_image_path)

        # PhotoCraft cannot decode some raws yet and opens the camera's small
        # 8-bit embedded preview instead, so hand it the 16-bit TIFF that
        # RawTherapee develops, developing it first when there is none.
        develop_first = False
        if (
            is_photocraft_editor(photoshop_exe)
            and current_image_path != jpg_path
            and current_image_path.suffix.lower() in PHOTOCRAFT_UNDECODED_RAWS
            and image_file.has_raw
        ):
            if self.is_valid_working_tif(image_file.working_tif_path):
                current_image_path = image_file.working_tif_path
                log.info("Using developed TIFF for PhotoCraft: %s", current_image_path)
            else:
                develop_first = True

        # Validate executable path securely
        is_valid, error_msg = validate_executable_path(
            photoshop_exe, app_type="image_editor", allow_custom_paths=True
        )

        if not is_valid:
            self.update_status_message(f"Image editor validation failed: {error_msg}")
            log.error("Image editor executable validation failed: %s", error_msg)
            return

        # Validate that the file path exists and is a file
        if not current_image_path.exists() or not current_image_path.is_file():
            self.update_status_message(
                f"Image file not found: {current_image_path.name}"
            )
            log.error("Image file not found or not a file: %s", current_image_path)
            return

        if confirm_unsaved and self._prompt_before_image_editor_handoff(
            image_file.path,
            jpg_path,
            image_file.working_tif_path if develop_first else current_image_path,
        ):
            return

        if develop_first:
            self._develop_raw_then_open_image_editor(image_file, confirm_unsaved)
            return

        # The editor saves over the JPG: copy it first, so the original
        # survives and Ctrl+Z can restore it. The copy waits in FastStack's
        # data folder and becomes name-backup.jpg once the editor has saved.
        new_original: Optional[editor_originals.HeldOriginal] = None
        original: Optional[editor_originals.HeldOriginal] = None
        metadata_before: Optional[dict] = None
        # The revision the editor is allowed to replace, sampled before the
        # copy is made: the copy must hold it, and the editor's save is
        # told apart from it (see the check before the launch).
        baseline = self._file_state_fingerprint(jpg_path)
        if jpg_path.is_file():
            pending = self._pending_handoff(jpg_path)
            if pending is not None:
                original = pending.original
                metadata_before = pending.metadata_before
            else:
                metadata_before = self._capture_metadata_snapshot(
                    self.sidecar, image_file.path
                )
                original = editor_originals.find(jpg_path)
                if original is None:
                    original = new_original = editor_originals.hold(jpg_path)
                if original is None:
                    self.update_status_message(
                        f"Could not back up {jpg_path.name}, so the image "
                        "editor was not opened."
                    )
                    return
                log.info("Copied %s to %s before the image editor", jpg_path, original.copy)

        def remove_unused_copy() -> None:
            if new_original is not None:
                editor_originals.drop(new_original)

        try:
            # Build command list safely
            command = [photoshop_exe]

            # Parse additional args safely using shlex (handles quotes and escapes properly)
            if photoshop_args:
                try:
                    parsed_args = parse_external_arguments(photoshop_args)
                    command.extend(parsed_args)
                except ValueError as e:
                    log.error("Invalid image editor args format: %s", e)
                    self.update_status_message(
                        "Invalid image editor arguments configured"
                    )
                    remove_unused_copy()
                    return

            # Add the file path as the last argument
            # Convert to string but keep it as a list element (not shell-interpolated)
            command.append(str(current_image_path.resolve()))

            # Something else (an editor already open, another FastStack)
            # replaced the JPG while the copy was made: the copy is not
            # the revision the editor would replace, so do not hand it over.
            if self._file_state_fingerprint(jpg_path) != baseline:
                remove_unused_copy()
                self.update_status_message(
                    f"{jpg_path.name} changed while it was being backed up; "
                    "press P again."
                )
                return
            # SECURITY: launch_with_relayed_output never uses a shell (user
            # input stays a plain argv). The editor's output is relayed as
            # "[<editor>]" lines and it keeps running if FastStack exits first.
            launch_with_relayed_output(
                command,
                name=Path(photoshop_exe).stem,
                stdin=subprocess.DEVNULL,
                close_fds=True,  # Close unused file descriptors
            )

            # Photoshop owns the image after handoff. Do not queue a competing
            # FastStack save; retire dirty in-memory edits so navigation or app
            # shutdown cannot write them over Photoshop's later JPEG output.
            self._track_photoshop_handoff(
                jpg_path,
                original=original,
                metadata_path=image_file.path if original else None,
                metadata_before=metadata_before,
                baseline_fingerprint=baseline,
            )
            self._track_exif_restore(jpg_path, current_image_path)
            retired_pending_saves = self._retire_pending_saves_for_photoshop(
                image_file.path,
                jpg_path,
            )
            discarded_live_edits = self._discard_current_live_edits_for_photoshop()
            discarded_faststack_edits = retired_pending_saves or discarded_live_edits

            jpg_clipboard_path = str(jpg_path)
            QApplication.clipboard().setText(jpg_clipboard_path)
            log.info(
                "Copied JPG path to clipboard after image editor launch: %s",
                jpg_clipboard_path,
            )

            # Mark as edited on successful launch
            self._mark_handed_to_image_editor(self.sidecar, image_file.path)
            metadata_saved = self._persist_sidecar()
            self._metadata_cache_index = (-1, -1)
            self.dataChanged.emit()
            self.sync_ui_state()

            if discarded_faststack_edits:
                status = (
                    f"Opened {current_image_path.name} in image editor. "
                    "Discarded unsaved FastStack edits. Copied JPG path."
                )
            else:
                status = f"Opened {current_image_path.name} in image editor. Copied JPG path."
            if metadata_saved:
                self.update_status_message(status)
            log.info("Launched image editor with: %s", command)
        except FileNotFoundError as e:
            self.update_status_message(f"Image editor executable not found: {e}")
            log.exception("Image editor executable not found")
            remove_unused_copy()
            # Don't mark as edited if launch failed
            return
        except (OSError, subprocess.SubprocessError) as e:
            self.update_status_message(f"Failed to open in image editor: {e}")
            log.exception("Error launching image editor")
            remove_unused_copy()
            # Don't mark as edited if launch failed
            return
