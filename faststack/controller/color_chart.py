"""White balance from a colour chart (ColorChecker) in the photo.

"Chart" in the compact editor's COLOR section looks for the chart in the photo
on screen (faststack/imaging/color_chart.py) and sets Temp and Tint from its
greys. It leaves some of the light's blue in (light_to_keep). The camera's tone
curve, measured from the same greys, is kept for later photos from that camera
and picture mode.

Actions > Apply Color Chart to Batch corrects other photos taken in the same
light. They need not have the same Temp and Tint: on auto white balance the
camera balances every photo differently, which is allowed for where the
camera noted what it did (faststack/imaging/camera_notes.py).

Actions > Rebuild Batch From RAW presses W on every photo of the batch. W
uses the chart on photos it was applied to (raw_white_balance.py).

Mixed into AppController (faststack/app.py); every method runs on the
controller instance.
"""

import logging
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PySide6.QtCore import Qt, Slot

from faststack.config import config
from faststack.imaging import camera_curves
from faststack.imaging.camera_notes import (
    CameraNotes,
    neutral_under,
    read_camera_notes,
)
from faststack.imaging.color_chart import (
    SEARCH_LONG_EDGE,
    chart_neutral,
    find_chart,
    fit_curve,
    light_to_keep,
    read_greys,
)
from faststack.imaging.editor import _NOT_PIXEL_KEYS, NO_COLOR_CHART
from faststack.imaging.optional_deps import get_cv2
from faststack.imaging.wb_curve import Knots
from faststack.imaging.wb_pick import balance_for_neutral
from faststack.io.indexer import JPG_EXTENSIONS, RAW_EXTENSIONS

log = logging.getLogger(__name__)

# Undo action type of a photo corrected by Apply Color Chart to Batch.
COLOR_CHART_ACTION = "color_chart"

_MESSAGE_MS = 9000
_NOT_FOUND = (
    "No color chart found. All 24 patches must be visible and in focus; "
    "a chart that is small in the photo may be missed"
)
# Rebuild Batch From RAW: photos developed at the same time. RawTherapee uses
# every core for a third of the time; each photo takes about 2 GB.
_REBUILD_AT_ONCE = 2


@dataclass(frozen=True)
class ChartReading:
    """What a photo of the chart says about its light and its camera."""

    photo: Path
    notes: CameraNotes
    # A grey's colour in the photo's scene light, green = 1.
    neutral: tuple
    # The curve that light was read through; None in RAW mode.
    curve: Optional[Knots]
    curve_measured: bool


@dataclass
class _ChartSearch:
    """One run of the search, matched to the editor session it is for."""

    token: int
    session_id: Optional[str]
    image: Any  # the editor's pixels, which W can replace within a session
    photo: Path
    reading: Optional[ChartReading] = None
    error: str = ""


@dataclass
class _RawRebuild:
    """A running Rebuild Batch From RAW."""

    waiting: deque
    total: int
    directory_key: Optional[str]
    running: set
    done: int = 0
    failed: int = 0
    skipped: int = 0
    stopped: bool = False


def read_chart(editor, photo: Path, notes: CameraNotes) -> Optional[ChartReading]:
    """Find the chart in the editor's unedited photo and read it."""
    cv2 = get_cv2()
    with editor._lock:
        image = editor.original_image
        is_scene = editor._scene_look is not None
        photo_curve = editor.photo_curve
    if image is None or cv2 is None:
        return None
    rgb = np.asarray(image if image.mode == "RGB" else image.convert("RGB"))
    scale = min(1.0, SEARCH_LONG_EDGE / max(rgb.shape[:2]))
    small = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    location = find_chart(small)
    if location is None:
        return None
    greys = read_greys(location, editor.read_base_disc)
    measured = None if is_scene else fit_curve(greys)
    curve = None if is_scene else (measured or photo_curve)
    neutral = chart_neutral(greys, curve)
    if neutral is None:
        return None
    log.info(
        "Color chart in %s: match %.3f, neutral %s, curve %s",
        photo.name,
        location.score,
        np.round(neutral, 4).tolist(),
        measured or "not measured",
    )
    return ChartReading(photo, notes, neutral, curve, measured is not None)


def chart_strength() -> float:
    """How much of the light's blue or yellow a chart takes out (0 to 1)."""
    value = config.getfloat("awb", "chart_strength", 0.3)
    return min(1.0, max(0.0, value)) if np.isfinite(value) else 0.3


def balance_for_chart(chart: ChartReading, neutral) -> tuple:
    """(Temp, Tint, whether they hit their limits) for a photo in which the
    chart's light reads ``neutral``. What stays of that light is taken from
    the chart photo, so photos the camera balanced differently end up alike."""
    kept = light_to_keep(chart.neutral, chart_strength())
    return balance_for_neutral(*(n / k for n, k in zip(neutral, kept)))


class ColorChartMixin:
    # The chart read last, for Apply Color Chart to Batch.
    _active_chart: Optional[ChartReading] = None
    _raw_rebuild: Optional[_RawRebuild] = None
    # (editor session, photo, chart, time) of a chart that Auto took off.
    _removed_color_chart: Optional[tuple[Optional[str], Path, str, float]] = None

    def _init_color_chart(self) -> None:
        from faststack.util.executors import create_daemon_threadpool_executor

        self._color_chart_executor = create_daemon_threadpool_executor(
            max_workers=1, thread_name_prefix="ColorChart"
        )
        self._color_chart_token = 0
        self._colorChartReady.connect(
            self._on_color_chart_ready, Qt.ConnectionType.QueuedConnection
        )

    def _shutdown_color_chart(self) -> None:
        self._raw_rebuild = None
        executor = getattr(self, "_color_chart_executor", None)
        if executor is not None:
            self._safe_shutdown_executor(executor, "color chart", wait=False)

    # -- The chart on screen ---------------------------------------------------

    @Slot()
    def use_color_chart(self) -> None:
        """Find the chart in the current photo and set white balance from it."""
        if getattr(self, "_shutting_down", False) or not self.image_files:
            return
        if self._block_auto_adjust_during_crop():
            return
        if self._is_grid_view_active:
            self.update_status_message("Open the photo of the color chart first")
            return
        self.cancel_white_balance_pick()
        if self._ensure_active_image_loaded_for_auto_adjust() is None:
            return
        editor = self.image_editor
        photo = Path(self.image_files[self.current_index].path)
        self._color_chart_token += 1
        search = _ChartSearch(
            self._color_chart_token, editor.session_id, editor.original_image, photo
        )
        notes = read_camera_notes(editor.original_image.getexif())
        self.update_status_message("Looking for the color chart...", timeout=_MESSAGE_MS)

        def work() -> _ChartSearch:
            search.reading = read_chart(editor, photo, notes)
            return search

        def finished(future) -> None:
            if future.cancelled():
                return
            error = future.exception()
            if error is not None:
                log.error("Color chart search failed", exc_info=error)
                search.error = str(error) or error.__class__.__name__
            try:
                self._colorChartReady.emit(search)
            except RuntimeError:
                pass  # Qt objects already destroyed during shutdown.

        self._color_chart_executor.submit(work).add_done_callback(finished)

    @Slot(object)
    def _on_color_chart_ready(self, search: _ChartSearch) -> None:
        if getattr(self, "_shutting_down", False):
            return
        if search.token != self._color_chart_token:
            return  # pressed again meanwhile
        reading = search.reading
        if (
            self.image_editor.session_id != search.session_id
            or self.image_editor.original_image is not search.image
        ):
            # The photo was left, or its pixels replaced.
            self.update_status_message(
                f"{search.photo.name} was closed or replaced before its color "
                "chart was read"
            )
            return
        if search.error:
            self.update_status_message(
                f"Color chart search failed: {search.error}", timeout=_MESSAGE_MS
            )
            return
        if reading is None:
            self.update_status_message(_NOT_FOUND, timeout=_MESSAGE_MS)
            return
        if self.ui_state.isCropping:
            self.update_status_message("Apply or cancel the crop, then try again")
            return

        self._active_chart = reading
        self.ui_state.colorChartChanged.emit()
        by, mg, clamped = balance_for_chart(reading, reading.neutral)
        self._apply_measured_white_balance(
            by,
            mg,
            "white balance read from a color chart",
            curve=reading.curve,
            chart=self._chart_tag(reading.photo),
        )
        message = f"Color chart: Temp {by * 100:+.0f}, Tint {mg * 100:+.0f}"
        if clamped:
            message += " (the cast is stronger than the sliders reach)"
        if self._remember_chart_curve(reading):
            message += f". Tone curve measured for {reading.notes.curve_key}"
        message += ". Photos in the same light: Actions > Apply Color Chart to Batch"
        self.update_status_message(message, timeout=_MESSAGE_MS)

    def _remember_chart_curve(self, reading: ChartReading) -> bool:
        """Keep the measured curve, unless the JPG is not as the camera made it."""
        if not reading.curve_measured or reading.notes.developed:
            return False
        meta = self.sidecar.get_metadata(reading.photo, create=False)
        editor = self.image_editor
        source, shown = editor.source_filepath, editor.current_filepath
        if getattr(meta, "edited", False) and source and shown:
            if self._key(source) == self._key(shown):
                return False  # an edited JPG without the original behind it
        return camera_curves.remember_curve(
            reading.notes.curve_key, reading.curve, reading.photo.name
        )

    # -- Naming the chart photo in recipes ---------------------------------------

    def _chart_tag(self, photo: Path) -> str:
        """How a photo in this folder's recipes refers to the chart photo."""
        try:
            if self._key(photo.parent) == self._key(self.image_dir):
                return photo.name
        except (OSError, TypeError, ValueError):
            pass
        return str(photo)

    def _chart_raw_path(self, tag: str) -> Optional[Path]:
        """The RAW of the chart photo a tag names, if it is there."""
        photo = Path(tag)
        if not photo.is_absolute():
            photo = Path(self.image_dir) / photo
        index = self._visible_index_for_path(photo)
        if index is not None:
            listed = self.image_files[index]
        else:  # perhaps hidden by a filter
            key = self._key(photo)
            listed = next(
                (image for image in self._all_images if self._key(image.path) == key),
                None,
            )
        if listed is not None and listed.raw_path is not None:
            raw = Path(listed.raw_path)
            return raw if raw.is_file() else None
        if photo.suffix.lower() in RAW_EXTENSIONS:
            return photo if photo.is_file() else None
        # Another folder.
        for suffix in sorted(RAW_EXTENSIONS):
            for spelling in (suffix.upper(), suffix):
                raw = photo.with_suffix(spelling)
                if raw.is_file():
                    return raw
        return None

    def _chart_tag_of(self, photo: Path) -> str:
        """The chart whose white balance the photo has, or ""."""

        if self._current_image_path_key() == self._key(
            photo
        ) and self._raw_awb_editor_holds(photo):
            edits = self.image_editor.current_edits
        else:
            state = self._get_sidecar_edit_state(photo)
            edits = state.get("edits") if state else None
        tag = edits.get("white_balance_chart") if isinstance(edits, dict) else None
        if tag:
            return "" if tag == NO_COLOR_CHART else str(tag)
        # The recipe says nothing: W may have developed the JPG for a chart.
        meta = self.sidecar.get_metadata(photo, create=False)
        tag = getattr(meta, "color_chart", None)
        return tag if isinstance(tag, str) and tag != NO_COLOR_CHART else ""

    def _remove_color_chart(self, kick_preview: bool) -> Optional[str]:
        """Auto found nothing to correct: take a chart's white balance off the
        photo in the editor. Returns the message, or None if it has no chart."""
        if not self.image_files:
            return None
        photo = self.image_files[self.current_index].path
        if not self._raw_awb_editor_holds(photo) or not self._chart_tag_of(photo):
            return None
        self.image_editor.set_white_balance(0.0, 0.0)
        self.ui_state.white_balance_by = 0.0
        self.ui_state.white_balance_mg = 0.0
        meta = self.sidecar.get_metadata(photo, create=False)
        if meta is not None and meta.color_chart:
            # A recipe without edits is not saved, so it is noted here that W
            # is to develop this JPG without the chart.
            if meta.color_chart != NO_COLOR_CHART:
                session = self.image_editor.session_id
                self._removed_color_chart = (
                    session,
                    photo,
                    meta.color_chart,
                    time.time(),
                )
            meta.color_chart = NO_COLOR_CHART
            self._queue_sidecar_write()
        if kick_preview:
            self._kick_preview_worker()
        message = "AWB: no correction needed; the color chart is no longer used"
        self.update_status_message(message)
        return message

    def _restore_removed_color_chart(self) -> bool:
        """The edits were reset or discarded, and Auto's removal with them."""
        removed, self._removed_color_chart = self._removed_color_chart, None
        if removed is None or removed[0] != self.image_editor.session_id:
            return False
        _session, photo, tag, _when = removed
        meta = self.sidecar.get_metadata(photo, create=False)
        # W may have developed the JPG without the chart since.
        if meta is None or meta.color_chart != NO_COLOR_CHART:
            return False
        meta.color_chart = tag
        self._queue_sidecar_write()
        return True

    def _undo_color_chart_removal(self) -> bool:
        """Ctrl+Z when Auto taking a chart off is the last thing done and the
        photo has no unsaved edits, so there is nothing else to revert."""
        removed = self._removed_color_chart
        if (
            removed is None
            or self._current_image_path_key() != self._key(removed[1])
            or (self.undo_history and self.undo_history[-1][2] > removed[3])
            or self._current_live_session_has_meaningful_edits()  # being saved
            or not self._restore_removed_color_chart()
        ):
            return False
        self.image_editor.set_edit_param("white_balance_chart", "")
        self.update_status_message("The color chart is used again")
        return True

    # -- Apply Color Chart to Batch ------------------------------------------------

    @Slot()
    def apply_color_chart_to_batch(self) -> None:
        """Give every photo of the batch the light of the chart used last."""
        chart = self._active_chart
        if chart is None:
            self.update_status_message(
                "Open the photo of the color chart and use Chart (compact editor, "
                "COLOR) first",
                timeout=_MESSAGE_MS,
            )
            return
        counts = {"same": 0, "other": 0, "developed": 0, "unsure": 0}

        def apply_at(index: int) -> bool:
            return self._edit_batch_photo(
                index,
                COLOR_CHART_ACTION,
                lambda: self._balance_batch_photo(chart, counts),
            )

        def remarks() -> str:
            parts = []
            if counts["same"]:
                parts.append(f"{counts['same']} already had it")
            if counts["other"]:
                parts.append(f"{counts['other']} from another camera skipped")
            if counts["developed"]:
                parts.append(f"{counts['developed']} made from RAW skipped (use W)")
            if counts["unsure"]:
                parts.append(
                    f"check {counts['unsure']} taken on auto white balance, which "
                    "this camera's JPGs do not record"
                )
            return ", ".join(parts)

        self._start_batch_edit("Apply color chart", apply_at, remarks)

    def _balance_batch_photo(self, chart: ChartReading, counts: dict) -> bool:
        """Set the current photo's white balance for the chart's light. Its
        other saved edits stay."""
        if self._ensure_active_image_loaded_for_auto_adjust(force_reload=True) is None:
            return False
        editor = self.image_editor
        notes = read_camera_notes(editor.original_image.getexif())
        if notes.developed:
            counts["developed"] += 1
            return False
        if notes.model != chart.notes.model:
            counts["other"] += 1
            return False
        neutral = neutral_under(chart.neutral, chart.notes.balance, notes.balance)
        if neutral is None:
            neutral = chart.neutral
            if notes.auto_white_balance or chart.notes.auto_white_balance:
                counts["unsure"] += 1
        by, mg, _clamped = balance_for_chart(chart, neutral)
        if not editor.set_white_balance(by, mg, chart=self._chart_tag(chart.photo)):
            counts["same"] += 1
            return False
        return True

    # -- Rebuild Batch From RAW --------------------------------------------------

    def _raw_rebuild_plan(self) -> tuple[list[Path], int]:
        """(the batch's JPGs that have a RAW, how many of the batch do not)."""
        photos, without = [], 0
        for index in sorted(self._get_batch_indices()):
            if not 0 <= index < len(self.image_files):
                continue
            image_file = self.image_files[index]
            path, raw = Path(image_file.path), image_file.raw_path
            if (
                raw is None
                or path.suffix.lower() not in JPG_EXTENSIONS
                or self._key(raw) == self._key(path)
                or not Path(raw).is_file()
            ):
                without += 1
            else:
                photos.append(path)
        return photos, without

    @Slot(result=str)
    def raw_rebuild_question(self) -> str:
        """The question to confirm before rebuild_batch_from_raw; "" when there
        is nothing to ask (a running rebuild is then stopped, or the status
        bar says why)."""
        if self._raw_rebuild is not None:
            self._stop_raw_rebuild()
            return ""
        photos, without = self._raw_rebuild_plan()
        if not photos:
            self.update_status_message(
                "No photo in the batch has both a JPG and a RAW."
                if without
                else "No images in batch."
            )
            return ""

        def photo_count(n: int) -> str:
            return f"{n} photo" if n == 1 else f"{n} photos"

        with_chart = sum(1 for photo in photos if self._chart_tag_of(photo))
        edited = sum(1 for photo in photos if self._loses_edits_to_rebuild(photo))
        lines = [f"Replace {photo_count(len(photos))} with new JPGs made from the RAWs?"]
        if with_chart == len(photos):
            lines.append("White balance comes from the color chart.")
        elif with_chart:
            lines.append(
                f"White balance comes from the color chart for {with_chart} and is "
                f"automatic for the other {len(photos) - with_chart}."
            )
        else:
            lines.append("White balance is automatic: no color chart was applied.")
        if edited:
            lines.append(
                f"{photo_count(edited)} {'has' if edited == 1 else 'have'} edits or "
                "crops, which the new JPGs will not have."
            )
        if without:
            lines.append(f"{photo_count(without)} without a RAW will be left alone.")
        lines.append("Each old JPG is kept as a backup, and Ctrl+Z restores one at a time.")
        return "\n\n".join(lines)

    def _loses_edits_to_rebuild(self, photo: Path) -> bool:
        """Whether the photo has edits, saved or not, other than a white balance
        that a chart sets again."""
        ignored = set(_NOT_PIXEL_KEYS)
        if self._chart_tag_of(photo):
            ignored.update(("white_balance_by", "white_balance_mg"))

        def has_edits(edits: dict) -> bool:
            for key, value in edits.items():
                if key in ignored:
                    continue
                if isinstance(value, (int, float)):
                    if abs(value) > 0.001:
                        return True
                elif value:
                    return True
            return False

        if (
            self._raw_awb_editor_holds(photo)
            and self._raw_awb_current_session_dirty(photo)
            and has_edits(self.image_editor.current_edits)
        ):
            return True
        state = self._get_sidecar_edit_state(photo)
        if state is None:
            meta = self.sidecar.get_metadata(photo, create=False)
            # Edited before recipes were kept, or in another program. A JPG
            # that W made is marked edited too, but holds nothing to lose.
            return meta is not None and meta.edited and not meta.raw_developed
        edits = state.get("edits")
        return has_edits(edits) if isinstance(edits, dict) else True

    @Slot()
    def rebuild_batch_from_raw(self) -> None:
        """W on every photo of the batch that has a RAW, two at a time."""
        if self._raw_rebuild is not None or getattr(self, "_shutting_down", False):
            return
        if self._block_auto_adjust_during_crop():
            return
        photos, without = self._raw_rebuild_plan()
        if not photos or self._block_if_saving(*photos):
            return
        if self._resolve_raw_awb_executable() is None:
            return
        # Edits on the photo on screen are saved first, as W does.
        if not self._flush_current_live_edit_session_for_drag(
            saving_status="Saving edits before rebuilding from RAW..."
        ):
            return
        self._raw_rebuild = _RawRebuild(
            waiting=deque(photos),
            total=len(photos),
            directory_key=self._key(self.image_dir),
            running=set(),
            skipped=without,
        )
        self.ui_state.rawRebuildActiveChanged.emit()
        self._continue_raw_rebuild()

    def _stop_raw_rebuild(self) -> None:
        run = self._raw_rebuild
        if run is None:
            return
        run.stopped = True
        run.waiting.clear()
        self._continue_raw_rebuild()

    def _raw_rebuild_ended_one(self, jpg_key: str, *, ok: bool) -> None:
        """W finished on a photo (called for every W, batch or not)."""
        run = self._raw_rebuild
        if run is None or jpg_key not in run.running:
            return
        run.running.discard(jpg_key)
        if ok:
            run.done += 1
        else:
            run.failed += 1
        self._continue_raw_rebuild()

    def _continue_raw_rebuild(self) -> None:
        """Start the next photos, or finish."""
        run = self._raw_rebuild
        if run is None or getattr(self, "_shutting_down", False):
            return
        if run.directory_key != self._key(self.image_dir):
            run.waiting.clear()  # their undo entries belong to the old folder
        while run.waiting and len(run.running) < _REBUILD_AT_ONCE:
            photo = run.waiting.popleft()
            jpg_key = self._key(photo) or str(photo)
            run.running.add(jpg_key)
            if not self._start_raw_rebuild_of(photo, jpg_key):
                run.running.discard(jpg_key)
                run.failed += 1
        ended = run.done + run.failed
        if run.running:
            self.update_status_message(
                f"Stopping: finishing the {len(run.running)} in progress"
                if run.stopped
                else f"Rebuilding from RAW: {ended} of {run.total} done",
                timeout=600000,
            )
            return
        self._raw_rebuild = None
        self.ui_state.rawRebuildActiveChanged.emit()
        message = f"Rebuilt {run.done} of {run.total} photos from RAW"
        if run.stopped:
            message = f"Stopped. {message}"
        if run.failed:
            message += f"; {run.failed} failed or were being edited (see the log)"
        if run.skipped:
            message += f"; {run.skipped} without a RAW left alone"
        log.info(message)
        self.update_status_message(message, timeout=_MESSAGE_MS)

    def _start_raw_rebuild_of(self, photo: Path, jpg_key: str) -> bool:
        index = self._visible_index_for_path(photo)
        if index is None or self.image_files[index].raw_path is None:
            log.warning("RAW rebuild: %s is no longer in the list", photo)
            return False
        if self._raw_awb_busy(jpg_key) or self._raw_awb_target_busy(photo, jpg_key):
            log.warning("RAW rebuild: %s is being saved or rebuilt already", photo)
            return False
        if self._raw_awb_editor_holds(photo) and self._raw_awb_current_session_dirty(
            photo
        ):
            log.warning("RAW rebuild: %s has unsaved edits; left alone", photo)
            return False
        return self._press_w_on(
            photo, Path(self.image_files[index].raw_path), jpg_key
        )
