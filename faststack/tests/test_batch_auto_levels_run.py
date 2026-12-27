"""Batch auto levels: pending edits survive the start, targets follow their paths."""

import numpy as np
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from faststack.models import ImageFile


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    # AppController needs a GUI application; this file may run on its own.
    return QApplication.instance() or QApplication([])


def _write_flat_jpg(path, low=80, high=170):
    """A low-contrast ramp, so auto levels always has something to stretch."""
    ramp = np.tile(np.linspace(low, high, 96, dtype=np.uint8), (64, 1))
    Image.fromarray(np.dstack([ramp] * 3)).save(path, "JPEG", quality=95)


def _set_images(controller, paths):
    controller.image_files = [ImageFile(path=p) for p in paths]
    controller._all_images = list(controller.image_files)
    controller._rebuild_path_to_index()


@pytest.fixture
def batch_controller(app_controller, monkeypatch):
    controller = app_controller
    controller.ui_state.isCropping = False
    controller.ui_state.isHistogramVisible = False
    controller._kick_preview_worker = lambda **_kw: None
    folder = controller.image_dir
    paths = [folder / f"photo{i}.jpg" for i in range(4)]
    for path in paths:
        _write_flat_jpg(path)
    _set_images(controller, paths)
    controller.current_index = 0
    # Steps are run by hand, so a test can change the folder between them.
    monkeypatch.setattr("faststack.app.QTimer.singleShot", lambda *_a: None)
    return controller, paths


def _run_to_end(controller):
    while hasattr(controller, "_batch_al_pos"):
        controller._batch_auto_levels_step()


def _edit_current(controller):
    assert controller._ensure_active_image_loaded_for_auto_adjust() is not None
    controller.image_editor.set_edit_param("saturation", -1.0)
    assert controller._is_current_live_edit_session_dirty()


def test_starting_a_batch_saves_the_current_photos_edits(batch_controller):
    controller, paths = batch_controller
    Image.new("RGB", (96, 64), (200, 60, 60)).save(paths[0], "JPEG", quality=95)
    controller.batches = [[1, 2]]  # The edited photo is not in the batch.
    _edit_current(controller)

    controller.batch_auto_levels()
    _run_to_end(controller)

    with Image.open(paths[0]) as saved:
        r, g, _b = saved.convert("RGB").getpixel((10, 10))
    assert r - g < 100, "the unsaved edit was lost"  # 140 before the edit
    assert [entry[0] for entry in controller.undo_history][0] == "save_edit"


def test_batch_does_not_start_when_the_edits_cannot_be_saved(batch_controller):
    controller, paths = batch_controller
    before = paths[1].read_bytes()
    controller.batches = [[1, 2]]
    _edit_current(controller)
    controller.image_editor.save_from_snapshot = lambda _snapshot: (
        _ for _ in ()
    ).throw(RuntimeError("disk full"))

    controller.batch_auto_levels()
    _run_to_end(controller)

    assert controller.image_editor.current_edits["saturation"] == -1.0
    assert controller._is_current_live_edit_session_dirty()
    assert paths[1].read_bytes() == before


def test_batch_waits_for_a_photo_that_is_still_saving(batch_controller):
    controller, paths = batch_controller
    controller.batches = [[1, 2]]
    controller._saving_keys[controller._key(paths[2])] = 1

    controller.batch_auto_levels()

    assert not getattr(controller, "_batch_al_total", 0)
    assert "still saving" in controller.update_status_message.call_args.args[0]


def test_batch_levels_its_own_photos_after_the_folder_changes(batch_controller):
    controller, paths = batch_controller
    before = {p: p.read_bytes() for p in paths}
    controller.batches = [[1, 2]]
    controller.batch_auto_levels()
    controller._batch_auto_levels_step()

    # A new file sorts first: every position moves up by one.
    newcomer = controller.image_dir / "added.jpg"
    _write_flat_jpg(newcomer)
    newcomer_bytes = newcomer.read_bytes()
    _set_images(controller, [newcomer, *paths])
    controller.current_index = 1
    _run_to_end(controller)

    assert paths[1].read_bytes() != before[paths[1]]
    assert paths[2].read_bytes() != before[paths[2]], "a batched photo was skipped"
    assert paths[0].read_bytes() == before[paths[0]]
    assert paths[3].read_bytes() == before[paths[3]]
    assert newcomer.read_bytes() == newcomer_bytes
    assert controller.current_index == 1


def test_batch_skips_a_photo_that_disappeared(batch_controller):
    controller, paths = batch_controller
    before = {p: p.read_bytes() for p in paths}
    controller.batches = [[1, 2]]
    controller.batch_auto_levels()

    paths[1].unlink()
    _set_images(controller, [paths[0], paths[2], paths[3]])
    _run_to_end(controller)

    assert not paths[1].exists()
    assert paths[2].read_bytes() != before[paths[2]]
    assert paths[3].read_bytes() == before[paths[3]], "an unbatched photo was levelled"
    message = controller.update_status_message.call_args.args[0]
    assert "1/2 processed" in message
    assert "1 no longer in the list" in message
