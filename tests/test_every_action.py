"""Presses every hotkey and every entry of the menus in every view, with and without a patch. A key
that does nothing in a view has to do nothing there, and never fail."""

import subprocess

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMenu, QMessageBox
from test_build_flow import GOOD, RELEASE, SESSION, WAIT, opened, place  # noqa: F401
from test_every_view import MENUS

from flowcodr.storage import HistoryEntry

VIEWS = ("nothing", "patch", "repositories", "builds", "history")
# these end the window, and have tests of their own
ENDS = ("Exit", "Close patch or window")


@pytest.fixture
def quiet(monkeypatch):
    """Every question gets a no, and no other program starts."""
    started = []
    no = QMessageBox.StandardButton.No
    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *_, **__: no)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: no)
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_, **__: ([], ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_, **__: ("", ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_, **__: "")
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: started.append(url) or True)
    monkeypatch.setattr("flowcodr.desktop.reveal", lambda path: started.append(path) or True)
    monkeypatch.setattr(
        "flowcodr.desktop.open_in_editor", lambda *args, **_: started.append(args) or True
    )
    popen = subprocess.Popen

    def start(command, *args, **options):
        if "xterm" in str(command):
            started.append(command)
            return None
        return popen(command, *args, **options)

    monkeypatch.setattr(subprocess, "Popen", start)
    return started


@pytest.fixture
def many(qtbot, place, quiet):  # noqa: F811
    """Two repositories, one with changes that are not committed, and two patches."""
    alpha, beta = place.repository("alpha", server=True), place.repository("beta")
    (beta / "new.txt").write_text("x")
    paths = [
        place.patch(alpha, {SESSION: GOOD, "docs/a.md": "# A\n\ntext\n"}),
        place.patch(beta, {SESSION: GOOD}),
    ]
    for number in range(3):
        entry = HistoryEntry(float(number + 1), f"old{number}.patch", str(alpha), files=(SESSION,))
        place.store.add_history(entry)
    window = opened(qtbot, place, *paths)
    window.resize(1500, 900)
    window.builds.save_setup(alpha, RELEASE)
    window.projects.create("Harbor", roots=[str(alpha)])
    window.alpha = alpha
    return window


def go_to(qtbot, window, view: str):
    if view == "nothing":
        for tab in window.tabs():
            window.close_tab(tab)
        window.show_patches()
    elif view == "patch":
        window.show_patches()
        window.select_tab(window.tabs()[0])
    elif view == "repositories":
        window.show_repos()
    elif view == "builds":
        window.show_builds(str(window.alpha))
    else:
        window.show_history()
    settle(qtbot, window)


def settle(qtbot, window):
    qtbot.waitUntil(window.idle, timeout=WAIT)
    QApplication.processEvents()
    qtbot.waitUntil(window.idle, timeout=WAIT)


def actions(window) -> list[QAction]:
    menu = [a for a in window.menu_button.menu().actions() if not a.isSeparator()]
    keys = [action for action, _, _ in window._hotkeys]
    return [a for a in dict.fromkeys((*keys, *menu)) if a.text().split("\t")[0] not in ENDS]


@pytest.mark.parametrize("view", VIEWS)
def test_every_hotkey_in_every_view(qtbot, many, view, menus):
    menus(*MENUS)
    window = many
    go_to(qtbot, window, view)
    for action in actions(window):
        name = action.text().split("\t")[0]
        if view != "patch" and any(word in name for word in ("Close patch", "Apply", "Patch all")):
            continue
        action.trigger()
        settle(qtbot, window)
        assert window.isVisible(), name
        # another key may have led somewhere else
        if view != "nothing" and window.tabs():
            go_to(qtbot, window, view)
    if view != "patch":
        for root in window.saved_repos():
            assert run(root, "log", "--oneline").count(b"\n") == 1, "no key commits from here"


@pytest.mark.parametrize("view", VIEWS[1:])
def test_every_entry_of_every_menu(qtbot, many, view, monkeypatch):
    """Menus are opened on the first rows of each list, and each entry is chosen once. Those that
    change a repository are in tests of their own."""
    window = many
    go_to(qtbot, window, view)
    careful = ("Pull", "Push", "Build", "Rebuild", "Remove", "Discard", "Undo", "Start", "Run")
    chosen = set()

    def choose(menu, *_):
        for entry in menu.actions():
            text = entry.text().split("\t")[0]
            known = text in chosen or not entry.isEnabled() or entry.isSeparator()
            if known or text.startswith(careful):
                continue
            chosen.add(text)
            if (sub := entry.menu()) is not None:
                choose(sub)
            else:
                entry.trigger()
        return None

    for name in MENUS:
        monkeypatch.setattr(f"flowcodr.{name}.QMenu", type("Menu", (QMenu,), {"exec": choose}))
    front = window.other_view() or window.current_tab()
    lists = [
        widget
        for widget in front.findChildren(type(front).__mro__[-2])
        if hasattr(widget, "customContextMenuRequested")
        and widget.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
        and widget.isVisible()
    ]
    for widget in lists:
        for down in range(12, min(widget.height(), 240), 24):
            widget.customContextMenuRequested.emit(QPoint(widget.width() // 2, down))
            settle(qtbot, window)
    assert chosen and window.isVisible()
