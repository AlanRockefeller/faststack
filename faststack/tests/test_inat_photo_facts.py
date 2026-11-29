"""Capture times for photos whose EXIF an editor stripped."""

import os
import struct
from datetime import datetime

from PIL import Image

from faststack.inat.photo_facts import read_photo_facts


def _jpg(path, when=None, mtime=None):
    img = Image.new("RGB", (40, 30), (120, 90, 50))
    if when:
        exif = Image.Exif()
        exif[0x0132] = when
        img.save(path, "JPEG", exif=exif.tobytes())
    else:
        img.save(path, "JPEG")  # no EXIF at all, as PhotoCraft saves
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _orf(path, when, make=b"OLYMPUS\0", model=b"E-M1\0"):
    """A tiny little-endian ORF: IFD0 with Make, Model and an EXIF IFD
    holding DateTimeOriginal."""
    dto = when.encode() + b"\0"
    ifd0_at = 8
    ifd0_size = 2 + 3 * 12 + 4
    exif_at = ifd0_at + ifd0_size
    exif_size = 2 + 12 + 4
    data_at = exif_at + exif_size
    make_at, model_at = data_at, data_at + len(make)
    dto_at = model_at + len(model)
    out = b"IIRO" + struct.pack("<I", ifd0_at)
    out += struct.pack("<H", 3)
    out += struct.pack("<HHII", 0x010F, 2, len(make), make_at)
    out += struct.pack("<HHII", 0x0110, 2, len(model), model_at)
    out += struct.pack("<HHII", 0x8769, 4, 1, exif_at)
    out += struct.pack("<I", 0)
    out += struct.pack("<H", 1) + struct.pack("<HHII", 0x9003, 2, len(dto), dto_at)
    out += struct.pack("<I", 0)
    out += make + model + dto
    path.write_bytes(out)
    return path


def test_stripped_jpg_takes_the_time_of_its_raw(tmp_path):
    _orf(tmp_path / "PB230001.ORF", "2026:11:23 11:23:41")
    photo = _jpg(tmp_path / "PB230001.JPG", mtime=1795900000)
    record = read_photo_facts(photo, 0)
    assert record.taken == datetime(2026, 11, 23, 11, 23, 41)
    assert record.taken_from_exif
    assert record.camera == "OLYMPUS E-M1"


def test_renamed_edit_takes_the_time_of_the_jpg_it_was_made_from(tmp_path):
    _jpg(tmp_path / "PB230002 stacked.JPG", "2026:11:23 11:18:22")
    _jpg(tmp_path / "PB230002 stacked-openfocus-backup.jpg")  # stripped too
    photo = _jpg(tmp_path / "PB230002 stacked-openfocus.jpg")
    record = read_photo_facts(photo, 0)
    assert record.taken == datetime(2026, 11, 23, 11, 18, 22)
    assert record.taken_from_exif


def test_other_frames_and_bare_words_are_not_used(tmp_path):
    _jpg(tmp_path / "PB230003.JPG", "2026:11:23 09:00:00")
    _jpg(tmp_path / "IMG_0001.JPG", "2026:11:23 09:00:00")
    for name in ("PB230004.JPG", "IMG_0002.JPG"):
        record = read_photo_facts(_jpg(tmp_path / name, mtime=1795900000), 0)
        assert not record.taken_from_exif
        assert record.taken == datetime.fromtimestamp(1795900000)


def test_own_exif_time_wins(tmp_path):
    _orf(tmp_path / "PB230005.ORF", "2026:11:23 11:00:00")
    photo = _jpg(tmp_path / "PB230005.JPG", "2026:11:23 12:00:00")
    assert read_photo_facts(photo, 0).taken == datetime(2026, 11, 23, 12, 0, 0)


def test_stripped_jpg_takes_the_gps_of_its_raw(tmp_path):
    exif = Image.Exif()
    exif[0x010F] = "OM Digital Solutions"
    exif[0x8769] = {0x9003: "2026:11:23 11:53:37"}
    exif[0x8825] = {1: "S", 2: (10.0, 30.0, 0.0), 3: "W", 4: (75.0, 0.0, 0.0)}
    tiff = exif.tobytes()[6:]
    (tmp_path / "PB230006.ORF").write_bytes(tiff[:2] + b"RO" + tiff[4:])
    record = read_photo_facts(_jpg(tmp_path / "PB230006.JPG"), 0)
    assert record.taken == datetime(2026, 11, 23, 11, 53, 37)
    assert abs(record.lat + 10.5) < 1e-6 and abs(record.lon + 75.0) < 1e-6
