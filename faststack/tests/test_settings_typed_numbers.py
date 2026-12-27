"""A number typed in Settings counts when Save is clicked without pressing Enter.

The cache size and the spin boxes take their text over when the field loses the
focus. On macOS a click does not give a button the focus (Qt sets its
focusPolicy to TabFocus there), so the typed number was dropped. The test gives
the Save button that policy; the rest of macOS is not imitated.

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

QML = Path(__file__).resolve().parents[1] / "qml" / "SettingsDialog.qml"

_PROBE = textwrap.dedent(
    r"""
    import json, re, sys
    from pathlib import Path
    from PySide6.QtCore import QPointF, Qt, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
    from PySide6.QtQuick import QQuickItem, QQuickWindow  # noqa: F401 (registers types)
    from PySide6.QtTest import QTest

    app = QGuiApplication(sys.argv)
    qml = Path(sys.argv[1])
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("uiState", None)
    engine.rootContext().setContextProperty("controller", None)
    engine.load(QUrl.fromLocalFile(str(qml)))
    window = engine.rootObjects()[0]

    def js(text):
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window, text)
        value = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return value[0] if isinstance(value, tuple) else value

    def settle():
        for _ in range(20):
            app.processEvents()

    # Stands in for UIState: it only records what the dialog saves.
    setters = sorted(set(re.findall(r"state\.(set_\w+)\(", qml.read_text(encoding="utf-8"))))
    js("uiStateRef = ({saved: {}, " + ", ".join(
        f"{name}: function(value) {{ this.saved.{name} = value }}" for name in setters) + "})")
    window.setProperty("visible", True)
    settle()

    def click(item):
        middle = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, middle.toPoint())
        settle()

    def type_into(field, text):
        field.forceActiveFocus()
        field.metaObject().invokeMethod(field, "selectAll")
        for character in text:
            QTest.keyClick(window, character)
        settle()

    if sys.argv[2] == "macos":
        js("saveButton.focusPolicy = Qt.TabFocus")
    type_into(js(sys.argv[3]), sys.argv[4])
    click(js("saveButton"))
    print("RESULT " + js("JSON.stringify(uiStateRef.saved)"))
    """
)


@pytest.mark.parametrize("focus", ["macos", "other"])
@pytest.mark.parametrize(
    ("field", "typed", "setter", "saved"),
    [
        ("cacheSizeField.item", "7.5", "set_cache_size", 7.5),
        ("cacheSizeField.item", "99", "set_cache_size", 1.5),  # out of range
        ("prefetchRadiusLoader.item.contentItem", "33", "set_prefetch_radius", 33),
        (
            "navigationRateFpsLoader.item.contentItem",
            "12",
            "set_navigation_rate_fps",
            12,
        ),
    ],
)
def test_typed_number_is_saved(tmp_path, focus, field, typed, setter, saved):
    script = tmp_path / "probe.py"
    script.write_text(_PROBE, encoding="utf-8")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QUICK_CONTROLS_STYLE"] = "Material"
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    env["HOME"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(script), str(QML), focus, field, typed],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    lines = [x for x in proc.stdout.splitlines() if x.startswith("RESULT ")]
    assert lines, f"probe gave no result\n{proc.stdout}\n{proc.stderr[-4000:]}"
    assert json.loads(lines[0][len("RESULT ") :])[setter] == saved
