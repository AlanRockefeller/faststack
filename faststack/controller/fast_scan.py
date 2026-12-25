"""Accelerated browsing: holding Shift+Left / Shift+Right scans the folder.

Mixed into AppController (faststack/app.py); every method runs on the
controller instance, on the GUI thread.

Each key repeat used to be a separate ten-photo jump. A jump replaces the
photo the loupe is waiting for, and a decode takes longer than one repeat
interval (typically 50-150 ms against 33 ms), so every photo was superseded
before it could be shown: with nothing cached the screen stood still until the
keys were released, while the workers decoded the neighbours of photos that
had already been passed.

A scan separates how fast it travels from how fast photos can be decoded:

- The position follows the clock, ten photos per key-repeat interval, which is
  the speed the key repeat gave.
- Decodes are aimed at the photos the scan will have reached by the time they
  are done, one per free worker. Nothing is queued behind them, so requests
  cannot pile up, and none is cancelled, so each one yields a photo.
- Whenever a frame can be shown, the photo closest to the position that is
  decoded is shown. The position runs over photos that are not ready in time.

``current_index`` is always the photo on screen, so letting go stays on the
photo the user saw, and nothing decoded later can replace it.
"""

import logging
import math
import time
from typing import Optional

from PySide6.QtCore import (
    QObject,
    Slot,
)

from faststack.imaging.cache import (
    build_cache_key,
)

log = logging.getLogger(__name__)

# Photos per step, as for a single press of Shift+Left / Shift+Right.
FAST_SCAN_STRIDE = 10


class _FastScan:
    """One hold of Shift+arrow, from the first press to the release."""

    __slots__ = (
        "direction",
        "repeat_at",
        "origin",
        "in_flight",
        "misses",
        "warming",
        "repeats",
        "first_repeat_t",
        "last_repeat_t",
    )

    def __init__(self, direction: int, repeat_at: float, origin: int):
        self.direction = direction
        self.repeat_at = repeat_at  # when the key repeat sets in
        self.origin = origin  # where the scan starts counting from
        self.in_flight: dict[int, float] = {}  # index -> time submitted
        self.misses: dict[int, int] = {}  # index -> decodes without a photo
        self.warming = False
        self.repeats = 0
        self.first_repeat_t = 0.0
        self.last_repeat_t = 0.0

    def note_repeat(self, now: float) -> None:
        if self.repeats == 0:
            self.first_repeat_t = now
        self.repeats += 1
        self.last_repeat_t = now

    def repeat_interval_ms(self) -> Optional[int]:
        """The key-repeat interval seen during this hold, once it is certain."""
        if self.repeats < 10:
            return None
        seconds = (self.last_repeat_t - self.first_repeat_t) / (self.repeats - 1)
        return round(max(1000 / 60, min(seconds * 1000.0, 200.0)))


class FastScanMixin:
    # Decodes start this long before the key repeat sets in, so the first
    # photos are ready for it. A quick tap is over before that.
    _FAST_SCAN_WARMUP_S = 0.15
    # Steps decoded beyond the one that is due when a decode finishes. They
    # absorb uneven decode times, and bound the work wasted on release.
    _FAST_SCAN_LOOKAHEAD = 6
    # Zoomed in, frames are full resolution (60 MB for 20 MP).
    _FAST_SCAN_FULL_RES_DECODES = 3
    # A plain arrow repeat this soon after Shift went up belongs to letting go
    # of both keys, not to a new hold.
    _FAST_SCAN_RELEASE_GRACE_S = 0.15

    def _begin_fast_scan_hold(
        self,
        direction: int,
        *,
        source: Optional[QObject] = None,
        repeating: bool = False,
    ) -> None:
        """Jump ten photos now and keep scanning while the keys stay down.

        ``repeating`` says that the press is a key repeat, so the repeat delay
        is already over (Shift was added to a held arrow, or a refresh ended
        the scan under the keys).
        """
        if direction not in (-1, 1) or self._is_grid_view_active:
            return
        if (
            self._fast_scan is not None
            and self._fast_scan.direction == direction
            and self._navigation_hold_source is source
        ):
            self._fast_scan.note_repeat(time.perf_counter())
            return  # The timer owns the cadence.
        if self._held_navigation_direction:
            self._abandon_paced_navigation_state("navigation hold changed")

        before = self.current_index
        if direction > 0:
            self.next_image_by_10()
        else:
            self.prev_image_by_10()
        if self.current_index == before or not (
            self.display_ready and self._loupe_decode_allowed()
        ):
            return

        self._held_navigation_direction = direction
        self._navigation_hold_source = source
        self._last_navigation_direction = direction
        self._quality_decode_immediate_pending = False
        self._quality_decode_token += 1
        self._quality_decode_timer.stop()
        self.prefetcher.cancel_pending_cover_tasks()

        delay_s = 0.0 if repeating else self._navigation_repeat_delay_ms / 1000.0
        self._fast_scan = _FastScan(
            direction, time.perf_counter() + delay_s, self.current_index
        )
        self._fast_scan_timer.start(self._navigation_repeat_interval_ms)

    def _clear_fast_scan(self) -> None:
        scan = self._fast_scan
        self._fast_scan = None
        self._fast_scan_timer.stop()
        if scan is not None:
            # Qt knows the real repeat rate on Windows only; elsewhere it
            # reports a default. Use the measured one from the next scan on.
            interval_ms = scan.repeat_interval_ms()
            if interval_ms is not None:
                self._navigation_repeat_interval_ms = interval_ms

    def _end_fast_scan(self) -> None:
        """Settle on the photo on screen: full quality first, then neighbours."""
        scan = self._fast_scan
        self._clear_fast_scan()
        # A tap never got past the ordinary jump, which has done both already.
        self._prefetch_after_present = scan.warming
        self._restart_quality_decode_timer(immediate=scan.warming)
        if self._paced_present_gate is None:
            self._prefetch_after_fast_scan()

    def _prefetch_after_fast_scan(self) -> None:
        """Decode around the photo a scan stopped on, once it is on screen."""
        if not self._prefetch_after_present:
            return
        self._prefetch_after_present = False
        self._do_prefetch(
            self.current_index,
            is_navigation=True,
            direction=self._last_navigation_direction,
        )

    def _fast_scan_position(self, now: float) -> int:
        """The photo that is due at ``now``, whether or not it is decoded."""
        scan = self._fast_scan
        steps = 0
        if now >= scan.repeat_at:
            interval_s = self._navigation_repeat_interval_ms / 1000.0
            steps = 1 + int((now - scan.repeat_at) / interval_s)
        return self._fast_scan_index(scan.origin, steps)

    def _fast_scan_index(self, start: int, steps: int) -> int:
        target = start + self._fast_scan.direction * steps * FAST_SCAN_STRIDE
        return max(0, min(target, len(self.image_files) - 1))

    def _fast_scan_cached(self, index: int) -> bool:
        width, height, generation = self.get_display_info()
        path = self.image_files[index].path
        qualities = ("fast", "cover") if width > 0 and height > 0 else ("cover",)
        return any(
            build_cache_key(path, generation, quality) in self.image_cache
            for quality in qualities
        )

    @Slot()
    def _fast_scan_tick(self) -> None:
        """Show what is due and keep the workers on what comes next."""
        scan = self._fast_scan
        if scan is None:
            return
        if not self._loupe_decode_allowed() or not self.image_files:
            self._abandon_paced_navigation_state("fast scan left the loupe")
            return
        now = time.perf_counter()
        if now < scan.repeat_at - self._FAST_SCAN_WARMUP_S:
            return
        if not scan.warming:
            scan.warming = True
            # The photos between the steps are never shown; free the workers.
            self.prefetcher.update_prefetch(
                self.current_index, direction=scan.direction, radius_limit=0
            )
        if self.debug_cache:
            self._restart_nav_settle_timer()
        position = self._fast_scan_position(now)
        self._fast_scan_show(position)
        if self._fast_scan is scan:
            self._fast_scan_feed(position)

    def _fast_scan_show(self, position: int) -> None:
        """Show the decoded photo nearest to ``position`` that is still ahead."""
        if self._paced_present_gate is not None:
            return  # The previous photo has not reached the screen yet.
        direction = self._fast_scan.direction
        candidate = position
        while (candidate - self.current_index) * direction > 0:
            if self._fast_scan_cached(candidate):
                break
            # Only the ends of the list lie off the ten-photo grid.
            offset = abs(candidate - self._fast_scan.origin) % FAST_SCAN_STRIDE
            candidate -= direction * (offset or FAST_SCAN_STRIDE)
        else:
            return
        if self.debug_cache:
            self._seed_nav_record(candidate, direction=direction)
        else:
            self._nav_seq += 1
            self._current_nav_seq = self._nav_seq
        if not self._publish_paced_target(candidate, direction):
            # Pending edits could not be saved: stay on this photo.
            self._abandon_paced_navigation_state("fast scan was refused")

    def _fast_scan_feed(self, position: int) -> None:
        """Give each free worker the next photo the scan can still use."""
        scan = self._fast_scan
        slots, reserved = self.prefetcher.scan_capacity()
        if self.get_display_info()[0] <= 0:
            slots = min(slots, self._FAST_SCAN_FULL_RES_DECODES)
        interval_ms = self._navigation_repeat_interval_ms
        # Steps the scan advances while a decode runs.
        lead = max(1, math.ceil(self._fast_scan_decode_ms / interval_ms))
        previous = None
        for step in range(lead, lead + self._FAST_SCAN_LOOKAHEAD + 1):
            if len(scan.in_flight) >= slots:
                return
            index = self._fast_scan_index(position, step)
            if index == previous:
                return  # The end of the list.
            previous = index
            if (
                index == self.current_index
                or index in scan.in_flight
                or scan.misses.get(index, 0) > 1
                or self._fast_scan_cached(index)
            ):
                continue
            future = self.prefetcher.submit_scan_frame(index, reserved=reserved)
            if future is None:
                return
            scan.in_flight[index] = time.perf_counter()

            def _on_done(_future, *, owner=scan, done_index=index):
                try:
                    self._fastScanFrameDecoded.emit((owner, done_index))
                except RuntimeError:
                    pass  # Controller already destroyed at shutdown.

            future.add_done_callback(_on_done)

    @Slot(object)
    def _on_fast_scan_frame_decoded(self, payload) -> None:
        scan, index = payload
        started = scan.in_flight.pop(index, None)
        if self._fast_scan is not scan or index >= len(self.image_files):
            return  # Decoded for a scan that is over: it stays in the cache.
        now = time.perf_counter()
        if self._fast_scan_cached(index):
            if started is not None:
                elapsed_ms = (now - started) * 1000.0
                self._fast_scan_decode_ms += 0.2 * (
                    elapsed_ms - self._fast_scan_decode_ms
                )
        else:
            # Unreadable, or only discarded because the zoom changed or the photo
            # was a neighbour no longer wanted: the second try tells.
            scan.misses[index] = scan.misses.get(index, 0) + 1
        self._fast_scan_advance(now)

    def _fast_scan_advance(self, now: float) -> None:
        """A decode finished or a frame was presented: use it without delay."""
        scan = self._fast_scan
        position = self._fast_scan_position(now)
        self._fast_scan_show(position)
        if self._fast_scan is scan:
            self._fast_scan_feed(position)
