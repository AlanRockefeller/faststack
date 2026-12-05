"""Guess where photos without GPS were taken, from GPS fixes the same day.

A camera with its GPS off (or one that lost the fix for a while) still knows
the time. Other photos with GPS from that day - in the batch, beside it in
its folder, or the user's own iNaturalist observations - say where the user
was before and after. Between two of them the spot is interpolated by time;
with only one, that one is used, less precisely the further away in time it
is. Fixes far apart in place for the time between them mean the user drove:
no point between them is guessed, only the nearer one is offered, unticked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Sequence

from faststack.inat.grouping import haversine_m

# How far someone looking for fungi plausibly strays per second from where a
# fix put them, and the fastest they walk: further apart than walking covers
# means they drove between the two fixes.
DRIFT_M_PER_S = 0.3
WALK_M_PER_S = 1.5
# Slack on top of walking: two fixes at one parking area are not a drive.
DRIVE_SLACK_M = 500.0
# A fix further than this from the photos (in time) is not used.
MAX_GAP_S = 6 * 3600
MIN_ACCURACY_M = 25
# Guesses at least this good are ticked in the dialog to start with.
CONFIDENT_M = 1000


@dataclass(frozen=True)
class Fix:
    """A place the user was at a moment (local wall-clock time)."""

    time: datetime
    lat: float
    lon: float
    label: str  # "IMG_1234.ORF", "your iNaturalist observation of Amanita"
    accuracy_m: float = 10.0
    # An observation whose time was sent as a bare camera-style string: it
    # may be a camera's clock rather than local time.
    camera_clock: bool = False


@dataclass(frozen=True)
class Guess:
    lat: float
    lon: float
    accuracy_m: int
    explanation: str
    confident: bool
    used: tuple[Fix, ...] = ()  # the fixes it rests on


def _round_accuracy(meters: float) -> int:
    meters = max(float(MIN_ACCURACY_M), meters)
    step = 5 if meters < 100 else (25 if meters < 1000 else 100)
    return int(round(meters / step) * step)


def _fmt_gap(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return "at the same time"
    if minutes < 90:
        return f"{minutes} min"
    hours = seconds / 3600
    return f"{hours:.1f} h"


def _fmt_distance(meters: float) -> str:
    return f"{meters / 1000:.1f} km" if meters >= 1000 else f"{round(meters)} m"


def _side(fix: Fix, when: datetime) -> str:
    gap = abs((when - fix.time).total_seconds())
    span = _fmt_gap(gap)
    if span == "at the same time":
        return f"{fix.label} ({fix.time:%H:%M}, at the same time)"
    side = "before" if fix.time <= when else "after"
    return f"{fix.label} ({fix.time:%H:%M}, {span} {side})"


def _one_sided(fix: Fix, when: datetime, prefix: str = "") -> Guess:
    gap = abs((when - fix.time).total_seconds())
    accuracy = _round_accuracy(fix.accuracy_m + DRIFT_M_PER_S * gap)
    return Guess(
        lat=fix.lat,
        lon=fix.lon,
        accuracy_m=accuracy,
        explanation=prefix + "Where " + _side(fix, when) + " was taken",
        confident=not prefix and accuracy <= CONFIDENT_M,
        used=(fix,),
    )


def guess_location(when: datetime, fixes: Iterable[Fix]) -> Optional[Guess]:
    """Where the user probably was at ``when`` (local time); None when no
    fix that day is close enough in time."""
    usable = [
        f
        for f in fixes
        if f.time.date() == when.date()
        and abs((when - f.time).total_seconds()) <= MAX_GAP_S
    ]
    before = max(
        (f for f in usable if f.time <= when), key=lambda f: f.time, default=None
    )
    after = min(
        (f for f in usable if f.time >= when), key=lambda f: f.time, default=None
    )
    if before is None and after is None:
        return None
    if before is None or after is None:
        return _one_sided(before or after, when)
    gap_before = (when - before.time).total_seconds()
    gap_after = (after.time - when).total_seconds()
    if gap_before <= 60 or gap_after <= 60 or before is after:
        nearest = before if gap_before <= gap_after else after
        return _one_sided(nearest, when)
    apart = haversine_m(before.lat, before.lon, after.lat, after.lon)
    if apart > WALK_M_PER_S * (gap_before + gap_after) + DRIVE_SLACK_M:
        # They travelled between the two: nowhere in between is likely.
        nearest = before if gap_before <= gap_after else after
        return _one_sided(
            nearest,
            when,
            prefix=f"Travelled {_fmt_distance(apart)} between the nearest fixes. ",
        )
    share = gap_before / (gap_before + gap_after)
    lat = before.lat + (after.lat - before.lat) * share
    lon = before.lon + (after.lon - before.lon) * share
    # The route between the two is unknown: the further apart they are, the
    # further from the straight line the photos may have been taken.
    accuracy = _round_accuracy(
        max(before.accuracy_m, after.accuracy_m)
        + DRIFT_M_PER_S * min(gap_before, gap_after)
        + apart * min(share, 1 - share)
    )
    return Guess(
        lat=lat,
        lon=lon,
        accuracy_m=accuracy,
        explanation=(
            f"Between {_side(before, when)} and {_side(after, when)}, "
            f"{_fmt_distance(apart)} apart"
        ),
        confident=accuracy <= CONFIDENT_M,
        used=(before, after),
    )


def middle_time(times: Sequence[datetime]) -> Optional[datetime]:
    """The middle of the span ``times`` cover."""
    if not times:
        return None
    lo, hi = min(times), max(times)
    return lo + (hi - lo) / 2
