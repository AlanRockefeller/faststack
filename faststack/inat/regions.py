"""The US state or Canadian province a point is in, asked of iNaturalist.

MycoMap Vision's names for other life can weigh which species occur in a state
or province. It takes the two-letter code and does not read coordinates.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from faststack.inat.http import HttpClient
from faststack.inat.inat_client import BASE_URL

log = logging.getLogger(__name__)

_TIMEOUT_S = 15.0
_BOX_DEGREES = 0.0001  # about 10 m: the lookup takes a box, not a point

# iNaturalist's ids of its standard places.
_CODES = {
    # United States
    6: "AK", 19: "AL", 36: "AR", 40: "AZ", 14: "CA", 34: "CO", 49: "CT", 5: "DC",
    4: "DE", 21: "FL", 23: "GA", 11: "HI", 24: "IA", 22: "ID", 35: "IL", 20: "IN",
    25: "KS", 26: "KY", 27: "LA", 2: "MA", 39: "MD", 17: "ME", 29: "MI", 38: "MN",
    28: "MO", 37: "MS", 16: "MT", 30: "NC", 13: "ND", 3: "NE", 41: "NH", 51: "NJ",
    9: "NM", 50: "NV", 48: "NY", 31: "OH", 12: "OK", 10: "OR", 42: "PA", 8: "RI",
    43: "SC", 44: "SD", 45: "TN", 18: "TX", 52: "UT", 7: "VA", 47: "VT", 46: "WA",
    32: "WI", 33: "WV", 15: "WY",
    # Canada
    6834: "AB", 7085: "BC", 7590: "MB", 7587: "NB", 7289: "NL", 6853: "NS",
    9079: "NT", 13335: "NU", 6883: "ON", 9116: "PE", 13336: "QC", 7953: "SK",
    13337: "YT",
}

_cache: dict[tuple[float, float], Optional[str]] = {}
_cache_lock = threading.Lock()


def region_code(lat: float, lon: float, http: HttpClient) -> Optional[str]:
    """Two-letter code for a point; None outside both countries or when the
    lookup fails (an identification is still worth having without it)."""
    key = (round(lat, 3), round(lon, 3))  # about 100 m: one lookup per site
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    try:
        data = http.request(
            "GET",
            f"{BASE_URL}/places/nearby",
            query={
                "nelat": f"{lat + _BOX_DEGREES:.6f}",
                "nelng": f"{lon + _BOX_DEGREES:.6f}",
                "swlat": f"{lat - _BOX_DEGREES:.6f}",
                "swlng": f"{lon - _BOX_DEGREES:.6f}",
            },
            timeout=_TIMEOUT_S,
        )
        code = _code_from_places(data)
    except Exception as exc:  # noqa: BLE001 - never fail an identification
        log.warning("Could not look up the state or province: %s", exc)
        return None
    with _cache_lock:
        _cache[key] = code
    return code


def _code_from_places(data: Any) -> Optional[str]:
    """The one state or province the places found are, or lie in.

    A county counts through the places above it, because the outline of a state
    can miss a town at its border that the county's outline has.
    """
    found = set()
    for place in data["results"]["standard"]:
        for place_id in (place.get("id"), *(place.get("ancestor_place_ids") or ())):
            if place_id in _CODES:
                found.add(_CODES[place_id])
    return found.pop() if len(found) == 1 else None
