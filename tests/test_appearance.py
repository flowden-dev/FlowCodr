"""Dark, light, and the choice of the system."""

import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QLabel

from flowcodr import theme
from flowcodr.appearance import Appearance
from flowcodr.dialogs import SettingsDialog
from flowcodr.storage import Store
from flowcodr.theme import DARK, LIGHT, C, contrast, shown, stylesheet
from flowcodr.window import MainWindow


@pytest.fixture
def appearance(qapp):
    before = getattr(qapp, "_appearance", None)
    sheet, palette = qapp.styleSheet(), qapp.palette()
    made = qapp._appearance = Appearance(qapp, "monospace")
    made.choose("dark")
    yield made
    made.choose("dark")
    qapp._appearance = before
    qapp.setStyleSheet(sheet)
    qapp.setPalette(palette)
    made.deleteLater()


@pytest.mark.parametrize("name", ["dark", "light"])
def test_everything_is_readable(name):
    colors = {"dark": DARK, "light": LIGHT}[name]
    for surface in ("BAR", "PANEL", "CODE", "RAISED"):
        assert contrast(colors["TEXT"], colors[surface]) >= 7
        for role in ("DIM", "SIGNAL", "ADDED", "AMBER", "REMOVED"):
            assert contrast(colors[role], colors[surface]) >= 4.5, (role, surface)
    assert contrast(colors["ON_SIGNAL"], colors["SIGNAL"]) >= 4.5
    assert contrast(colors["SIGNAL"], colors["SIGNAL_SOFT"]) >= 4.5
    assert DARK.keys() == LIGHT.keys()


def test_the_choice_applies_at_once(qtbot, appearance):
    label = QLabel(f'<span style="color:{C.SIGNAL}">text</span>')
    qtbot.addWidget(label)
    seen = []
    appearance.changed.connect(lambda: seen.append(theme.theme()))
    appearance.choose("light")
    assert C.CODE == LIGHT["CODE"] and LIGHT["SIGNAL"] in label.text()
    assert LIGHT["BAR"] in QApplication.instance().styleSheet()
    appearance.choose("dark")
    assert C.CODE == DARK["CODE"] and DARK["SIGNAL"] in label.text()
    assert seen == ["light", "dark"]
    # anything else means the system
    appearance.choose("purple")
    assert appearance.choice == "system"


def test_the_system_is_followed(appearance, monkeypatch):
    class Hints:
        scheme = Qt.ColorScheme.Light

        def colorScheme(self):
            return self.scheme

        def setColorScheme(self, scheme):
            pass

    monkeypatch.setattr(appearance, "hints", Hints())
    appearance.choose("system")
    assert theme.theme() == "light"
    Hints.scheme = Qt.ColorScheme.Dark
    appearance._system_changed()
    assert theme.theme() == "dark"
    # a fixed choice stays
    appearance.choose("light")
    appearance._system_changed()
    assert theme.theme() == "light"
    Hints.scheme = Qt.ColorScheme.Unknown
    appearance.choose("system")
    assert theme.theme() == "dark"


def test_code_colors_stay_readable_in_light(appearance):
    styles = {c for c in re.findall("#[0-9a-f]{6}", " ".join(theme.SyntaxStyle.styles.values()))}
    assert styles and all(shown(color) == color for color in styles)
    appearance.choose("light")
    for color in styles:
        assert contrast(shown(color), LIGHT["CODE"]) >= 4.5, color


def test_no_color_is_left_out_of_the_style_sheet():
    assert "{C." not in stylesheet() and "None" not in stylesheet()


def test_the_setting_is_saved(qtbot, tmp_path, appearance):
    window = MainWindow(Store(tmp_path / "data"), [])
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(window.idle, timeout=20000)
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    assert dialog.theme.currentData() == "system"
    dialog.theme.setCurrentIndex(2)
    dialog.theme.activated.emit(2)
    assert theme.theme() == "light" and dialog.values()["theme"] == "light"
    window.store.set("theme", "light")
    window._apply_theme()
    assert appearance.choice == "light"


def test_lists_and_menus_have_the_font_of_the_window(qapp):
    """Windows gives them one of their own when the application starts."""
    looks = Appearance(qapp, "IBM Plex Mono")
    before = qapp.font()
    other = QFont(before)
    other.setPointSizeF(before.pointSizeF() + 3)
    names = ("QAbstractItemView", "QMenu")
    for name in names:
        qapp.setFont(other, name)
    looks._keep_fonts()
    assert all(qapp.font(name) == before for name in names)
