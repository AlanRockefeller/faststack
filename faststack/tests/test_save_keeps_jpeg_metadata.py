"""Saving an edit keeps the JPG's XMP and its color resolution.

Both were lost on every editor save: the XMP (ratings, keywords, captions) was
not carried over at all, and Pillow's default turned a 4:4:4 JPG into 4:2:0.
"""

import hashlib
import io
import time

import numpy as np
import pytest
from PIL import Image, JpegImagePlugin

from faststack.imaging.editor import ImageEditor, _upright_xmp

MAIN = b"http://ns.adobe.com/xap/1.0/\x00"
EXTENDED = b"http://ns.adobe.com/xmp/extension/\x00"
PACKET = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
    b'xmlns:tiff="http://ns.adobe.com/tiff/1.0/" '
    b'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    b'xmp:Rating="4" tiff:Orientation="6"><dc:subject>Mycena</dc:subject>'
    b"</rdf:Description></rdf:RDF></x:xmpmeta>"
)

# One edit per way of saving: the two 8-bit fast paths and the float export.
FLOAT = ("save_image", {"brightness": 0.1})
LEVELS = ("save_image_uint8_levels", {"blacks": -0.05})
WHITE_BALANCE = ("save_image_uint8_white_balance", {"white_balance_by": 0.2})
SAVES = pytest.mark.parametrize(
    "save", [FLOAT, LEVELS, WHITE_BALANCE], ids=["float", "levels", "wb"]
)


def _segment(data: bytes) -> bytes:
    return b"\xff\xe1" + (len(data) + 2).to_bytes(2, "big") + data


def _write_jpg(path, *, sampling=0, xmp=(MAIN + PACKET,), orientation=None):
    pixels = np.random.default_rng(3).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    options = {"quality": 95, "subsampling": sampling}
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif.tobytes()
    if xmp:
        options["extra"] = b"".join(_segment(data) for data in xmp)
    Image.fromarray(pixels).save(path, "JPEG", **options)


def _xmp(path) -> list[bytes]:
    with Image.open(path) as img:
        return [d for n, d in img.applist if n == "APP1" and d.startswith(b"http:")]


def _sampling(path) -> int:
    with Image.open(path) as img:
        return JpegImagePlugin.get_sampling(img)


def _edit(path, save, **more):
    method, edits = save
    editor = ImageEditor()
    assert editor.load_image(str(path))
    for key, value in {**edits, **more}.items():
        editor.set_edit_param(key, value)
    saved = getattr(editor, method)()
    assert saved is not None
    return saved


@SAVES
def test_saving_keeps_xmp(tmp_path, save):
    path = tmp_path / "a.jpg"
    long_part = EXTENDED + b"0" * 60_000
    _write_jpg(path, xmp=(MAIN + PACKET, long_part))

    _, backup = _edit(path, save)

    main, extended = _xmp(path)
    assert b'xmp:Rating="4"' in main and b"Mycena" in main
    assert extended == long_part
    # The saved pixels are upright, and some viewers go by the XMP.
    assert b'tiff:Orientation="1"' in main
    assert b'tiff:Orientation="6"' in _xmp(backup)[0]


@SAVES
@pytest.mark.parametrize("sampling", [0, 1, 2], ids=["444", "422", "420"])
def test_saving_keeps_the_color_resolution(tmp_path, save, sampling):
    path = tmp_path / "a.jpg"
    _write_jpg(path, sampling=sampling, xmp=())
    _edit(path, save)
    assert _sampling(path) == sampling
    assert _xmp(path) == []


def test_422_turned_a_quarter_keeps_all_of_its_color(tmp_path):
    turned = tmp_path / "turned.jpg"
    _write_jpg(turned, sampling=1, xmp=())
    _edit(turned, FLOAT, rotation=90)
    assert _sampling(turned) == 0
    with Image.open(turned) as img:
        assert img.size == (48, 64)

    # Stored sideways, as cameras do for a portrait: the save makes it upright.
    portrait = tmp_path / "portrait.jpg"
    _write_jpg(portrait, sampling=1, orientation=6, xmp=())
    _edit(portrait, FLOAT)
    assert _sampling(portrait) == 0

    # Turned back to how it is stored, 4:2:2 fits again.
    _write_jpg(portrait, sampling=1, orientation=6, xmp=())
    _edit(portrait, FLOAT, rotation=90)
    assert _sampling(portrait) == 1


def test_saving_again_from_the_backup_uses_the_tags_of_the_current_file(tmp_path):
    """After a save the pixels come from the backup; a rating added since then
    is only in the current file."""
    path = tmp_path / "a.jpg"
    backup = tmp_path / "a-backup.jpg"
    _write_jpg(backup, sampling=0)
    _write_jpg(path, sampling=2, xmp=(MAIN + PACKET.replace(b'"4"', b'"5"'),))
    editor = ImageEditor()
    assert editor.load_image(str(backup))
    editor.current_filepath = path
    editor.set_edit_param("brightness", 0.1)

    editor.save_image()

    assert b'xmp:Rating="5"' in _xmp(path)[0]
    assert _sampling(path) == 0


def test_saving_brings_back_xmp_an_older_version_dropped(tmp_path):
    path = tmp_path / "a.jpg"
    backup = tmp_path / "a-backup.jpg"
    _write_jpg(backup)
    _write_jpg(path, xmp=())
    editor = ImageEditor()
    assert editor.load_image(str(backup))
    editor.current_filepath = path
    editor.set_edit_param("brightness", 0.1)

    editor.save_image()

    assert b'xmp:Rating="4"' in _xmp(path)[0]


def test_grayscale_jpg_still_saves(tmp_path):
    path = tmp_path / "gray.jpg"
    buffer = io.BytesIO()
    Image.new("L", (32, 24), 90).save(buffer, "JPEG")
    path.write_bytes(buffer.getvalue())
    _edit(path, FLOAT)
    with Image.open(path) as img:
        assert img.size == (32, 24)


TIFF_NS = b'xmlns:%s="http://ns.adobe.com/tiff/1.0/"'


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b'<d %s tiff:Orientation="6"/>', b'<d %s tiff:Orientation="1"/>'),
        (
            b"<d %s><tiff:Orientation>8</tiff:Orientation></d>",
            b"<d %s><tiff:Orientation>1</tiff:Orientation></d>",
        ),
        # Text that only looks like the property.
        (b'<d %s><c>tiff:Orientation="6"</c></d>', None),
        (b"<d %s c='tiff:Orientation=\"6\"'/>", None),
        (b'<d %s><!-- <e tiff:Orientation="6"/> --></d>', None),
    ],
)
def test_only_the_orientation_property_changes(before, after):
    packet = before % (TIFF_NS % b"tiff")
    assert _upright_xmp(packet) == (packet if after is None else after % TIFF_NS % b"tiff")


def test_the_orientation_is_found_under_another_prefix():
    packet = b"<d " + TIFF_NS % b"t" + b" t:Orientation='6' u:Orientation='6'/>"
    assert _upright_xmp(packet) == packet.replace(b" t:Orientation='6'", b" t:Orientation='1'")


def test_the_orientation_is_found_in_the_default_namespace():
    packet = (
        b'<d Orientation="6"><Orientation '
        b'xmlns="http://ns.adobe.com/tiff/1.0/">6</Orientation></d>'
    )
    assert _upright_xmp(packet) == packet.replace(b">6<", b">1<")


@pytest.mark.parametrize(
    "reference",
    [
        b'<d xmpNote:HasExtendedXMP="%s"/>',
        b"<d><xmpNote:HasExtendedXMP>%s</xmpNote:HasExtendedXMP></d>",
        b'<n:HasExtendedXMP xmlns:n="http://ns.adobe.com/xmp/note/">%s</n:HasExtendedXMP>',
    ],
    ids=["attribute", "element", "element-with-attributes"],
)
def test_orientation_split_between_extended_xmp_parts(tmp_path, reference):
    digest = hashlib.md5(PACKET).hexdigest().upper().encode()
    cut = PACKET.index(b"Orientation") + 4
    size = len(PACKET).to_bytes(4, "big")
    parts = [
        EXTENDED + digest + size + start.to_bytes(4, "big") + data
        for start, data in ((0, PACKET[:cut]), (cut, PACKET[cut:]))
    ]
    main = MAIN + reference % digest + b"<c>" + digest + b"</c>"
    path = tmp_path / "a.jpg"
    _write_jpg(path, xmp=(main, parts[1], parts[0]))

    _edit(path, FLOAT)

    main, second, first = _xmp(path)
    packet = first[75:] + second[75:]
    assert packet == PACKET.replace(b'Orientation="6"', b'Orientation="1"')
    new_digest = hashlib.md5(packet).hexdigest().upper().encode()
    assert first[35:67] == second[35:67] == new_digest
    assert main == MAIN + reference % new_digest + b"<c>" + digest + b"</c>"


def test_long_names_in_the_xmp_do_not_stall_the_save():
    long = b"n" * 60_000
    tiff = TIFF_NS % b"tiff"
    packet = b"<" + long + b" " + long + b" " + tiff + b' tiff:Orientation="6"/>'
    packet += b"xmlns:" * 10_000
    start = time.perf_counter()
    assert b'tiff:Orientation="1"' in _upright_xmp(packet)
    assert time.perf_counter() - start < 10  # it took minutes
