"""Dragging the saturation slider redraws one photo a step and saves once.

Every step used to rewrite faststack.ini (with an fsync) and, in saturation
mode, throw away all decoded photos and decode the ones around again.
"""

import pytest
from PySide6.QtCore import QCoreApplication, QElapsedTimer
from PySide6.QtWidgets import QApplication

import faststack.app as app_module
from faststack.imaging.cache import ByteLRUCache, build_cache_key


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    # AppController needs a GUI application; this file may run on its own.
    return QApplication.instance() or QApplication([])


class _Config:
    """Settings in memory, and what each save() would have written."""

    def __init__(self, mode):
        self.values = {("color", "mode"): mode}
        self.saved = []

    def set(self, section, key, value):
        self.values[section, key] = value

    def get(self, section, key, fallback=None):
        return self.values.get((section, key), fallback)

    getint = getfloat = getboolean = get

    def save(self):
        self.saved.append(self.values.get(("color", "saturation_factor")))
        return True


@pytest.fixture
def make_controller(app_controller, monkeypatch):
    def make(mode):
        config = _Config(mode)
        monkeypatch.setattr(app_module, "config", config)
        app_controller.current_index = 5
        return app_controller, config

    return make


def _wait(until, timeout_ms=3000):
    clock = QElapsedTimer()
    clock.start()
    while not until() and clock.elapsed() < timeout_ms:
        QCoreApplication.processEvents()


def _drag(controller):
    for step in range(60, 81):
        controller.set_saturation_factor(step / 100)


def test_a_drag_previews_every_step_and_saves_the_last(make_controller):
    controller, config = make_controller("saturation")
    generations = []
    controller.sync_ui_state.side_effect = lambda **_kw: generations.append(
        (controller.display_generation, config.get("color", "saturation_factor"))
    )

    _drag(controller)

    # Each step shows the photo anew, with that step's value...
    assert len({generation for generation, _ in generations}) == 21
    assert [value for _, value in generations][-1] == "0.8"
    # ...without the settings file or the photos around it.
    assert config.saved == []
    controller.image_cache.clear.assert_not_called()
    radii = [c.kwargs for c in controller.prefetcher.update_prefetch.call_args_list]
    assert radii == [{"radius_limit": 0}] * 21

    _wait(lambda: config.saved)

    assert config.saved == ["0.8"]
    controller.prefetcher.update_prefetch.assert_called_with(5)


def test_only_frames_of_the_final_value_are_kept(make_controller):
    controller, config = make_controller("saturation")
    controller.image_cache = ByteLRUCache(max_bytes=1000, size_of=len)
    before = controller.display_generation
    controller.image_cache[build_cache_key("a.jpg", before, "fast")] = b"old"

    controller.set_saturation_factor(0.7)
    now = controller.display_generation
    controller.image_cache[build_cache_key("a.jpg", now, "fast")] = b"new"
    _wait(lambda: config.saved)

    assert list(controller.image_cache.keys()) == [build_cache_key("a.jpg", now, "fast")]


def test_quitting_right_after_the_drag_saves_the_value(make_controller):
    controller, config = make_controller("saturation")
    _drag(controller)
    controller.shutdown_qt()
    assert "0.8" in config.saved
    assert not controller._saturation_settle_timer.isActive()


def test_other_color_modes_only_save(make_controller):
    controller, config = make_controller("none")
    _drag(controller)
    _wait(lambda: config.saved)
    assert config.saved == ["0.8"]
    controller.prefetcher.update_prefetch.assert_not_called()
