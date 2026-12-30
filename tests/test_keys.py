"""The hotkeys fit the keyboard, and the user can change every one of them."""

import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from test_ui import make_window, ready

from flowcodr import keyboard
from flowcodr.dialogs import PAGES, SettingsDialog
from flowcodr.hotkeypage import HotkeyPage, keys_of
from flowcodr.keyboard import PLACES, Keyboard, of_language
from flowcodr.keys import (
    ACTIONS,
    GROUPS,
    KEYS,
    named,
    problem_of,
    sequences,
    users_of,
)

CONTROL, ALT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.mark.parametrize(
    ("language", "remark", "views"),
    [
        ("de_DE", "Ctrl+<", ["Alt+Q", "Alt+W", "Alt+E"]),
        ("en_US", "Ctrl+`", ["Alt+Q", "Alt+W", "Alt+E"]),
        ("en_GB", "Ctrl+\\", ["Alt+Q", "Alt+W", "Alt+E"]),
        ("fr_FR", "Ctrl+<", ["Alt+A", "Alt+Z", "Alt+E"]),
    ],
)
def test_the_defaults_fit_the_keyboard(language, remark, views):
    KEYS.use({}, of_language(language, "Any"))
    assert KEYS["remark"] == remark
    assert [KEYS[name] for name in ("patches", "builds", "history")] == views
    for name, action in ACTIONS.items():
        assert not users_of(KEYS[name], action, KEYS), name
        if KEYS[name]:
            assert not problem_of(KEYS[name], action), name


def test_no_default_depends_on_y_or_z():
    # they are swapped on German keyboards. Undo is meant as the letter everywhere
    used = [name for name in ACTIONS if KEYS[name].split("+")[-1] in ("Y", "Z")]
    assert used == ["undo"]


def windows_keyboard(monkeypatch, name, special):
    """Windows with a keyboard that writes something else at some places."""
    letters = {code: place for place, code in PLACES.items() if len(place) == 1}
    table = letters | {0x29: "`", 0x2B: "\\", 0x56: "\\"} | special

    def to_char(code, kind, layout):
        if kind == 3:
            return code
        found = table.get(code, "")
        return found if isinstance(found, int) else ord(found) if found else 0

    def locale(number, kind, buffer, size):
        assert (number, kind) == (0x0407, 0x1001)
        buffer.value = name

    class Call:
        def __init__(self, work):
            self.work = work

        def __call__(self, *args):
            return self.work(*args)

    user = SimpleNamespace(
        GetKeyboardLayout=Call(lambda thread: 0x04070407), MapVirtualKeyExW=Call(to_char)
    )
    kernel = SimpleNamespace(GetLocaleInfoW=Call(locale))
    import ctypes

    windll = SimpleNamespace(user32=user, kernel32=kernel)
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    return keyboard._of_windows()


def test_windows_tells_the_keyboard(monkeypatch):
    german = {0x15: "Z", 0x2C: "Y", 0x29: 0x8000005E, 0x2B: "#", 0x56: "<"}
    found = windows_keyboard(monkeypatch, "German", german)
    assert found.title == "German QWERTZ" and found.at("ISO") == "<" and found.at("Z") == "Y"
    # the key that waits for a letter is no hotkey
    assert found.at("TICK") == ""
    # American keyboards do not have the key, but Windows names one
    american = windows_keyboard(monkeypatch, "English", {})
    assert american.at("ISO") == "" and american.at("TICK") == "`"
    KEYS.use({}, american)
    assert KEYS["remark"] == "Ctrl+`"
    # nothing to write with
    KEYS.use({}, Keyboard("Odd", {"ISO": "", "TICK": "«"}))
    assert KEYS["remark"] == "Ctrl+M"


def test_french_numbers_need_no_shift():
    KEYS.use({}, of_language("fr_FR"))
    assert sequences("patch_number", 1) == ["Ctrl+1", "Ctrl+&"]
    assert sequences("patch_number", 2) == ["Ctrl+2"]


def test_a_choice_wins_over_a_default():
    KEYS.use({"mark": "F6", "nonsense": "F1", "find": 7})
    assert KEYS["mark"] == "F6" and KEYS["next_change"] == "" and KEYS["find"] == "Ctrl+F"
    assert named("Next change", "next_change") == "Next change"
    assert sequences("next_change") == []
    # the same keys in the box for annotations are no conflict
    assert KEYS["save_remark"] == KEYS["apply"] == "Ctrl+Return"
    KEYS.use("broken")
    assert KEYS["next_change"] == "F6"


def press(key, modifiers=Qt.KeyboardModifier.NoModifier, text=""):
    return QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text)


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (press(Qt.Key.Key_K, CONTROL | SHIFT, "\x0b"), "Ctrl+Shift+K"),
        (press(Qt.Key.Key_Less, CONTROL, "<"), "Ctrl+<"),
        (press(Qt.Key.Key_Greater, CONTROL | SHIFT, ">"), "Ctrl+>"),
        (press(Qt.Key.Key_Enter, CONTROL | Qt.KeyboardModifier.KeypadModifier), "Ctrl+Return"),
        (press(Qt.Key.Key_F6, SHIFT), "Shift+F6"),
        (press(Qt.Key.Key_Control, CONTROL), ""),
        (press(Qt.Key.Key_Backtab, CONTROL | SHIFT), "Ctrl+Shift+Tab"),
        (press(Qt.Key.Key_Plus, CONTROL, "+"), "Ctrl++"),
    ],
)
def test_pressed_keys_become_text(event, expected):
    assert keys_of(event) == expected


@pytest.mark.skipif(sys.platform == "win32", reason="counts the places of the keyboard there")
def test_only_the_keys_before_the_number_count():
    assert keys_of(press(Qt.Key.Key_3, ALT | SHIFT), numbered=True) == "Alt+Shift"
    assert keys_of(press(Qt.Key.Key_A, ALT), numbered=True) == ""


def record(qtbot, page, name, key, modifiers=Qt.KeyboardModifier.NoModifier):
    field = page.rows[name].field
    qtbot.mouseClick(field, Qt.MouseButton.LeftButton)
    assert field.isChecked() and field.text().startswith("Press")
    qtbot.keyClick(field, key, modifiers)


def test_keys_are_recorded_and_taken_from_others(qtbot):
    page = HotkeyPage()
    page.build()
    qtbot.addWidget(page)
    page.show()
    assert set(page.rows) == set(ACTIONS)
    record(qtbot, page, "remark", Qt.Key.Key_F6)
    assert page.chosen == {"remark": "F6", "next_change": ""}
    assert page.rows["next_change"].field.text() == "None"
    assert page.note.text() == "No hotkey left for Next change"
    # back to the default takes them back too
    page.rows["next_change"].reset_button.click()
    assert page.chosen == {"remark": ""}
    page.rows["remark"].reset_button.click()
    assert page.chosen == {} and not page.reset_all.isEnabled()
    # a letter alone would be typed into every field
    record(qtbot, page, "mark", Qt.Key.Key_K)
    assert page.chosen == {} and "Needs Ctrl or Alt" in page.note.text()
    record(qtbot, page, "mark", Qt.Key.Key_C, CONTROL)
    assert page.chosen == {} and "text fields" in page.note.text()
    record(qtbot, page, "mark", Qt.Key.Key_Escape)
    assert page.chosen == {}
    record(qtbot, page, "mark", Qt.Key.Key_Backspace)
    assert page.chosen == {"mark": ""}
    record(qtbot, page, "patch_number", Qt.Key.Key_4, ALT)
    assert page.chosen["patch_number"] == "Alt" and page.chosen["page_number"] == ""
    page.reset_all.click()
    assert page.chosen == {}


def test_a_number_and_a_single_key_can_clash():
    keys = dict(KEYS)
    assert users_of("Ctrl+4", ACTIONS["mark"], keys) == ["patch_number"]
    assert users_of("Ctrl+0", ACTIONS["mark"], keys) == []
    assert users_of("Ctrl", ACTIONS["page_number"], keys | {"mark": "Ctrl+4"}) == [
        "patch_number",
        "mark",
    ]


def test_the_search_finds_actions_and_keys(qtbot):
    page = HotkeyPage()
    page.build()
    qtbot.addWidget(page)
    page.show()

    def shown():
        return [name for name, row in page.rows.items() if row.isVisible()]

    page.search.setText("raw text")
    assert shown() == ["raw_text"]
    page.search.setText("f6")
    assert shown() == ["next_change", "scan"]
    assert [heading.isVisible() for heading, _ in page.groups].count(True) == 2
    page.search.clear()
    assert len(shown()) == len(ACTIONS)


def test_changed_keys_work_at_once_and_stay(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert tab.mark_button.toolTip() == "Mark file reviewed (Ctrl+Space)"

    def change(dialog):
        dialog.categories.setCurrentRow(PAGES.index("Hotkeys"))
        dialog.hotkeys._choose(ACTIONS["mark"], "Ctrl+G")
        dialog.hotkeys._choose(ACTIONS["settings"], "")

    monkeypatch.setattr(SettingsDialog, "exec", change)
    window.settings()
    qtbot.waitUntil(lambda: window.idle() and KEYS["mark"] == "Ctrl+G", timeout=10000)
    assert tab.mark_button.toolTip() == "Mark file reviewed (Ctrl+G)"
    assert window.settings_button.toolTip() == "Settings"
    assert tab.file_filter.toolTip() == "Filter files"
    before = tab._current in tab._reviewed
    qtbot.keyClick(window, Qt.Key.Key_G, CONTROL)
    assert (tab._current in tab._reviewed) != before
    qtbot.keyClick(window, Qt.Key.Key_Space, CONTROL)
    assert (tab._current in tab._reviewed) != before
    assert window.store.get("hotkeys") == {"mark": "Ctrl+G", "goto_file": "", "settings": ""}


def test_another_keyboard_changes_the_hotkeys(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert tab.remark_button.toolTip() == "Annotate (Ctrl+`)"
    monkeypatch.setattr("flowcodr.keyboard.detect", lambda: of_language("de_DE", "German"))
    QApplication.inputMethod().localeChanged.emit()
    assert tab.remark_button.toolTip() == "Annotate (Ctrl+<)"
    qtbot.keyClick(window, Qt.Key.Key_Less, CONTROL)
    popup = tab.tools._remark_popup
    assert popup.isVisible() and "Ctrl+Enter" in popup.save_button.text()
    popup.cancel()


def test_every_action_has_its_place_in_the_window(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    connected = {name for _, name, _ in window._hotkeys}
    elsewhere = {name for name, action in ACTIONS.items() if action.where != "window"}
    assert connected | elsewhere == set(ACTIONS)
    assert not connected & elsewhere
    names = [action.text for _, actions in GROUPS for action in actions]
    assert len(names) == len(set(names))
    assert "Keyboard shortcuts" not in [a.text() for a in window.menu_button.menu().actions()]


def test_settings_are_saved_without_git(qtbot, tmp_path, patch, monkeypatch):
    from flowcodr import window as module
    from flowcodr.git import GitError
    from flowcodr.storage import Store

    def missing(*_):
        raise GitError("Git is missing")

    monkeypatch.setattr(module, "Git", missing)
    path = tmp_path / "a.patch"
    path.write_bytes(patch.data)
    window = module.MainWindow(Store(tmp_path / "prefs"), [str(path)])
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 1, timeout=10000)

    def change(dialog):
        dialog.hotkeys.build()
        dialog.hotkeys._choose(ACTIONS["mark"], "Ctrl+J")
        dialog.font_size.box.setValue(14)

    monkeypatch.setattr(SettingsDialog, "exec", change)
    window.settings()
    qtbot.waitUntil(lambda: window.idle() and KEYS["mark"] == "Ctrl+J", timeout=10000)
    assert window.store.get("font_size") == 14 and window.engine is None
