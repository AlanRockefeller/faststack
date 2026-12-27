"""Tests for the SidecarManager."""

import json
import os
from pathlib import Path

import pytest

from faststack.io.sidecar import SidecarManager
from faststack.models import EntryMetadata


@pytest.fixture
def mock_sidecar_dir(tmp_path: Path):
    """Creates a temp dir and can pre-populate a sidecar file."""

    def _create(content: dict = None):
        if content:
            (tmp_path / "faststack.json").write_text(json.dumps(content))
        return tmp_path

    return _create


def test_sidecar_load_non_existent(mock_sidecar_dir):
    """Tests loading when no sidecar file exists."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    assert sm.data.version == 2
    assert sm.data.last_index == 0
    assert not sm.data.entries


def test_sidecar_load_existing(mock_sidecar_dir):
    """Tests loading a valid, existing sidecar file."""
    content = {
        "version": 2,
        "last_index": 42,
        "entries": {
            "IMG_0001": {"flag": True, "reject": False, "stack_id": 1},
            "IMG_0002": {"flag": False, "reject": True, "stack_id": None},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)

    assert sm.data.last_index == 42
    assert len(sm.data.entries) == 2

    # flag and reject are legacy and not in current model, so they are dropped.
    # stack_id IS in the current model, so it should be preserved.
    assert sm.data.entries["IMG_0001"].stack_id == 1

    # IMG_0002 has stack_id=None
    assert sm.data.entries["IMG_0002"].stack_id is None


def test_sidecar_save(mock_sidecar_dir):
    """Tests saving data back to the JSON file."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    # Modify data
    sm.set_last_index(10)
    meta = sm.get_metadata(Path("IMG_TEST.jpg"))
    # Modify a valid field
    meta.stack_id = 99

    # Save
    sm.save()

    # Verify file content
    saved_data = json.loads((d / "faststack.json").read_text())
    expected_key = sm.metadata_key_for_path(Path("IMG_TEST.jpg"))
    assert saved_data["last_index"] == 10
    assert saved_data["entries"][expected_key]["stack_id"] == 99


def test_sidecar_get_metadata_creates_new(mock_sidecar_dir):
    """Tests that get_metadata creates a new entry if one doesn't exist."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    expected_key = sm.metadata_key_for_path(Path("NEW_IMG.jpg"))
    assert expected_key not in sm.data.entries
    meta = sm.get_metadata(Path("NEW_IMG.jpg"))

    # EntryMetadata may be a runtime class OR a typing alias, depending on refactors.
    if isinstance(EntryMetadata, type):
        assert isinstance(meta, EntryMetadata)
    else:
        # Fallback: validate by name + expected attributes.
        assert meta.__class__.__name__ == "EntryMetadata"
        assert hasattr(meta, "stack_id")

    assert expected_key in sm.data.entries


def test_favorite_toggle_sets_json(mock_sidecar_dir):
    """Tests that toggling favorite writes true/false to JSON."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    meta = sm.get_metadata(Path("IMG_FAV.jpg"))

    # Initially false
    assert meta.favorite is False

    # Toggle on
    meta.favorite = True
    sm.save()
    saved = json.loads((d / "faststack.json").read_text())
    expected_key = sm.metadata_key_for_path(Path("IMG_FAV.jpg"))
    assert saved["entries"][expected_key]["favorite"] is True

    # Toggle off
    meta.favorite = False
    sm.save()
    saved = json.loads((d / "faststack.json").read_text())
    # The file leaves out fields that hold their default value.
    assert saved["entries"][expected_key].get("favorite", False) is False


def test_favorite_loads_from_sidecar(mock_sidecar_dir):
    """Tests that favorite loads correctly when reopening sidecar."""
    content = {
        "version": 2,
        "last_index": 0,
        "entries": {
            "IMG_FAV.jpg": {"favorite": True},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)
    meta = sm.get_metadata(Path("IMG_FAV.jpg"))
    assert meta.favorite is True


def test_favorite_toggle_roundtrip(mock_sidecar_dir):
    """Tests that toggling twice restores original JSON (round-trip)."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    meta = sm.get_metadata(Path("IMG_FAV.jpg"))

    # Capture original state
    assert meta.favorite is False

    # Toggle on then off
    meta.favorite = True
    meta.favorite = False
    sm.save()

    # Reload and verify
    sm2 = SidecarManager(d, None)
    meta2 = sm2.get_metadata(Path("IMG_FAV.jpg"))
    assert meta2.favorite is False


def test_legacy_stem_entry_migrates_to_path_key(mock_sidecar_dir):
    """Legacy extensionless entries should migrate on first concrete path lookup."""
    legacy_key = "IMG_0001"
    content = {
        "version": 2,
        "entries": {
            legacy_key: {"uploaded": True},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)

    expected_key = sm.metadata_key_for_path(Path("IMG_0001.jpg"))
    assert expected_key != legacy_key, "legacy key must differ from stable key"

    meta = sm.get_metadata(Path("IMG_0001.jpg"), create=False)

    assert meta is not None
    assert meta.uploaded is True
    # Entry now lives under the stable key
    assert expected_key in sm.data.entries
    # Legacy key was removed during migration
    assert legacy_key not in sm.data.entries


def test_bulk_iteration_finds_legacy_keyed_entries(mock_sidecar_dir):
    """Bulk get_metadata(path, create=False) must find and migrate legacy keys.

    Regression test: hot paths like flag filtering and batch selection iterate
    over all images calling get_metadata(path, create=False).  If they bypassed
    migration (e.g. via direct entries dict access), legacy-keyed entries would
    be silently missed.
    """
    content = {
        "version": 2,
        "entries": {
            # Current extension-aware entry
            "IMG_0001.jpg": {"favorite": True},
            # Legacy extensionless entry
            "IMG_0002": {"uploaded": True},
            # Another current extension-aware entry
            "IMG_0003.jpg": {"favorite": True, "uploaded": True},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)

    # Simulate the bulk iteration pattern used by _apply_filter_to_cached_list,
    # _get_bulk_metadata_map, _batch_add_favorites, _batch_add_uploaded
    image_paths = [Path("IMG_0001.jpg"), Path("IMG_0002.jpg"), Path("IMG_0003.jpg")]
    found = {}
    for p in image_paths:
        meta = sm.get_metadata(p, create=False)
        if meta is not None:
            found[p.stem] = meta

    # All three entries must be found — none silently dropped
    assert "IMG_0001" in found, "legacy filename-keyed entry must be found"
    assert "IMG_0002" in found, "already-stable entry must be found"
    assert "IMG_0003" in found, "legacy filename-keyed entry must be found"

    assert found["IMG_0001"].favorite is True
    assert found["IMG_0002"].uploaded is True
    assert found["IMG_0003"].favorite is True
    assert found["IMG_0003"].uploaded is True

    # Legacy keys should have been migrated to stable keys
    stable_1 = sm.metadata_key_for_path(Path("IMG_0001.jpg"))
    stable_3 = sm.metadata_key_for_path(Path("IMG_0003.jpg"))
    assert stable_1 in sm.data.entries
    assert stable_3 in sm.data.entries
    # Stable keys are normcased, so they are lowercase on Windows.
    assert os.path.normcase("IMG_0001.jpg") in sm.data.entries
    assert os.path.normcase("IMG_0003.jpg") in sm.data.entries
    assert os.path.normcase("IMG_0002") not in sm.data.entries
    assert os.path.normcase("IMG_0002.jpg") in sm.data.entries


def test_raw_only_entry_survives_transition_to_visible_jpg(mock_sidecar_dir):
    """RAW-only metadata must remain visible after a matching JPG appears."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    raw_meta = sm.get_metadata(Path("photo.CR2"))
    raw_meta.favorite = True
    raw_meta.uploaded = True

    jpg_meta = sm.get_metadata(Path("photo.jpg"), create=False)

    assert jpg_meta is raw_meta
    assert jpg_meta.favorite is True
    assert jpg_meta.uploaded is True
    assert list(sm.data.entries) == ["photo.jpg"]


def test_raw_filename_key_migrates_to_extension_aware_jpeg_key(mock_sidecar_dir):
    """A historical RAW key follows an unambiguous RAW-to-JPEG transition."""
    content = {
        "version": 2,
        "entries": {
            "photo.CR2": {"favorite": True},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)

    meta = sm.get_metadata(Path("photo.jpg"), create=False)

    assert meta is not None
    assert meta.favorite is True
    assert "photo.jpg" in sm.data.entries
    assert "photo.CR2" not in sm.data.entries


def test_same_stem_in_different_subfolders_do_not_collide(mock_sidecar_dir):
    """Relative parent path must namespace same-stem files in different folders."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    first = sm.get_metadata(Path("a") / "photo.CR2")
    first.favorite = True

    second = sm.get_metadata(Path("b") / "photo.jpg")
    second.uploaded = True

    assert first is not second
    assert sm.metadata_key_for_path(Path("a") / "photo.CR2") == "a/photo"
    assert sm.metadata_key_for_path(Path("b") / "photo.jpg") == "b/photo.jpg"
    assert sm.data.entries["a/photo"].favorite is True
    assert sm.data.entries["a/photo"].uploaded is False
    assert sm.data.entries["b/photo.jpg"].favorite is False
    assert sm.data.entries["b/photo.jpg"].uploaded is True


def test_semantic_dot_key_is_not_treated_as_path(mock_sidecar_dir):
    """Semantic keys like sample.v1 must not be truncated as filenames."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    legacy = EntryMetadata(todo=True)
    sm.data.entries["sample.v1"] = legacy

    meta = sm.get_metadata("sample.v1", create=False)

    assert meta is legacy
    assert "sample.v1" in sm.data.entries
    assert "sample" not in sm.data.entries


def test_dotted_string_with_image_extension_stays_exact(mock_sidecar_dir):
    """String key 'photo.CR2' must not be path-normalized to 'photo'."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    legacy = EntryMetadata(favorite=True)
    sm.data.entries["photo.CR2"] = legacy

    meta = sm.get_metadata("photo.CR2", create=False)

    assert meta is legacy
    assert "photo.CR2" in sm.data.entries
    assert "photo" not in sm.data.entries


def test_dotted_string_with_jpg_extension_stays_exact(mock_sidecar_dir):
    """String key 'IMG_0001.jpg' must not be path-normalized when used as string."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)
    legacy = EntryMetadata(uploaded=True)
    sm.data.entries["IMG_0001.jpg"] = legacy

    meta = sm.get_metadata("IMG_0001.jpg", create=False)

    assert meta is legacy
    assert "IMG_0001.jpg" in sm.data.entries


def test_string_with_path_separator_is_path_normalized(mock_sidecar_dir):
    """String containing a path separator should be treated as a path."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    sm.get_metadata("subdir/photo.CR2")
    expected_key = sm.metadata_key_for_path(Path("subdir/photo.CR2"))

    assert expected_key in sm.data.entries
    assert expected_key == "subdir/photo"


def test_legacy_filename_key_migrates_via_path_lookup(mock_sidecar_dir):
    """Legacy 'photo.CR2' entry migrates when looked up via Path('photo.jpg')."""
    content = {
        "version": 2,
        "entries": {
            "photo.CR2": {"favorite": True},
        },
    }
    d = mock_sidecar_dir(content)
    sm = SidecarManager(d, None)

    # Path-based lookup should find and migrate the legacy key
    meta = sm.get_metadata(Path("photo.jpg"), create=False)

    assert meta is not None
    assert meta.favorite is True
    assert "photo.jpg" in sm.data.entries
    assert "photo.CR2" not in sm.data.entries


def test_empty_string_create_false_returns_none(mock_sidecar_dir):
    """Empty string refs must not create a sidecar entry."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    assert sm.get_metadata("", create=False) is None
    assert "" not in sm.data.entries


def test_empty_string_create_true_raises(mock_sidecar_dir):
    """Empty string refs should fail fast when asked to create metadata."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    with pytest.raises(ValueError, match="image_ref must not be empty"):
        sm.get_metadata("", create=True)

    assert "" not in sm.data.entries


def test_empty_path_create_false_returns_none(mock_sidecar_dir):
    """Path('') should be treated the same as an empty string."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    assert sm.get_metadata(Path(""), create=False) is None
    assert "" not in sm.data.entries


def test_empty_path_create_true_raises(mock_sidecar_dir):
    """Path('') should fail fast when asked to create metadata."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    with pytest.raises(ValueError, match="image_ref must not be empty"):
        sm.get_metadata(Path(""), create=True)

    assert "" not in sm.data.entries


def test_metadata_key_for_path_normalizes_case_on_windows(mock_sidecar_dir):
    """Windows path casing should not create duplicate stable keys."""
    d = mock_sidecar_dir()
    sm = SidecarManager(d, None)

    key_upper = sm.metadata_key_for_path(Path("Mixed/Case/IMG_0001.JPG"))
    key_lower = sm.metadata_key_for_path(Path("mixed/case/img_0001.jpg"))

    if os.name == "nt":
        assert key_upper == key_lower
    else:
        assert key_upper != key_lower


@pytest.fixture
def names_ignore_case(monkeypatch):
    """Files are found whatever the case of their name, as on macOS."""
    real_stat = Path.stat

    def stat(self, **kwargs):
        for name in os.listdir(self.parent):
            if name.lower() == self.name.lower():
                return real_stat(self.with_name(name), **kwargs)
        return real_stat(self, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)


@pytest.mark.parametrize(
    ("files", "ambiguous"),
    [
        (["IMG_1234.JPG"], []),
        (["IMG_1234.JPG", "img_1234.jpeg"], ["IMG_1234"]),
    ],
)
def test_ambiguous_names_where_names_ignore_case(
    tmp_path, names_ignore_case, files, ambiguous
):
    """There "a.jpg" also finds "a.JPG": one photo, not two of that name."""
    for name in files:
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "faststack.json").write_text(
        '{"version":2,"entries":{"IMG_1234":{"favorite":true}}}'
    )

    sm = SidecarManager(tmp_path, None)

    assert sm.data.ambiguous_legacy_keys == ambiguous
    if len(files) > 1:
        (tmp_path / files[1]).unlink()
        sm = SidecarManager(tmp_path, None)
    meta = sm.get_metadata(tmp_path / "IMG_1234.JPG", create=False)
    assert (meta is not None and meta.favorite) is not bool(ambiguous)


@pytest.mark.parametrize("in_entry", [True, False], ids=["entry", "folder"])
def test_values_nested_too_deep_are_kept_in_a_backup(tmp_path, in_entry):
    deep = '"new":' + "[" * 700 + "]" * 700
    entry = '"favorite":true' + (f",{deep}" if in_entry else "")
    text = '{"version":2,"entries":{"img_1.jpg":{%s}}%s}' % (
        entry,
        "" if in_entry else f",{deep}",
    )
    (tmp_path / "faststack.json").write_text(text)

    sm = SidecarManager(tmp_path, None)
    sm.get_metadata(tmp_path / "img_1.jpg").todo = True

    assert sm.save() is True
    backups = list(tmp_path.glob("faststack.json.unreadable-*.bak"))
    assert [backup.read_text() for backup in backups] == [text]
    assert SidecarManager(tmp_path, None).data.entries["img_1.jpg"].todo


# Lowercase names below: FastStack for Windows writes its keys that way.


def test_invalid_byte_opens_the_folder_and_keeps_the_damaged_file(tmp_path):
    """Bytes that are not UTF-8 are handled like any other damaged sidecar."""
    path = tmp_path / "faststack.json"
    damaged = b'{"version":2,"entries":{"IMG_\xff.JPG":{"favorite":true}}}'
    path.write_bytes(damaged)

    sm = SidecarManager(tmp_path, None)

    assert sm.data.entries == {}
    assert path.read_bytes() == damaged
    sm.get_metadata(tmp_path / "img_2.jpg").favorite = True
    assert sm.save() is True
    backups = list(tmp_path.glob("faststack.json.unreadable-*.bak"))
    assert [b.read_bytes() for b in backups] == [damaged]
    assert SidecarManager(tmp_path, None).data.entries["img_2.jpg"].favorite


def test_invalid_byte_written_while_open_does_not_block_saving(tmp_path):
    sm = SidecarManager(tmp_path, None)
    sm.get_metadata(tmp_path / "img_1.jpg").todo = True
    assert sm.save() is True
    damaged = b'{"version":2,"x":"\xff"}'
    (tmp_path / "faststack.json").write_bytes(damaged)
    sm.get_metadata(tmp_path / "img_1.jpg").favorite = True

    assert sm.save() is True

    meta = SidecarManager(tmp_path, None).data.entries["img_1.jpg"]
    assert meta.todo and meta.favorite
    backup = sm.take_recovery_backup_notice()
    assert backup is not None and backup.read_bytes() == damaged
    assert sm.save() is True
    assert len(list(tmp_path.glob("*.unreadable-*.bak"))) == 1


NEWER_SIDECAR = {
    "version": 2,
    "last_index": 0,
    "entries": {
        "img_1.jpg": {"favorite": True, "stars": 4, "tags": {"a": [1]}},
        "img_2.jpg": {"stars": 5, "flag": True, "reject": False},
    },
    "stacks": [],
    "album": {"name": "Ecuador"},
}


def test_saving_keeps_fields_from_a_newer_version(mock_sidecar_dir):
    d = mock_sidecar_dir(NEWER_SIDECAR)
    sm = SidecarManager(d, None)
    sm.get_metadata(d / "img_1.jpg").uploaded = True
    assert sm.save() is True
    # A second write starts from what the first one left in memory.
    sm.set_last_index(3)
    seq, payload = sm.prepare_background_write()
    assert sm.write_prepared(seq, payload) == "written"

    data = json.loads((d / "faststack.json").read_text())
    assert data["album"] == {"name": "Ecuador"}
    assert data["last_index"] == 3
    assert data["entries"]["img_1.jpg"] == {
        "favorite": True,
        "uploaded": True,
        "stars": 4,
        "tags": {"a": [1]},
    }
    # flag and reject belong to old releases and are dropped on purpose.
    assert data["entries"]["img_2.jpg"] == {"stars": 5}


def test_unknown_fields_follow_changes_of_another_process(mock_sidecar_dir):
    d = mock_sidecar_dir(NEWER_SIDECAR)
    sm = SidecarManager(d, None)
    newer = json.loads(json.dumps(NEWER_SIDECAR))
    newer["entries"]["img_1.jpg"]["stars"] = 1
    newer["entries"]["img_3.jpg"] = {"stars": 2}
    newer["album"] = {"name": "Peru"}
    (d / "faststack.json").write_text(json.dumps(newer))

    sm.get_metadata(d / "img_1.jpg").todo = True
    assert sm.save() is True
    sm.set_last_index(1)
    assert sm.save() is True

    data = json.loads((d / "faststack.json").read_text())
    assert data["entries"]["img_1.jpg"]["stars"] == 1
    assert data["entries"]["img_1.jpg"]["todo"] is True
    assert data["entries"]["img_3.jpg"] == {"stars": 2}
    assert data["album"] == {"name": "Peru"}


def test_byte_order_mark_does_not_make_a_sidecar_unreadable(tmp_path):
    (tmp_path / "faststack.json").write_bytes(
        b'\xef\xbb\xbf{"version":2,"entries":{"img_1.jpg":{"favorite":true}}}'
    )
    sm = SidecarManager(tmp_path, None)
    assert sm.data.entries["img_1.jpg"].favorite
