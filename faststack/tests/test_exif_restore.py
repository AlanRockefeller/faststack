"""Putting back the EXIF an image editor dropped (PhotoCraft saves none)."""

import io
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image, TiffImagePlugin

from faststack.io import exif_restore as er

GPS = {
    1: "S",
    2: (10.0, 32.0, 45.9),
    3: "W",
    4: (75.0, 22.0, 13.5),
}


def _exif(when="2026:11:23 11:23:41", orientation=1, gps=True, bias=-0.3):
    exif = Image.Exif()
    exif[er.TAG_MAKE] = "OM Digital Solutions"
    exif[er.TAG_MODEL] = "OM-1"
    exif[er.TAG_ORIENTATION] = orientation
    sub = {
        er.TAG_DATETIME_ORIGINAL: when,
        0x829A: TiffImagePlugin.IFDRational(1, 400),  # ExposureTime
        0x9204: TiffImagePlugin.IFDRational(Fraction(bias).limit_denominator(10)),
        0x927C: b"OM SYSTEM\0" + b"\0" * 64,  # MakerNote: not carried over
    }
    exif[er.TAG_EXIF_IFD] = sub
    if gps:
        exif[er.TAG_GPS_IFD] = dict(GPS)
    return exif


def _camera_jpg(path: Path, **kw) -> Path:
    Image.new("RGB", (64, 48), (200, 120, 40)).save(
        path, "JPEG", exif=_exif(**kw).tobytes()
    )
    return path


def _stripped_jpg(path: Path, icc=b"fake-icc-profile" * 8) -> Path:
    """A JPG as PhotoCraft saves it: an ICC profile, no EXIF."""
    Image.new("RGB", (60, 40), (10, 200, 90)).save(path, "JPEG", icc_profile=icc)
    return path


def _orf(path: Path, **kw) -> Path:
    tiff = _exif(**kw).tobytes()[6:]  # drop "Exif\0\0"
    path.write_bytes(tiff[:2] + b"RO" + tiff[4:])  # Olympus magic
    return path


def _read(path: Path):
    with Image.open(path) as img:
        exif = img.getexif()
        return exif, dict(exif.get_ifd(er.TAG_EXIF_IFD)), dict(exif.get_ifd(er.TAG_GPS_IFD))


def test_restores_from_the_source_jpg_and_changes_nothing_else(tmp_path):
    _camera_jpg(tmp_path / "PB230001 stacked.JPG", orientation=6)
    target = _stripped_jpg(tmp_path / "PB230001 stacked-openfocus.jpg")
    before = target.read_bytes()

    result = er.restore_exif(target, settle_s=0.05)

    assert result is not None and result.source == "PB230001 stacked.JPG"
    after = target.read_bytes()
    assert er.strip_exif(after) == er.strip_exif(before)  # image data untouched
    exif, sub, gps = _read(target)
    assert sub[er.TAG_DATETIME_ORIGINAL] == "2026:11:23 11:23:41"
    assert exif[er.TAG_MAKE] == "OM Digital Solutions"
    # The JPG's pixels are upright already: the source's 6 would turn them.
    assert exif[er.TAG_ORIENTATION] == 1
    assert (sub[er.TAG_PIXEL_X], sub[er.TAG_PIXEL_Y]) == (60, 40)
    assert er.TAG_MAKER_NOTE not in sub
    assert gps[1] == "S" and gps[3] == "W"
    with Image.open(target) as img:
        assert img.info.get("icc_profile") == b"fake-icc-profile" * 8
    # Done: a second pass leaves it alone.
    assert er.restore_exif(target, settle_s=0.05) is None


def test_negative_exposure_compensation_keeps_its_sign(tmp_path):
    _camera_jpg(tmp_path / "PB230002.ORF.jpg")  # not a sibling: other name
    _camera_jpg(tmp_path / "PB230002 stacked.JPG", bias=-0.3)
    target = _stripped_jpg(tmp_path / "PB230002 edit.jpg")
    assert er.restore_exif(target, settle_s=0.05) is not None
    _, sub, _ = _read(target)
    assert float(sub[0x9204]) == -0.3
    ifds = er._typed_ifds(target)
    assert ifds[1][0x9204][0] == TiffImagePlugin.TiffTags.SIGNED_RATIONAL


def test_restores_from_the_raw_with_gps(tmp_path):
    _orf(tmp_path / "PB230003.ORF")
    target = _stripped_jpg(tmp_path / "PB230003.JPG")
    result = er.restore_exif(target, settle_s=0.05)
    assert result is not None and result.source == "PB230003.ORF"
    exif, sub, gps = _read(target)
    assert sub[er.TAG_DATETIME_ORIGINAL] == "2026:11:23 11:23:41"
    assert exif[er.TAG_MODEL] == "OM-1"
    assert gps[2] == (10.0, 32.0, 45.9)


def test_snapshot_is_used_when_the_editor_saved_over_the_only_copy(tmp_path):
    source = _camera_jpg(tmp_path / "PB230004 stacked.JPG")
    snapshot = er.donor_tags(source)
    _stripped_jpg(source)  # the editor saved over it
    assert er.restore_exif(source, settle_s=0.05) is None  # nothing beside it
    result = er.restore_exif(source, snapshot, prefer_snapshot=True, settle_s=0.05)
    assert result is not None
    _, sub, _ = _read(source)
    assert sub[er.TAG_DATETIME_ORIGINAL] == "2026:11:23 11:23:41"


def test_a_jpg_that_kept_its_camera_is_left_alone(tmp_path):
    _camera_jpg(tmp_path / "PB230005.ORF.jpg")
    target = tmp_path / "PB230005.JPG"
    exif = Image.Exif()
    exif[er.TAG_MAKE] = "Canon"
    Image.new("RGB", (8, 8)).save(target, "JPEG", exif=exif.tobytes())
    _camera_jpg(tmp_path / "PB230005 stacked.JPG")
    before = target.read_bytes()
    assert er.restore_exif(target, settle_s=0.05) is None
    assert target.read_bytes() == before


def test_a_source_with_only_a_modification_time_is_not_used(tmp_path):
    source = tmp_path / "PB230006-working.tif"
    exif = Image.Exif()
    exif[er.TAG_DATETIME] = "2026:11:28 14:25:47"  # when it was developed
    Image.new("RGB", (8, 8)).save(source, "TIFF", exif=exif.tobytes())
    target = _stripped_jpg(tmp_path / "PB230006.JPG")
    assert er.restore_exif(target, settle_s=0.05) is None


def test_other_frames_are_not_used(tmp_path):
    _camera_jpg(tmp_path / "PB230007.JPG")
    _camera_jpg(tmp_path / "IMG_0001.JPG")
    for name in ("PB230008.JPG", "IMG_0002.JPG"):
        assert er.restore_exif(_stripped_jpg(tmp_path / name), settle_s=0.05) is None


@pytest.mark.parametrize(
    ("photo", "same_day"),
    [
        ("2024-08-12 14.33.05.jpg", "2024-08-12 09.10.11.jpg"),
        ("20240812 143305.jpg", "20240812 091011.jpg"),
        ("12.08.2024 14.33.jpg", "12.08.2024 09.10.jpg"),
        ("2024-08-12T14 33 05.jpg", "2024-08-12T14 10 11.jpg"),
        ("2024 Ecuador 12.jpg", "2024 Ecuador 11.jpg"),
        ("Ecuador2024 12.jpg", "Ecuador2024 11.jpg"),
        ("2024-12-١٢T14 30.jpg", "2024-12-١٢T14 00.jpg"),
    ],
)
def test_photos_that_share_a_date_are_not_one_frame(tmp_path, photo, same_day):
    _camera_jpg(tmp_path / same_day)
    stripped = _stripped_jpg(tmp_path / photo)
    before = stripped.read_bytes()

    assert er.sibling_sources(stripped) == []
    assert er.restore_exif(stripped, settle_s=0.05) is None
    assert stripped.read_bytes() == before


def test_a_date_named_photo_still_uses_its_own_other_files(tmp_path):
    _camera_jpg(tmp_path / "2024-08-12 09.10.11.jpg", when="2024:08:12 09:10:11")
    _orf(tmp_path / "2024-08-12 14.33.05.ORF", when="2024:08:12 14:33:05")
    stripped = _stripped_jpg(tmp_path / "2024-08-12 14.33.05.jpg")

    assert er.restore_exif(stripped, settle_s=0.05).source == "2024-08-12 14.33.05.ORF"
    assert _read(stripped)[1][er.TAG_DATETIME_ORIGINAL] == "2024:08:12 14:33:05"


@pytest.mark.parametrize(
    "frame",
    [
        "PB237900",
        "IMG_1234",
        "DSC02024",
        "_MG_0012",
        "IMG_E1234",
        "IMG_20240812_143305",
        "IMG_20123456",  # digits that are no date
    ],
)
def test_a_name_that_starts_with_a_frame_number(frame):
    assert er.frame_of(Path(f"{frame} stacked-openfocus.jpg")) == frame
    assert er.frame_of(Path(f"{frame}-backup2.jpg")) == frame


def test_splice_keeps_xmp_and_replaces_old_exif():
    buf = io.BytesIO()
    small = Image.Exif()
    small[er.TAG_ORIENTATION] = 1
    Image.new("RGB", (8, 8)).save(
        buf, "JPEG", exif=small.tobytes(), xmp=b"<x:xmpmeta>hello</x:xmpmeta>"
    )
    data = buf.getvalue()
    out = er.splice_exif(data, b"Exif\x00\x00" + b"II*\x00\x08\x00\x00\x00\x00\x00")
    assert out.count(b"Exif\x00\x00") == 1
    assert b"<x:xmpmeta>hello</x:xmpmeta>" in out
    assert er.strip_exif(out) == er.strip_exif(data)


class _Done:
    def __init__(self, owner):
        self.owner = owner

    def emit(self, key, future):
        self.owner._on_exif_restore_done(key, future)


class _SyncExecutor:
    def __init__(self):
        self.calls = []

    def submit(self, fn, *args):
        import concurrent.futures

        self.calls.append(args)
        future = concurrent.futures.Future()
        future.set_result(fn(*args, settle_s=0.05))
        return future


def _handoff_host():
    import threading

    from faststack.app import AppController
    from faststack.controller.image_editor_handoff import ImageEditorHandoffMixin

    class Host(ImageEditorHandoffMixin):
        _key = staticmethod(AppController._key)
        _file_state_fingerprint = staticmethod(AppController._file_state_fingerprint)

    host = Host()
    host._exif_restore_frames = {}
    host._exif_restore_attempted = set()
    host._exif_restore_inflight = set()
    host._exif_restore_executor = _SyncExecutor()
    host._exifRestoreDone = _Done(host)
    host._suppressed_paths_lock = threading.Lock()
    host._saving_path_keys = {}
    host._exif_brief_cache = {}
    host.image_files = []
    host.current_index = 0
    host.messages = []
    host.update_status_message = host.messages.append
    return host


def test_saves_of_a_handed_over_frame_get_their_exif_back(tmp_path):
    host = _handoff_host()
    handed = _camera_jpg(tmp_path / "PB230009 stacked.JPG")
    host._track_exif_restore(handed, handed)
    _stripped_jpg(handed)  # the editor saved over it...
    renamed = _stripped_jpg(tmp_path / "PB230009 stacked-openfocus.jpg")  # ...and as
    other = _stripped_jpg(tmp_path / "PB230010.JPG")  # not handed over
    host._schedule_exif_restores({str(handed), str(renamed), str(other), None})

    assert _read(handed)[1][er.TAG_DATETIME_ORIGINAL] == "2026:11:23 11:23:41"
    assert _read(renamed)[1][er.TAG_DATETIME_ORIGINAL] == "2026:11:23 11:23:41"
    assert er.TAG_DATETIME_ORIGINAL not in _read(other)[1]
    assert len(host.messages) == 2
    # The writes come back through the watcher: tried, found done, left.
    calls = len(host._exif_restore_executor.calls)
    host._schedule_exif_restores({str(handed), str(renamed)})
    host._schedule_exif_restores({str(handed), str(renamed)})
    assert len(host._exif_restore_executor.calls) == calls + 2
    assert len(host.messages) == 2


def test_turned_off_in_settings(tmp_path, monkeypatch):
    from faststack.controller import image_editor_handoff as handoff

    monkeypatch.setattr(
        handoff.config, "getboolean", lambda *a, **k: False
    )
    host = _handoff_host()
    handed = _camera_jpg(tmp_path / "PB230011.JPG")
    host._track_exif_restore(handed, handed)
    _stripped_jpg(handed)
    host._schedule_exif_restores({str(handed)})
    assert host._exif_restore_executor.calls == []
