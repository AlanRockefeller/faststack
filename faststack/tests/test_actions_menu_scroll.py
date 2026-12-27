"""Every item of the Actions menu can be reached in a small window.

The menu is taller than the default 800 px window. Qt shrinks a menu to fit but
does not scroll it, so the items at the end (Improve Stack, Thumbnail View) were
cut off, and about half of them were at the minimum window height.

The window is loaded for real (offscreen) in a child process, so a Qt GUI
application never shares a process with the other tests' Qt objects.
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

QML = Path(__file__).resolve().parents[1] / "qml" / "Main.qml"

_PROBE = textwrap.dedent(
    r"""
    import json, sys, time
    from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, Qt, QUrl, Slot
    from PySide6.QtGui import QGuiApplication, QWheelEvent
    from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
    from PySide6.QtQuick import QQuickItem, QQuickWindow  # noqa: F401 (registers types)
    from PySide6.QtTest import QTest

    QCoreApplication.setOrganizationName("faststack-menu-test")
    QCoreApplication.setApplicationName("faststack-menu-test")
    app = QGuiApplication(sys.argv)

    class Controller(QObject):
        @Slot(str)
        def markStartup(self, name):
            pass

    controller = Controller()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("uiState", None)
    engine.rootContext().setContextProperty("controller", controller)
    engine.load(QUrl.fromLocalFile(sys.argv[1]))
    window = engine.rootObjects()[0]
    window.setProperty("visible", True)
    window.setProperty("height", int(sys.argv[2]))

    def settle(seconds=0.4):  # longer than the menu's open and close animations
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()

    def js(text):
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window, text)
        value = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return value[0] if isinstance(value, tuple) else value

    def walk(item):
        for child in item.childItems():
            yield child
            yield from walk(child)

    def open_menu():
        js("actionsMenu.popup(200, 32)")
        settle()

    def items():
        return [i for i in walk(js("actionsMenu.contentItem"))
                if i.isVisible() and i.inherits("QQuickItemDelegate")]

    def middle(item):
        return item.mapToScene(QPointF(item.width() / 2, item.height() / 2))

    settle()
    open_menu()
    view = js("actionsMenu.contentItem")
    last = items()[-1]
    result = {"height": window.height(), "items": len(items())}
    # Turn the wheel, as a user would, as far as it goes.
    for _ in range(20):
        # QTest.wheelEvent needs Qt 6.8.
        spot = QPointF(300, window.height() / 2)
        app.sendEvent(window, QWheelEvent(
            spot, window.mapToGlobal(spot), QPoint(), QPoint(0, -120),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        settle(0.02)
    # No wait here: a click right after the wheel has to work too.
    bottom = last.mapToScene(QPointF(0, last.height())).y()
    result["lastItemBottom"] = bottom
    result["scrollBar"] = view.property("overflows")
    clicked = []
    last.clicked.connect(lambda: clicked.append(1))
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, middle(last).toPoint())
    settle()
    result["lastItemClicks"] = len(clicked)

    open_menu()
    result["reopenedAt"] = view.property("contentY")
    # A submenu opened from near the bottom stays in the window.
    js(f"sortSubMenu.popupAt(actionsMenu.contentItem, 200, {window.height() - 60})")
    settle()
    result["submenuBottom"] = js("sortSubMenu.y + sortSubMenu.height")
    print("RESULT " + json.dumps(result))
    """
)


@pytest.mark.parametrize("height", [1000, 800, 500])
def test_the_end_of_the_actions_menu_can_be_reached(tmp_path, height):
    script = tmp_path / "probe.py"
    script.write_text(_PROBE, encoding="utf-8")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QUICK_CONTROLS_STYLE"] = "Material"
    # The window's Settings must not touch the developer's real config.
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    env["HOME"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(script), str(QML), str(height)],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    lines = [x for x in proc.stdout.splitlines() if x.startswith("RESULT ")]
    assert lines, f"probe gave no result\n{proc.stdout}\n{proc.stderr[-4000:]}"
    result = json.loads(lines[0][len("RESULT ") :])

    assert result["height"] == height
    assert result["items"] >= 20
    assert result["lastItemBottom"] <= height
    assert result["lastItemClicks"] == 1
    assert result["scrollBar"] == (height < 900)
    assert result["reopenedAt"] == 0
    assert result["submenuBottom"] <= height
