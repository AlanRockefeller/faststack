"""The tour's wording and its cropping step."""

import os
import subprocess
import sys
from pathlib import Path

QML_DIR = Path(__file__).resolve().parents[1] / "qml"

SCRIPT = """
import sys
from PySide6.QtCore import QObject, Property, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

class State(QObject):
    grid = swap = False
    @Property(bool, constant=True)
    def isGridViewActive(self): return self.grid
    @Property(bool, constant=True)
    def swapMouseButtons(self): return self.swap

def step(card, title):
    for i, step in enumerate(card.property("steps").toVariant()):
        if step["title"] == title:
            card.setProperty("step", i)
            return step
    raise SystemExit("no step " + title)

app = QGuiApplication([])
engine = QQmlEngine()
for name in ("TourCard", "TourCropDemo"):
    component = QQmlComponent(engine, QUrl.fromLocalFile(sys.argv[1] + f"/{name}.qml"))
    if component.isError():
        raise SystemExit(component.errorString())
    if name == "TourCard":
        cards = component

for grid, swap in ((False, False), (True, True)):
    state = State()
    state.grid, state.swap = grid, swap
    card = cards.createWithInitialProperties({"uiStateRef": state})
    look = step(card, "Look through your photos")
    assert ["←  →", "previous / next photo; hold to scroll quickly"] in look["keys"]
    assert not card.property("showsCropping")
    crop = step(card, "Crop in one move")
    assert card.property("showsCropping")
    assert f"Hold the {'left' if swap else 'right'} mouse button" in crop["text"]
    assert ("open a photo first" in crop["text"]) == grid
    assert [k for k, _ in crop["keys"]] == ["Enter", "Esc", "O", "Ctrl+Z"]
    card.deleteLater()
print("ok")
"""


def test_tour_wording_and_cropping_step():
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(QML_DIR)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.stdout.strip() == "ok", result.stdout + result.stderr
