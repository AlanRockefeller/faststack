"""Holding Shift+arrow must keep showing photos, however slow the decoding is."""

import threading
import types
from concurrent.futures import Future
from pathlib import Path

import pytest
from PIL import Image

from faststack.controller import fast_scan
from faststack.controller.fast_scan import FastScanMixin
from faststack.imaging.cache import build_cache_key
from faststack.imaging.prefetch import Prefetcher

TICK_MS = 33


class _Timer:
    def __init__(self):
        self.active = False

    def start(self, _interval=None):
        self.active = True

    def stop(self):
        self.active = False


class _Prefetcher:
    """Decodes take ``decode_ms`` of the fake clock on ``workers`` workers."""

    def __init__(self, viewer, workers, decode_ms):
        self.viewer = viewer
        self.workers = workers
        self.decode_ms = decode_ms
        self.running = []  # (done at, index, future)
        self.submitted = []
        self.max_running = 0

    def scan_capacity(self):
        return self.workers, False

    def submit_scan_frame(self, index, *, reserved=False):
        future = Future()
        self.running.append((self.viewer.clock.now + self.decode_ms / 1000, index, future))
        self.submitted.append(index)
        self.max_running = max(self.max_running, len(self.running))
        return future

    def finish_due(self):
        due = [job for job in self.running if job[0] <= self.viewer.clock.now + 1e-9]
        self.running = [job for job in self.running if job not in due]
        for _done_at, index, future in due:
            if index not in self.viewer.unreadable:
                self.viewer.cache(index)
            future.set_result(None)

    def update_prefetch(self, *_args, **_kwargs):
        pass

    def cancel_pending_cover_tasks(self):
        pass


class _Viewer(FastScanMixin):
    """The parts of AppController a scan touches, with a clock of its own."""

    def __init__(self, clock, count, workers, decode_ms):
        self.clock = clock
        self.image_files = [
            types.SimpleNamespace(path=Path(f"/photos/{i:05d}.jpg")) for i in range(count)
        ]
        self.image_cache = {}
        self.unreadable = set()
        self.prefetcher = _Prefetcher(self, workers, decode_ms)
        self.current_index = 0
        self.display_ready = True
        self.debug_cache = False
        self.shown = []  # (time, index)
        self.settled = []
        self._is_grid_view_active = False
        self._held_navigation_direction = 0
        self._navigation_hold_source = None
        self._last_navigation_direction = 1
        self._navigation_repeat_delay_ms = 500
        self._navigation_repeat_interval_ms = TICK_MS
        self._quality_decode_immediate_pending = False
        self._quality_decode_token = 0
        self._quality_decode_timer = _Timer()
        self._paced_present_gate = None
        self._prefetch_after_present = False
        self._nav_seq = self._current_nav_seq = 0
        self._fast_scan = None
        self._fast_scan_timer = _Timer()
        self._fast_scan_decode_ms = 100.0
        self._fastScanFrameDecoded = types.SimpleNamespace(
            emit=self._on_fast_scan_frame_decoded
        )

    def cache(self, index):
        path = self.image_files[index].path
        self.image_cache[build_cache_key(path, 1, "fast")] = object()

    def get_display_info(self):
        return 800, 600, 1

    def _loupe_decode_allowed(self):
        return True

    def next_image_by_10(self):
        self.current_index = min(self.current_index + 10, len(self.image_files) - 1)

    def prev_image_by_10(self):
        self.current_index = max(self.current_index - 10, 0)

    def _publish_paced_target(self, index, _direction):
        self.current_index = index
        self.shown.append((self.clock.now, index))
        return True

    def _abandon_paced_navigation_state(self, _reason):
        self._clear_fast_scan()
        self._held_navigation_direction = 0

    def _restart_quality_decode_timer(self, *, immediate=False):
        self.settled.append((self.current_index, immediate))

    def _do_prefetch(self, *_args, **_kwargs):
        pass

    def hold(self, seconds):
        for _ in range(round(seconds * 1000 / TICK_MS)):
            self.clock.now += TICK_MS / 1000
            self.prefetcher.finish_due()
            if self._fast_scan_timer.active:
                self._fast_scan_tick()

    def release(self):
        self._held_navigation_direction = 0
        self._end_fast_scan()


@pytest.fixture
def viewer(monkeypatch):
    def make(count=3000, workers=4, decode_ms=100, start=0):
        clock = types.SimpleNamespace(now=100.0)
        monkeypatch.setattr(
            fast_scan, "time", types.SimpleNamespace(perf_counter=lambda: clock.now)
        )
        made = _Viewer(clock, count, workers, decode_ms)
        made.current_index = start
        return made

    return make


@pytest.mark.parametrize("direction", [1, -1])
def test_photos_are_shown_although_a_decode_outlasts_the_key_repeat(viewer, direction):
    # The bug: with nothing cached, no photo appeared until the keys were let go.
    v = viewer(workers=2, decode_ms=150, start=1500)
    v._begin_fast_scan_hold(direction)
    v.hold(3.5)

    times = [t for t, _ in v.shown]
    # Two workers at 150 ms can decode 13 photos per second.
    assert len(v.shown) >= 30
    assert max(b - a for a, b in zip(times, times[1:])) <= 0.25
    # Still about ten photos per key repeat: 3 s at 30 per second.
    assert abs(v.current_index - 1500) >= 800
    indices = [i for _, i in v.shown]
    assert indices == sorted(indices, reverse=direction < 0)


def test_every_step_is_shown_when_the_machine_keeps_up(viewer):
    v = viewer(workers=8, decode_ms=60)
    v._begin_fast_scan_hold(1)
    v.hold(2.5)
    indices = [i for _, i in v.shown]
    assert len(indices) >= 55
    assert {b - a for a, b in zip(indices, indices[1:])} == {10}


def test_requests_do_not_pile_up(viewer):
    v = viewer(workers=3, decode_ms=900)
    v._begin_fast_scan_hold(1)
    v.hold(5)
    assert v.prefetcher.max_running == 3
    assert len(v.prefetcher.submitted) == len(set(v.prefetcher.submitted))
    assert v.shown


def test_letting_go_stays_on_the_photo_on_screen(viewer):
    v = viewer()
    v._begin_fast_scan_hold(1)
    v.hold(1.5)
    on_screen = v.shown[-1][1]
    v.release()
    v.hold(1.0)  # decodes under way still finish
    assert v.current_index == on_screen == v.shown[-1][1]
    assert v.settled == [(on_screen, True)]  # full quality, without a wait
    assert not v._fast_scan_timer.active


def test_a_tap_is_one_jump_and_decodes_nothing_extra(viewer):
    v = viewer()
    v._begin_fast_scan_hold(1)
    v.hold(0.2)
    v.release()
    assert v.current_index == 10
    assert v.prefetcher.submitted == []


def test_a_scan_ends_on_the_last_photo(viewer):
    v = viewer(count=237)
    v._begin_fast_scan_hold(1)
    v.hold(3)
    assert v.current_index == 236


def test_a_scan_ends_on_the_last_photo_when_decodes_are_slow(viewer):
    # Every worker is still busy when the position gets to the end of the list.
    v = viewer(count=237, workers=3, decode_ms=900)
    v._begin_fast_scan_hold(1)
    v.hold(4)
    assert v.current_index == 236
    assert v.prefetcher.submitted.count(236) == 1


def test_unreadable_photos_are_passed_over(viewer):
    v = viewer()
    v.unreadable = set(range(100, 200, 10))
    v._begin_fast_scan_hold(1)
    v.hold(2)
    assert v.current_index > 200
    assert max(v.prefetcher.submitted.count(i) for i in v.unreadable) <= 2


def test_a_photo_whose_decode_was_discarded_is_tried_again(viewer):
    # As when the zoom changes under a running decode.
    v = viewer(count=237)
    v.unreadable = {236}
    v._begin_fast_scan_hold(1)
    while v.prefetcher.submitted.count(236) < 2:
        v.hold(TICK_MS / 1000)
    v.unreadable.clear()
    v.hold(1)
    assert v.current_index == 236


def test_the_next_photo_waits_until_the_last_one_was_presented(viewer):
    v = viewer(decode_ms=30)
    v._begin_fast_scan_hold(1)
    v.hold(1)
    v._paced_present_gate = {"seq": 1}
    count = len(v.shown)
    v.hold(0.2)
    assert len(v.shown) == count
    v._paced_present_gate = None
    v._fast_scan_advance(v.clock.now)
    # It catches up with the position instead of replaying what was missed.
    assert len(v.shown) == count + 1
    assert v.shown[-1][1] - v.shown[-2][1] >= 60


def test_the_measured_key_repeat_sets_the_speed_of_the_next_scan(viewer):
    v = viewer()
    v._begin_fast_scan_hold(1)
    for _ in range(20):
        v.clock.now += 0.025
        v._begin_fast_scan_hold(1, repeating=True)
    v.release()
    assert v._navigation_repeat_interval_ms == 25


def test_a_scan_keeps_a_neighbours_decode_that_was_already_running(tmp_path):
    files = []
    for i in range(12):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (64, 48), (i, 0, 0)).save(path)
        files.append(types.SimpleNamespace(path=path))
    running, go_on = threading.Event(), threading.Event()
    cached = []

    def cache_contains(_key):
        running.set()
        go_on.wait(10)
        return False

    prefetcher = Prefetcher(
        files,
        lambda key, *_args, **_kwargs: cached.append(key),
        prefetch_radius=2,
        get_display_info=lambda: (32, 24, 1),
        cache_contains=cache_contains,
    )
    try:
        prefetcher._active_window = {11}
        started = prefetcher.submit_task(11, prefetcher.generation, window_bound=True)
        assert running.wait(10)
        prefetcher.update_prefetch(10, direction=1, radius_limit=0)
        assert 11 not in prefetcher._active_window
        assert prefetcher.submit_scan_frame(11) is started
        go_on.set()
        assert started.result(10) is not None
        assert build_cache_key(files[11].path, 1, "fast") in cached
    finally:
        go_on.set()
        prefetcher.shutdown()
