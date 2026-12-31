"""Tone curves measured with a colour chart, remembered per camera.

"Use Color Chart" measures the tone curve of the camera's JPGs. It is kept in
``camera_curves.json`` in the app data folder under the camera model and
picture mode, and white balance on that camera's later photos goes through it
(faststack/imaging/wb_curve.py). Without one the default curve is used.
"""

import json
import logging
import os
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional

from faststack.imaging.camera_notes import CameraNotes, read_camera_notes
from faststack.imaging.wb_curve import DEFAULT_CURVE, Knots, parse_knots
from faststack.logging_setup import get_app_data_dir

log = logging.getLogger(__name__)

_FILE_NAME = "camera_curves.json"

_lock = threading.Lock()
_curves: Optional[Dict[str, Dict[str, Any]]] = None


def _path() -> Path:
    return get_app_data_dir() / _FILE_NAME


def _load_locked() -> Dict[str, Dict[str, Any]]:
    global _curves
    if _curves is None:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:
            log.warning("Could not read %s: %s", _FILE_NAME, e)
            data = {}
        _curves = {
            str(key): entry
            for key, entry in (data.items() if isinstance(data, dict) else ())
            if isinstance(entry, dict) and parse_knots(entry.get("curve")) is not None
        }
    return _curves


def curve_for_notes(notes: CameraNotes) -> Knots:
    """The curve to white balance a JPG with these camera notes through."""
    with _lock:
        curves = _load_locked()
        entry = curves.get(notes.curve_key)
        if entry is None and notes.model and not notes.picture_mode:
            # Focus stackers keep the model but not the maker note.
            same_camera = [
                curve
                for key, curve in curves.items()
                if key.startswith(f"{notes.model} / ")
            ]
            entry = max(same_camera, key=lambda c: str(c.get("date")), default=None)
    return parse_knots(entry["curve"]) if entry else DEFAULT_CURVE


def curve_for_exif(exif_reader) -> Knots:
    """The curve for a photo; ``exif_reader()`` returns its Pillow Exif.

    The EXIF is only read when there is a measured curve it could select.
    """
    with _lock:
        if not _load_locked():
            return DEFAULT_CURVE
    try:
        exif = exif_reader()
    except Exception as e:  # damaged EXIF must not stop the photo from opening
        log.debug("Could not read EXIF for the camera curve: %s", e)
        return DEFAULT_CURVE
    return curve_for_notes(read_camera_notes(exif))


def remember_curve(key: str, knots: Knots, photo: str) -> bool:
    """Keep a measured curve; False when it could not be written (it is
    still used until FastStack closes)."""
    global _curves
    if not key or parse_knots(knots) is None:
        return False
    path = _path()
    with _lock:
        known, _curves = _load_locked(), None
        # Read again: another FastStack window may have saved one meanwhile.
        curves = _curves = {**known, **_load_locked()}
        curves[key] = {
            "curve": [round(float(v), 4) for v in knots],
            "photo": photo,
            "date": date.today().isoformat(),
        }
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            temporary.write_text(json.dumps(curves, indent=1), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as e:
            log.warning("Could not save %s: %s", path, e)
            return False
    return True
