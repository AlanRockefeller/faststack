"""Picking RawTherapee's Auto-Matched Curve profile by the photo's ISO."""

import struct
from pathlib import Path

import pytest
from PIL import Image

from faststack.io import rawtherapee_profile as rp


def _tiff_raw(path: Path, iso: int, *, magic=b"*\0", in_exif=True, order="II"):
    """Write a minimal TIFF-structured raw: IFD0 (+ Exif IFD) carrying ISO."""
    e = "<" if order == "II" else ">"
    iso_entry = (
        struct.pack(f"{e}HHI", 0x8827, 3, 1) + struct.pack(f"{e}H", iso) + b"\0\0"
    )
    if in_exif:
        ifd0 = struct.pack(f"{e}H", 1) + struct.pack(f"{e}HHII", 0x8769, 4, 1, 26)
        ifd0 += struct.pack(f"{e}I", 0)  # 8 + 2 + 12 + 4 = 26
        exif = struct.pack(f"{e}H", 1) + iso_entry + struct.pack(f"{e}I", 0)
        body = ifd0 + exif
    else:
        body = struct.pack(f"{e}H", 1) + iso_entry + struct.pack(f"{e}I", 0)
    path.write_bytes(order.encode() + magic + struct.pack(f"{e}I", 8) + body)
    return path


@pytest.mark.parametrize(
    ("iso", "band"),
    [
        (None, "Low"),
        (64, "Low"),
        (799, "Low"),
        (800, "Medium"),
        (3199, "Medium"),
        (3200, "High"),
        (102400, "High"),
    ],
)
def test_iso_band_thresholds(iso, band):
    assert rp.iso_band(iso) == band


def test_iso_band_custom_thresholds():
    assert rp.iso_band(400, medium_from=400, high_from=1600) == "Medium"
    assert rp.iso_band(1600, medium_from=400, high_from=1600) == "High"


@pytest.mark.parametrize("magic", [b"*\0", b"RO", b"RS"])  # TIFF, ORF, ORF
def test_reads_iso_from_exif_ifd(tmp_path, magic):
    raw = _tiff_raw(tmp_path / "a.ORF", 6400, magic=magic)
    assert rp.read_raw_iso(raw) == 6400


def test_reads_iso_from_ifd0_and_big_endian(tmp_path):
    raw = _tiff_raw(tmp_path / "a.NEF", 250, in_exif=False, order="MM", magic=b"\0*")
    assert rp.read_raw_iso(raw) == 250


@pytest.mark.parametrize(
    "contents",
    [
        b"",
        b"raw",
        b"FUJIFILMCCD-RAW 0201",
        b"II*\0" + b"\xff" * 4,
        b"II*\0\x08\0\0\0\xff",
    ],
)
def test_unreadable_raw_gives_none(tmp_path, contents):
    raw = tmp_path / "bad.ORF"
    raw.write_bytes(contents)
    assert rp.read_raw_iso(raw) is None


def test_missing_raw_gives_none(tmp_path):
    assert rp.read_raw_iso(tmp_path / "nope.ORF") is None


def test_falls_back_to_paired_jpeg(tmp_path):
    raw = tmp_path / "a.CR3"
    raw.write_bytes(b"\0\0\0\x18ftypcrx ")
    jpg = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x8827] = 1600
    Image.new("RGB", (4, 4)).save(jpg, exif=exif)
    assert rp.read_iso(raw, jpg) == 1600
    assert rp.read_iso(raw, None) is None
    assert rp.read_jpeg_iso(tmp_path / "missing.jpg") is None


def _install_profiles(folder: Path) -> Path:
    folder.mkdir(parents=True)
    for band in ("Low", "Medium", "High"):
        (folder / f"Auto-Matched Curve - ISO {band}.pp3").write_text("[Version]\n")
    return folder


@pytest.mark.parametrize(
    ("exe", "profiles"),
    [
        ("usr/bin/rawtherapee-cli", "usr/share/rawtherapee/profiles"),
        ("RawTherapee/rawtherapee-cli.exe", "RawTherapee/profiles"),
        ("RT.app/Contents/MacOS/rawtherapee-cli", "RT.app/Contents/Resources/profiles"),
    ],
)
def test_finds_bundled_profiles_per_platform_layout(tmp_path, exe, profiles):
    expected = _install_profiles(tmp_path / profiles)
    assert rp.find_profiles_dir(str(tmp_path / exe)) == expected


def test_no_profiles_found(tmp_path):
    assert rp.find_profiles_dir(str(tmp_path / "bin" / "rawtherapee-cli")) is None


def _get(values=None):
    values = values or {}
    return lambda section, option: values.get(option)


def test_profile_args_pick_band_from_iso(tmp_path):
    profiles = _install_profiles(tmp_path / "share" / "rawtherapee" / "profiles")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    for iso, band in ((200, "Low"), (1600, "Medium"), (6400, "High")):
        raw = _tiff_raw(tmp_path / f"{iso}.ORF", iso, magic=b"RO")
        assert rp.profile_args(exe, raw, None, [], _get()) == [
            "-p",
            str(profiles / f"Auto-Matched Curve - ISO {band}.pp3"),
        ]


def test_profile_args_use_configured_thresholds(tmp_path):
    profiles = _install_profiles(tmp_path / "share" / "rawtherapee" / "profiles")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    raw = _tiff_raw(tmp_path / "a.ORF", 400, magic=b"RO")
    get = _get({"iso_medium_from": "400", "iso_high_from": "bogus"})
    assert rp.profile_args(exe, raw, None, [], get)[1].endswith("ISO Medium.pp3")
    assert profiles.is_dir()


@pytest.mark.parametrize("user_args", [["-p", "mine.pp3"], ["-d"], ["-s"], ["-S"]])
def test_user_profile_args_win(tmp_path, user_args):
    _install_profiles(tmp_path / "share" / "rawtherapee" / "profiles")
    raw = _tiff_raw(tmp_path / "a.ORF", 200, magic=b"RO")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    assert rp.profile_args(exe, raw, None, user_args, _get()) == []


@pytest.mark.parametrize("value", ["false", "0", "off", "No"])
def test_auto_profile_can_be_turned_off(tmp_path, value):
    _install_profiles(tmp_path / "share" / "rawtherapee" / "profiles")
    raw = _tiff_raw(tmp_path / "a.ORF", 200, magic=b"RO")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    assert rp.profile_args(exe, raw, None, [], _get({"auto_profile": value})) == []


def test_without_bundled_profiles_keeps_neutral_develop(tmp_path):
    raw = _tiff_raw(tmp_path / "a.ORF", 200, magic=b"RO")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    assert rp.profile_args(exe, raw, None, [], _get()) == []


def test_unknown_iso_uses_low(tmp_path):
    profiles = _install_profiles(tmp_path / "share" / "rawtherapee" / "profiles")
    raw = tmp_path / "a.ORF"
    raw.write_bytes(b"raw")
    exe = str(tmp_path / "bin" / "rawtherapee-cli")
    assert rp.profile_args(exe, raw, None, [], _get()) == [
        "-p",
        str(profiles / "Auto-Matched Curve - ISO Low.pp3"),
    ]
