"""The P key hands PhotoCraft a developed TIFF for raws it cannot decode."""

import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image
from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtWidgets import QApplication

from faststack.app import AppController
from faststack.config import config
from faststack.controller import image_editor_handoff as handoff
from faststack.models import ImageFile


@pytest.fixture(scope="module")
def qt_app():
    return QCoreApplication.instance() or QApplication([])


def _controller(image: ImageFile, editor: Path):
    controller = AppController.__new__(AppController)
    QObject.__init__(controller)
    controller.image_files = [image]
    controller.current_index = 0
    controller._raw_developing_keys = set()
    controller._raw_develop_lock = threading.Lock()
    controller._raw_development_operations = {}
    controller._shutting_down = False
    controller.status_messages = []
    controller.update_status_message = (
        lambda message, **_kwargs: controller.status_messages.append(message)
    )
    controller._block_if_saving = lambda _path: False
    controller._resolve_image_editor_path = lambda: str(editor)
    controller._prompt_before_image_editor_handoff = MagicMock(return_value=False)
    controller._track_photoshop_handoff = MagicMock()
    controller._track_exif_restore = MagicMock()
    controller._retire_pending_saves_for_photoshop = MagicMock(return_value=False)
    controller._discard_current_live_edits_for_photoshop = MagicMock(return_value=False)
    controller.sidecar = MagicMock()
    controller._persist_sidecar = MagicMock(return_value=True)
    controller.sync_ui_state = MagicMock()
    controller.load_image_for_editing = MagicMock()
    controller._develop_raw_backend = MagicMock(return_value=True)
    controller._get_current_preview_session_provenance = MagicMock(
        return_value=("p1", "session", 1)
    )
    return controller


@pytest.fixture
def launches():
    launched = []
    with (
        patch.object(
            handoff,
            "launch_with_relayed_output",
            side_effect=lambda command, **_kw: launched.append(command),
        ),
        patch.object(handoff, "validate_executable_path", return_value=(True, None)),
        patch.object(handoff, "QApplication"),
        patch.object(config, "get", return_value=None),
    ):
        yield launched


def _photo(tmp_path: Path, raw_ext=".CR3"):
    jpg = tmp_path / "P1.JPG"
    raw = tmp_path / f"P1{raw_ext}"
    jpg.write_bytes(b"jpg")
    raw.write_bytes(b"raw")
    return ImageFile(jpg, raw)


def _editor(tmp_path: Path, name="photocraft"):
    editor = tmp_path / "bin" / name
    editor.parent.mkdir(exist_ok=True)
    editor.write_bytes(b"")
    return editor


def _result(controller, image, success=True):
    return SimpleNamespace(
        develop_key=controller._raw_development_key_for_image(image),
        success=success,
    )


@pytest.mark.parametrize("name", ["photocraft", "photocraft.exe", "PhotoCraft"])
def test_photocraft_editor_names(name):
    assert handoff.is_photocraft_editor(f"/x/{name}")


@pytest.mark.parametrize("name", ["Photoshop.exe", "gimp", "photocraft-cli"])
def test_other_editor_names(name):
    assert not handoff.is_photocraft_editor(f"/x/{name}")


def test_photocraft_gets_existing_working_tif(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    image.working_tif_path.write_bytes(b"tif")
    controller = _controller(image, _editor(tmp_path))

    controller._edit_in_image_editor(confirm_unsaved=True)

    assert launches[-1][-1] == str(image.working_tif_path.resolve())
    controller._develop_raw_backend.assert_not_called()


def test_photocraft_without_tif_develops_then_opens_it(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))

    controller._edit_in_image_editor(confirm_unsaved=True)

    assert launches == []
    controller._develop_raw_backend.assert_called_once()
    assert controller.status_messages[-1].startswith("Developing RAW for")

    image.working_tif_path.write_bytes(b"tif")
    assert controller._continue_image_editor_after_develop(_result(controller, image))
    assert launches[-1][-1] == str(image.working_tif_path.resolve())
    # Handled: the FastStack editor is not opened on top.
    controller.load_image_for_editing.assert_not_called()
    assert controller._image_editor_after_develop is None


def test_develop_finished_handler_routes_to_image_editor(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)
    image.working_tif_path.write_bytes(b"tif")
    key = controller._raw_development_key_for_image(image)
    controller._raw_development_operations[key] = SimpleNamespace(operation_id="op")
    controller._raw_developing_keys.add(key)

    controller._on_develop_finished(
        SimpleNamespace(
            develop_key=key, operation_id="op", success=True, source_path=image.path
        )
    )

    assert launches[-1][-1] == str(image.working_tif_path.resolve())
    controller.load_image_for_editing.assert_not_called()


def test_failed_develop_does_not_open_editor(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)

    handled = controller._continue_image_editor_after_develop(
        _result(controller, image, success=False)
    )

    assert handled is False  # _on_develop_finished reports the failure
    assert launches == []
    assert controller._image_editor_after_develop is None


def test_navigation_during_develop_skips_editor(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    (tmp_path / "other").mkdir()
    other = _photo(tmp_path / "other")
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)
    image.working_tif_path.write_bytes(b"tif")
    controller.image_files = [other]

    assert controller._continue_image_editor_after_develop(_result(controller, image))
    assert launches == []
    assert "current image changed" in controller.status_messages[-1]


def test_navigating_away_and_back_during_develop_skips_editor(
    qt_app, tmp_path, launches
):
    image = _photo(tmp_path)
    (tmp_path / "other").mkdir()
    other = _photo(tmp_path / "other")
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)
    image.working_tif_path.write_bytes(b"tif")
    # What _set_current_index does on the way to B, then back on A.
    controller._cancel_image_editor_after_develop_unless(other.path)
    controller._cancel_image_editor_after_develop_unless(image.path)

    assert not controller._continue_image_editor_after_develop(
        _result(controller, image)
    )
    assert launches == []


def test_list_rebuild_on_same_photo_keeps_handoff(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)
    image.working_tif_path.write_bytes(b"tif")
    # The new -working.tif makes the watcher rebuild the list, which sets the
    # index again, on the same photo.
    controller._cancel_image_editor_after_develop_unless(image.path)

    assert controller._continue_image_editor_after_develop(_result(controller, image))
    assert launches[-1][-1] == str(image.working_tif_path.resolve())


def test_set_current_index_to_another_photo_cancels_handoff(qt_app, tmp_path):
    image = _photo(tmp_path)
    (tmp_path / "other").mkdir()
    other = _photo(tmp_path / "other")
    controller = _controller(image, _editor(tmp_path))
    controller.image_files = [image, other]
    controller._image_editor_after_develop = {"image_key": controller._key(image.path)}
    controller.debug_cache_trace = False
    # Stop right after the cancel: the rest needs a fully built controller.
    controller._abandon_paced_navigation_state = MagicMock()
    controller._flush_current_live_edit_session_for_navigation = MagicMock(
        return_value=False
    )

    controller._set_current_index(0)
    assert controller._image_editor_after_develop is not None
    controller._set_current_index(1)
    assert controller._image_editor_after_develop is None


def test_missing_tif_after_develop_does_not_loop(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=True)

    assert controller._continue_image_editor_after_develop(_result(controller, image))
    assert launches == []
    controller._develop_raw_backend.assert_called_once()


def test_develop_already_running_is_not_taken_over(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    key = controller._raw_development_key_for_image(image)
    controller._raw_developing_keys.add(key)

    controller._edit_in_image_editor(confirm_unsaved=True)

    controller._develop_raw_backend.assert_not_called()
    assert "Press P again" in controller.status_messages[-1]
    # That develop's own completion still loads the FastStack editor.
    image.working_tif_path.write_bytes(b"tif")
    assert not controller._continue_image_editor_after_develop(
        SimpleNamespace(develop_key=key, success=True)
    )
    assert launches == []


def test_raw_only_entry_gets_developed_tif(qt_app, tmp_path, launches):
    raw = tmp_path / "P1.CR3"
    raw.write_bytes(b"raw")
    image = ImageFile(raw, raw)  # how the indexer lists a RAW with no JPG
    image.working_tif_path.write_bytes(b"tif")
    controller = _controller(image, _editor(tmp_path))

    controller._edit_in_image_editor(confirm_unsaved=True)

    assert launches[-1][-1] == str(image.working_tif_path.resolve())


def test_develop_that_cannot_start_clears_pending(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._develop_raw_backend.return_value = False

    controller._edit_in_image_editor(confirm_unsaved=True)

    assert controller._image_editor_after_develop is None
    assert launches == []


def test_discard_choice_is_kept_through_develop(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=False)
    image.working_tif_path.write_bytes(b"tif")
    controller._prompt_before_image_editor_handoff.reset_mock()

    controller._continue_image_editor_after_develop(_result(controller, image))

    controller._prompt_before_image_editor_handoff.assert_not_called()
    assert launches


def test_edits_made_during_develop_are_asked_about_again(qt_app, tmp_path, launches):
    image = _photo(tmp_path)
    controller = _controller(image, _editor(tmp_path))
    controller._edit_in_image_editor(confirm_unsaved=False)  # answered Discard
    image.working_tif_path.write_bytes(b"tif")
    # A slider moved while RawTherapee was working.
    controller._get_current_preview_session_provenance.return_value = (
        "p1",
        "session",
        2,
    )
    controller._prompt_before_image_editor_handoff.reset_mock()
    controller._prompt_before_image_editor_handoff.return_value = True

    controller._continue_image_editor_after_develop(_result(controller, image))

    controller._prompt_before_image_editor_handoff.assert_called_once()
    assert launches == []


@pytest.mark.parametrize(
    ("editor_name", "raw_ext"),
    [
        ("Photoshop.exe", ".CR3"),
        ("photocraft", ".ORF"),
        ("photocraft", ".NEF"),
        ("photocraft", ".dng"),
    ],
)
def test_other_cases_still_get_the_raw(
    qt_app, tmp_path, launches, editor_name, raw_ext
):
    image = _photo(tmp_path, raw_ext)
    controller = _controller(image, _editor(tmp_path, editor_name))

    controller._edit_in_image_editor(confirm_unsaved=True)

    assert launches[-1][-1] == str(image.raw_pair.resolve())
    controller._develop_raw_backend.assert_not_called()


def test_develop_command_includes_iso_profile(qt_app, tmp_path):
    """The real worker puts the ISO profile before the user's own args."""
    profiles = tmp_path / "share" / "rawtherapee" / "profiles"
    profiles.mkdir(parents=True)
    for band in ("Low", "Medium", "High"):
        (profiles / f"Auto-Matched Curve - ISO {band}.pp3").write_text("")
    rt = tmp_path / "bin" / "rawtherapee-cli"
    rt.parent.mkdir()
    rt.write_bytes(b"")
    jpg = tmp_path / "P1.JPG"
    raw = tmp_path / "P1.ORF"
    raw.write_bytes(b"raw")  # no EXIF: the ISO comes from the paired JPEG
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x8827] = 6400
    Image.new("RGB", (4, 4)).save(jpg, format="JPEG", exif=exif)
    controller = _controller(ImageFile(jpg, raw), _editor(tmp_path))
    del controller._develop_raw_backend  # use the real one
    commands = []

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, **_kwargs):
            commands.append(cmd)
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"tif")

        def communicate(self, timeout=None):
            return "", ""

        def poll(self):
            return 0

    values = {"exe": str(rt), "args": "-q"}
    with (
        patch.object(config, "get", side_effect=lambda s, o: values.get(o)),
        patch("faststack.app.validate_executable_path", return_value=(True, None)),
        patch("faststack.app.subprocess.Popen", FakePopen),
    ):
        assert controller._develop_raw_backend() is True
        for operation in list(controller._raw_development_operations.values()):
            operation.worker.join(timeout=5)

    cmd = commands[0]
    profile = str(profiles / "Auto-Matched Curve - ISO High.pp3")
    assert cmd[cmd.index("-p") + 1] == profile
    assert cmd.index("-p") < cmd.index("-q") < cmd.index("-c")
    assert cmd[-2:] == ["-c", str(raw)]
