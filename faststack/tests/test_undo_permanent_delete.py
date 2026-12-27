"""Undo pressed while the permanent-delete fallback is running."""

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

from faststack import app as app_module
from faststack.io.sidecar import SidecarManager
from faststack.models import ImageFile

REAL_PERMANENT_DELETE = app_module.permanently_delete_image_files


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    # AppController needs a GUI application; this file may run on its own.
    return QApplication.instance() or QApplication([])


@pytest.fixture
def permanent_job(app_controller):
    """a.jpg reached the recycle bin; b, c and d wait for permanent deletion."""
    controller = app_controller
    controller._delete_executor = MagicMock()
    paths = [controller.image_dir / f"{name}.jpg" for name in "abcde"]
    for path in paths:
        path.write_bytes(path.stem.encode() * 10)
    controller.image_files = [ImageFile(path) for path in paths]
    controller._all_images = list(controller.image_files)
    controller._rebuild_path_to_index()
    controller.batches = [[0, 3]]
    controller.current_index = 1

    real_move = controller._move_to_recycle

    def move(src, *args, **kwargs):
        return real_move(src, *args, **kwargs) if src.stem == "a" else None

    controller._delete_indices([0, 1, 2, 3], "batch")
    with patch.object(app_module.AppController, "_move_to_recycle", side_effect=move):
        result = _run_submitted(controller)
    with patch.object(app_module, "confirm_batch_permanent_delete", return_value=True):
        controller._on_delete_finished(result)
    assert not paths[0].exists()
    return controller, paths


def _run_submitted(controller):
    """Run the newest job the way the delete executor's worker would."""
    _wrapper, _label, worker, *args = controller._delete_executor.submit.call_args.args
    return worker(*args)


def _last_status(controller):
    return controller.update_status_message.call_args.args[0]


def _shown(controller):
    return [image.path.stem for image in controller.image_files]


def test_undo_before_the_first_file_keeps_every_photo(permanent_job):
    controller, paths = permanent_job

    controller.undo_delete()
    controller._on_delete_finished(_run_submitted(controller))

    assert [p.read_bytes() for p in paths] == [p.stem.encode() * 10 for p in paths]
    assert _shown(controller) == ["a", "b", "c", "d", "e"]
    assert controller.batches == [[0, 3]]
    assert controller.undo_history == []
    assert controller.delete_history == []
    assert _last_status(controller) == "Deletion cancelled (files restored)"


def test_undo_midway_stops_the_rest_and_says_what_is_gone(permanent_job):
    controller, paths = permanent_job
    deleted = []

    def delete_then_undo(image, identities=None):
        ok = REAL_PERMANENT_DELETE(image, identities)
        deleted.append(image.path.stem)
        if len(deleted) == 1:
            controller.undo_delete()
            assert "restoring view" not in _last_status(controller)
        return ok

    with patch.object(
        app_module, "permanently_delete_image_files", side_effect=delete_then_undo
    ):
        result = _run_submitted(controller)
    controller._on_delete_finished(result)

    assert len(deleted) == 1, "undo did not stop the permanent delete"
    gone = deleted[0]
    kept = [name for name in "abcde" if name != gone]
    assert [p.stem for p in paths if p.exists()] == kept
    assert _shown(controller) == kept
    assert controller.batches == [[0, 2]]
    message = _last_status(controller)
    assert "3 restored" in message
    assert "1 already permanently deleted" in message


def test_a_recycled_photo_that_cannot_be_put_back_stays_undoable(permanent_job):
    controller, paths = permanent_job
    record = controller.delete_history[0]

    controller.undo_delete()
    controller.undo_history.append(("save_edit", "later", float("inf")))
    with patch.object(app_module.shutil, "move", side_effect=OSError("busy")):
        controller._on_delete_finished(_run_submitted(controller))

    assert [entry[:2] for entry in controller.undo_history] == [
        ("delete", record),
        ("save_edit", "later"),
    ]
    assert controller.delete_history == [record]
    assert _shown(controller) == ["b", "c", "d", "e"]
    assert "1 still in the recycle bin" in _last_status(controller)

    controller.undo_history.pop()
    controller.undo_delete()
    assert paths[0].exists()


def test_permanent_delete_without_undo_keeps_recycled_photos_undoable(permanent_job):
    controller, paths = permanent_job

    controller._on_delete_finished(_run_submitted(controller))

    assert [p.stem for p in paths if p.exists()] == ["e"]
    assert [entry[0] for entry in controller.undo_history] == ["delete"]
    controller.undo_delete()
    assert paths[0].exists()


def test_a_raw_that_cannot_be_put_back_stays_undoable(permanent_job):
    controller, paths = permanent_job
    raw = paths[0].with_suffix(".orf")
    recycled_jpg = controller.delete_history[0][0][1]
    recycled_raw = recycled_jpg.with_suffix(".orf")
    recycled_raw.write_bytes(b"raw")
    record = ((paths[0], recycled_jpg), (raw, recycled_raw))
    controller.delete_history[:] = [record]
    job = next(iter(controller._pending_delete_jobs.values()))
    job.completed_undo_actions = [("delete", record, job.timestamp)]
    real_move = app_module.shutil.move

    def move(src, dst):
        if str(src).endswith(".orf"):
            raise OSError("busy")
        return real_move(src, dst)

    controller.undo_delete()
    with patch.object(app_module.shutil, "move", side_effect=move):
        controller._on_delete_finished(_run_submitted(controller))
        assert paths[0].exists() and not raw.exists()
        assert "3 restored, 1 still in the recycle bin" in _last_status(controller)
        controller.undo_delete()  # still busy: the entry has to survive this
    assert [entry[:2] for entry in controller.undo_history] == [("delete", record)]

    controller.undo_delete()
    assert raw.read_bytes() == b"raw"
    assert paths[0].exists()
    assert controller.undo_history == []


def test_groups_cleared_while_the_delete_stops_stay_cleared(permanent_job):
    controller, _paths = permanent_job
    job = next(iter(controller._pending_delete_jobs.values()))
    job.ui_state.saved_stack_paths = [[_paths[1], _paths[2]]]

    controller.undo_delete()
    controller.clear_all_batches()
    controller.clear_all_stacks()
    controller._on_delete_finished(_run_submitted(controller))

    assert _shown(controller) == ["a", "b", "c", "d", "e"]
    assert controller.batches == []
    assert controller.stacks == []


def test_undoing_the_clear_brings_the_groups_back_for_every_photo(permanent_job):
    controller, paths = permanent_job
    controller.sidecar = SidecarManager(controller.image_dir, None)
    job = next(iter(controller._pending_delete_jobs.values()))
    job.ui_state.saved_stack_paths = [[paths[1], paths[2]]]
    controller.batches = [[0, 0]]  # e, the only photo left in the list
    controller._finalize_batch_state()
    controller.stacks = [[0, 0]]
    controller._persist_stack_state()

    controller.clear_all_batches()
    controller.clear_all_stacks()
    controller.undo_delete()
    controller.undo_delete()
    assert controller.batches == controller.stacks == [[0, 0]]
    controller.undo_delete()
    controller._on_delete_finished(_run_submitted(controller))

    assert _shown(controller) == ["a", "b", "c", "d", "e"]
    assert controller.batches == [[0, 4]]
    assert controller.stacks == [[1, 2], [4, 4]]


def test_undoing_the_clear_after_the_delete_stopped(permanent_job):
    controller, paths = permanent_job
    controller.sidecar = SidecarManager(controller.image_dir, None)
    job = next(iter(controller._pending_delete_jobs.values()))
    job.ui_state.saved_stack_paths = [[paths[1], paths[2]]]
    controller.batches = [[0, 0]]
    controller._finalize_batch_state()
    controller.stacks = [[0, 0]]
    controller._persist_stack_state()

    controller.undo_delete()
    controller.clear_all_batches()
    controller.clear_all_stacks()
    controller._on_delete_finished(_run_submitted(controller))
    assert controller.batches == controller.stacks == []

    controller.undo_delete()
    controller.undo_delete()
    assert controller.batches == [[0, 4]]
    assert controller.stacks == [[1, 2], [4, 4]]


def test_returned_photos_rejoin_many_groups_quickly(app_controller):
    names = [[Path(f"/p/{g}_{i}.jpg") for i in range(3)] for g in range(1500)]
    returned = {app_controller._key(path) for group in names for path in group[1:]}
    start = time.perf_counter()
    groups = app_controller._groups_with_returned([g[:1] for g in names], names, returned)
    assert time.perf_counter() - start < 10  # it took a minute
    assert sorted(map(sorted, groups)) == sorted(names)


def test_groups_changed_while_the_delete_runs_stay_changed(permanent_job):
    controller, _paths = permanent_job
    controller.undo_delete()
    controller.batches = [[0, 0]]
    controller._finalize_batch_state()
    controller.stacks = [[0, 0]]
    controller._persist_stack_state()

    controller._on_delete_finished(_run_submitted(controller))

    assert controller.batches == [[0, 4]]
    assert controller.stacks == [[4, 4]]
