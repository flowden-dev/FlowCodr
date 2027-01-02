"""Any color, chosen in any way, and all ways show the same one."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QDialog

from flowcodr import colorpicker
from flowcodr.colorpicker import ColorDialog, ScreenPicker, choose_color, parsed


@pytest.mark.parametrize(
    ("text", "color"),
    (
        ("#3FDCF5", "#3fdcf5"),
        ("3fdcf5", "#3fdcf5"),
        (" #abc ", "#aabbcc"),
        ("63, 220, 245", "#3fdcf5"),
        ("rgb(63 220 245)", "#3fdcf5"),
        ("63;220;245", "#3fdcf5"),
        ("", ""),
        ("#3fdc", ""),
        ("256, 0, 0", ""),
        ("red", ""),
        ("1, 2", ""),
    ),
)
def test_what_somebody_types(text, color):
    assert parsed(text) == color


@pytest.fixture
def dialog(qtbot):
    found = ColorDialog(None, "#3fdcf5")
    qtbot.addWidget(found)
    found.show()
    return found


def same_everywhere(dialog) -> str:
    """The color, after checking that every part shows it."""
    numbers = [box.value() for box in dialog.parts]
    assert QColor(*numbers).name() == dialog.color
    assert parsed(dialog.hex.text()) == dialog.color
    shown = QColor.fromHsvF(dialog.field.hue, dialog.field.strength, dialog.field.light)
    for name in ("red", "green", "blue"):
        assert abs(getattr(shown, name)() - getattr(QColor(dialog.color), name)()) <= 2
    assert dialog.bar.hue == dialog.field.hue
    return dialog.color


def test_it_opens_with_the_color_there_is(dialog):
    assert same_everywhere(dialog) == "#3fdcf5"


def test_numbers(dialog):
    for box, number in zip(dialog.parts, (255, 138, 0), strict=True):
        box.setValue(number)
    assert same_everywhere(dialog) == "#ff8a00"


def test_hex_while_typing(dialog, qtbot):
    dialog.hex.selectAll()
    qtbot.keyClicks(dialog.hex, "#12c")
    assert dialog.color == "#1122cc" and dialog.hex.text() == "#12c", "the field is not rewritten"
    qtbot.keyClicks(dialog.hex, "x")
    assert dialog.color == "#1122cc"
    dialog.hex.selectAll()
    dialog.hex.insert("10, 20, 30")
    dialog.hex.textEdited.emit(dialog.hex.text())
    assert dialog.color == "#0a141e"


def test_the_field_and_the_bar(dialog, qtbot):
    edge = QPoint(dialog.field.width() - 1, 0)
    qtbot.mouseClick(dialog.field, Qt.MouseButton.LeftButton, pos=edge)
    qtbot.mouseClick(dialog.bar, Qt.MouseButton.LeftButton, pos=QPoint(0, 8))
    assert same_everywhere(dialog) == "#ff0000"
    qtbot.keyClick(dialog.field, Qt.Key.Key_Down)
    assert QColor(same_everywhere(dialog)).value() == 250
    qtbot.keyClick(dialog.bar, Qt.Key.Key_Right)
    assert QColor(same_everywhere(dialog)).hue() in (3, 4)


def test_gray_keeps_the_hue(dialog):
    """Otherwise going through gray would always end at red."""
    hue = dialog.bar.hue
    dialog.show_color("#808080")
    assert dialog.bar.hue == hue
    dialog.show_color("#000000")
    assert dialog.bar.hue == hue


def test_from_the_screen(qtbot, dialog, monkeypatch):
    dialog.pipette.click()
    qtbot.waitUntil(lambda: bool(dialog._screens))
    assert dialog.windowOpacity() == 0.0, "what is behind it can be picked too"
    picker = dialog._screens[0]
    picker.picture.fill(QColor("#12ab34"))
    qtbot.mouseMove(picker, QPoint(40, 40))
    assert not picker.grab().isNull()
    qtbot.mouseMove(picker, QPoint(picker.width() - 2, picker.height() - 2))
    assert not picker.grab().isNull()
    qtbot.mouseClick(picker, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
    assert same_everywhere(dialog) == "#12ab34"
    assert dialog._screens == [] and dialog.windowOpacity() == 1.0


def test_giving_up_on_the_screen(qtbot, dialog):
    dialog.pipette.click()
    qtbot.waitUntil(lambda: bool(dialog._screens))
    qtbot.keyClick(dialog._screens[0], Qt.Key.Key_Escape)
    assert dialog._screens == [] and dialog.color == "#3fdcf5"


def test_a_screen_with_small_pixels(qtbot):
    """At 200 percent the picture has twice as many pixels as the window."""
    picker = ScreenPicker(QGuiApplication.primaryScreen())
    qtbot.addWidget(picker)
    picker.picture = picker.picture.scaled(picker.width() * 2, picker.height() * 2)
    picker.picture.setPixelColor(200, 100, QColor("#123456"))
    assert picker.color_at(QPoint(100, 50)) == "#123456"
    assert picker.color_at(QPoint(-5, 0)) == ""


def test_the_answer(qtbot, monkeypatch):
    class Quick(ColorDialog):
        answer = QDialog.DialogCode.Accepted

        def exec(self):
            self.show_color("#123456")
            return self.answer

    monkeypatch.setattr(colorpicker, "ColorDialog", Quick)
    assert choose_color(None, "#000000") == "#123456"
    Quick.answer = QDialog.DialogCode.Rejected
    assert choose_color(None, "#000000") == ""
