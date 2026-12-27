import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest

from faststack.io.sidecar import SidecarManager

MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "tools"
    / "lightroom-catalog-import"
    / "green2faststack.py"
)
MODULE_NAME = "green2faststack_test_module"

spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
assert spec is not None
assert spec.loader is not None
green2faststack = importlib.util.module_from_spec(spec)
sys.modules[MODULE_NAME] = green2faststack
spec.loader.exec_module(green2faststack)


def test_missing_json_is_created_even_when_no_green_stems_match(tmp_path):
    target_dir = tmp_path / "photos"
    target_dir.mkdir()
    paths_file = tmp_path / "green-paths.txt"
    paths_file.write_text("C:/elsewhere/IMG_0001.jpg\n", encoding="utf-8")

    summary = green2faststack.update_faststack_json(
        paths_file=str(paths_file),
        json_path_str=str(target_dir),
        uploaded_date=green2faststack.DEFAULT_UPLOADED_DATE,
        dry_run=False,
        logger=green2faststack.Logger(),
    )

    json_path = target_dir / "faststack.json"
    assert summary.green_in_this_dir == 0
    assert summary.json_created is True
    assert summary.json_written is True
    assert summary.backup_path is None
    assert json_path.exists()
    assert json.loads(json_path.read_text(encoding="utf-8")) == (
        green2faststack.EMPTY_FASTSTACK_JSON
    )


def _import_green(photo_dir, green_names, sidecar=None, **kwargs):
    """Create the photos' folder state, run the import, and open it as the app does."""
    if sidecar is not None:
        (photo_dir / "faststack.json").write_text(json.dumps(sidecar), encoding="utf-8")
    paths_file = photo_dir.parent / "green-paths.txt"
    paths_file.write_text(
        "".join(f"{photo_dir.resolve() / name}\n" for name in green_names),
        encoding="utf-8",
    )
    summary = green2faststack.update_faststack_json(
        paths_file=str(paths_file),
        json_path_str=str(photo_dir),
        uploaded_date="2026-04-01",
        dry_run=kwargs.get("dry_run", False),
        logger=green2faststack.Logger(),
    )
    return summary, SidecarManager(photo_dir, None)


def _photo_dir(tmp_path, *names):
    folder = tmp_path / "Photos"
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(b"x")
    return folder


def test_names_with_capitals_show_as_uploaded_in_the_app(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_1234.JPG", "IMG_9999.JPG", "P1010001.ORF")

    summary, app = _import_green(folder, ["IMG_1234.JPG", "P1010001.ORF"])

    for name in ("IMG_1234.JPG", "P1010001.ORF"):
        meta = app.get_metadata(folder / name, create=False)
        assert meta is not None and meta.uploaded, name
        assert meta.uploaded_date == "2026-04-01"
    assert app.get_metadata(folder / "IMG_9999.JPG", create=False) is None
    assert summary.newly_created_entries == 2


def test_case_recorded_by_lightroom_may_differ_from_the_disk(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_1234.JPG")

    _summary, app = _import_green(folder, ["img_1234.jpg"])

    assert app.get_metadata(folder / "IMG_1234.JPG", create=False).uploaded


def test_green_raw_marks_the_pair_the_app_shows(tmp_path):
    folder = _photo_dir(tmp_path, "P1010001.ORF", "P1010001.JPG")

    _summary, app = _import_green(folder, ["P1010001.ORF"])

    assert app.get_metadata(folder / "P1010001.JPG", create=False).uploaded


def test_only_the_named_jpeg_is_marked_when_two_share_a_stem(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_1.jpg", "IMG_1.jpeg")

    _summary, app = _import_green(folder, ["IMG_1.jpg"])

    assert app.get_metadata(folder / "IMG_1.jpg", create=False).uploaded
    assert app.get_metadata(folder / "IMG_1.jpeg", create=False) is None


@pytest.mark.parametrize("key", ["IMG_1234.JPG", "IMG_1234"])
def test_existing_app_entry_is_updated_not_shadowed(tmp_path, key):
    folder = _photo_dir(tmp_path, "IMG_1234.JPG")
    # What the app itself writes: today's key, or an older release's stem.
    app_key = os.path.normcase(key)
    sidecar = {
        "version": 2,
        "last_index": 0,
        "entries": {app_key: {"favorite": True}},
        "stacks": [],
    }

    summary, app = _import_green(folder, ["IMG_1234.JPG"], sidecar)

    meta = app.get_metadata(folder / "IMG_1234.JPG", create=False)
    assert meta.uploaded and meta.favorite
    assert summary.newly_marked_uploaded == 1
    assert summary.newly_created_entries == 0


def _sidecar(entries):
    return {"version": 2, "last_index": 0, "entries": entries, "stacks": []}


def test_a_missing_jpeg_does_not_mark_another_one(tmp_path):
    folder = _photo_dir(tmp_path, "img_1.jpg")
    entries = {"img_1.jpg": {"favorite": True}, "img_1.jpeg": {"todo": True}}

    _summary, app = _import_green(folder, ["img_1.jpeg"], _sidecar(entries))

    assert not app.data.entries["img_1.jpg"].uploaded
    assert app.data.entries["img_1.jpeg"].uploaded


@pytest.mark.parametrize("raw", [(), ("img_1.orf",)], ids=["missing", "present"])
def test_a_raw_marks_no_jpeg_when_two_have_its_name(tmp_path, raw):
    folder = _photo_dir(tmp_path, "img_1.jpg", "img_1.jpeg", "img_2.jpg", *raw)

    _summary, app = _import_green(folder, ["img_1.orf", "img_2.orf"])

    assert app.get_metadata(folder / "img_1.jpg", create=False) is None
    assert app.get_metadata(folder / "img_1.jpeg", create=False) is None
    assert app.get_metadata(folder / "img_2.jpg", create=False).uploaded


@pytest.mark.parametrize("names", [("ORF", "CR2"), ("arw", "cr2"), ("cr2", "ORF")])
def test_raw_entry_of_an_older_version_is_the_one_the_app_uses(tmp_path, names):
    folder = _photo_dir(tmp_path, "img_1.cr2")
    entries = {f"img_1.{name}": {"todo_date": name} for name in names}
    (folder / "faststack.json").write_text(json.dumps(_sidecar(entries)))
    used = SidecarManager(folder, None).get_metadata(folder / "img_1.cr2").todo_date

    summary, app = _import_green(folder, ["img_1.cr2"], _sidecar(entries))

    meta = app.get_metadata(folder / "img_1.cr2", create=False)
    assert meta.uploaded and meta.todo_date == used
    assert summary.newly_created_entries == 0
    # The same entry goes on to the JPG when that is added later.
    (folder / "img_1.jpg").write_bytes(b"x")
    meta = SidecarManager(folder, None).get_metadata(folder / "img_1.jpg", create=False)
    assert meta.uploaded and meta.todo_date == used


def test_an_uploaded_entry_under_an_older_name_moves_too(tmp_path):
    folder = _photo_dir(tmp_path, "img_1.cr2")
    entries = {"img_1.cr2": {"uploaded": True}, "img_1.arw": {"todo": True}}

    summary, _app = _import_green(folder, ["img_1.cr2"], _sidecar(entries))

    assert summary.already_uploaded == 1 and summary.newly_marked_uploaded == 0
    (folder / "img_1.jpg").write_bytes(b"x")
    meta = SidecarManager(folder, None).get_metadata(folder / "img_1.jpg", create=False)
    assert meta.uploaded and not meta.todo


def test_entry_under_a_full_path_is_updated(tmp_path):
    folder = _photo_dir(tmp_path, "img_1.jpg")
    entries = {str(folder / "img_1.jpg"): {"favorite": True}}

    summary, app = _import_green(folder, ["img_1.jpg"], _sidecar(entries))

    # migrate=False: how Jump to Last Uploaded looks.
    meta = app.get_metadata(folder / "img_1.jpg", create=False, migrate=False)
    assert meta.favorite and meta.uploaded
    assert summary.newly_created_entries == 0


def test_original_of_a_green_export_is_marked_too(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_7.ORF", "IMG_7.JPG", "IMG_7 Costa Rica.JPG")

    summary, app = _import_green(folder, ["IMG_7 Costa Rica.JPG"])

    assert app.get_metadata(folder / "IMG_7 Costa Rica.JPG", create=False).uploaded
    assert app.get_metadata(folder / "IMG_7.JPG", create=False).uploaded
    assert summary.sibling_originals_marked == 1


def test_dry_run_writes_nothing(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_1234.JPG")

    summary, _app = _import_green(folder, ["IMG_1234.JPG"], dry_run=True)

    assert summary.newly_created_entries == 1
    assert sorted(p.name for p in folder.iterdir()) == ["IMG_1234.JPG"]


@pytest.mark.skipif(sys.platform == "win32", reason="WSL paths")
def test_a_windows_folder_seen_from_wsl_keeps_the_windows_names(monkeypatch):
    monkeypatch.setattr(green2faststack, "_RUNNING_IN_WSL", True)
    folder = Path("/mnt/c/faststack-test-folder-that-does-not-exist")

    windows = green2faststack.EntryKeys(folder, {"entries": {"img_0.jpg": {}}})
    linux = green2faststack.EntryKeys(folder, {"entries": {"IMG_0.JPG": {}}})

    assert windows.for_file("IMG_1.JPG") == "img_1.jpg"
    assert linux.for_file("IMG_1.JPG") == "IMG_1.JPG"


def test_an_old_windows_entry_seen_from_wsl_moves_to_the_windows_name(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(green2faststack, "_RUNNING_IN_WSL", True)
    monkeypatch.setattr(green2faststack, "_WSL_MOUNT_RE", re.compile(""))
    folder = _photo_dir(tmp_path, "IMG_1.JPG", "IMG_2.JPG")

    data = {"entries": {"IMG_2": {"favorite": True}}}
    keys = green2faststack.EntryKeys(folder, data)

    assert keys.for_file("IMG_1.JPG") == "img_1.jpg"
    assert keys.for_file("IMG_2.JPG") == "img_2.jpg"
    assert data["entries"] == {"img_2.jpg": {"favorite": True}}


@pytest.mark.skipif(os.path.normcase("A") == "a", reason="names ignore case")
def test_an_entry_that_could_be_either_jpg_stays_where_it_is(tmp_path):
    folder = _photo_dir(tmp_path, "IMG_1.jpg", "IMG_1.JPG")
    if len(list(folder.iterdir())) == 1:
        pytest.skip("names ignore case")
    entries = {"IMG_1": {"favorite": True}}

    _summary, app = _import_green(folder, ["IMG_1.JPG"], _sidecar(entries))

    meta = app.get_metadata(folder / "IMG_1.JPG", create=False)
    assert meta.uploaded and not meta.favorite
    assert app.data.entries["IMG_1"].favorite
    # Recorded by the app on opening the folder: the import left it in place.
    assert app.data.ambiguous_legacy_keys == ["IMG_1"]


@pytest.mark.parametrize("other", ["img_7.jpeg", "img_7.jpe"])
def test_two_possible_originals_of_an_export_are_not_marked(tmp_path, other):
    folder = _photo_dir(tmp_path, "img_7.jpg", other, "img_7 Ecuador.jpg")

    summary, app = _import_green(folder, ["img_7 Ecuador.jpg"])

    assert [key.lower() for key in app.data.entries] == ["img_7 ecuador.jpg"]
    assert summary.sibling_originals_marked == 0


def test_a_damaged_old_entry_does_not_hide_a_good_one(tmp_path):
    folder = _photo_dir(tmp_path, "img_1.jpg")
    parent = str(folder)
    entries = {
        f"{parent}/x/../img_1.jpg": 5,
        f"{parent}/img_1.jpg": {"favorite": True},
    }

    _summary, app = _import_green(folder, ["img_1.jpg"], _sidecar(entries))

    meta = app.get_metadata(folder / "img_1.jpg", create=False)
    assert meta.favorite and meta.uploaded
