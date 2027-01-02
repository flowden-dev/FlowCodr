"""Goes over everything that can be seen: each view in both themes, in a narrow and in a wide
window, with the mouse over each part of it. Nothing may fail while it is painted or touched, and
the rules that hold for every control are checked for every control."""

import re
from pathlib import Path

import pytest
from conftest import run
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QHelpEvent, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QMenu,
    QTabBar,
    QToolTip,
    QWidget,
)
from test_build_flow import BAD, GOOD, RELEASE, SESSION, WAIT, place  # noqa: F401

from flowcodr import icons
from flowcodr.app import configure
from flowcodr.dialogs import PAGES, SettingsDialog
from flowcodr.window import MainWindow

NARROW, WIDE = (980, 640), (1760, 1000)
# every module that opens a menu, or one of the tests would wait for a menu that nobody closes
MENUS = [
    path.stem
    for path in Path(icons.__file__).parent.glob("*.py")
    if re.search(r"^from .*\bQMenu\b|^    QMenu,$", path.read_text(encoding="utf-8"), re.M)
]
NOTHING = Qt.MouseButton.NoButton


@pytest.fixture(params=["dark", "light"])
def window(request, qtbot, place, no_sounds):  # noqa: F811
    """A window with two repositories, a patch, a build that failed, and a history."""
    configure(QApplication.instance(), request.param)
    alpha, beta = place.repository("alpha", server=True), place.repository("beta")
    (beta / "new.txt").write_text("not committed")
    for number in range(4):
        (alpha / f"step{number}.txt").write_text(f"{number}\n")
        run(alpha, "add", ".")
        run(
            alpha,
            "commit",
            "-qm",
            f"Step {number}\n\nWith a second line, and a link: https://example.org",
        )
    changed = {
        SESSION: GOOD,
        "docs/guide.md": "# Guide\n\n* one\n* two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
        "sql/schema.sql": "CREATE TABLE a (id INT);\nDROP TABLE b;\n",
        "tests/test_a.py": "def test_a():\n    assert True\n",
    }
    made = MainWindow(place.store, [place.patch(alpha, changed)])
    qtbot.addWidget(made)
    made.resize(*WIDE)
    made.show()
    qtbot.waitUntil(
        lambda: made.idle() and made.tab_count() == 1 and bool(made.current_tab().review),
        timeout=WAIT,
    )
    made.projects.create("Harbor", roots=[str(alpha)])
    made.projects.set_favorite([str(beta)], True)
    made.alpha, made.beta = alpha, beta
    yield made
    configure(QApplication.instance(), "dark")


def parts(widget: QWidget) -> list[QWidget]:
    """A widget and everything in it that is on the screen."""
    found = [child for child in widget.findChildren(QWidget) if child.isVisible()]
    return [child for child in (widget, *found) if child.width() > 1 and child.height() > 1]


def points(widget: QWidget) -> list[QPoint]:
    wide, tall = widget.width(), widget.height()
    across = [3, wide // 4, wide // 2, wide - wide // 4, wide - 4]
    down = [min(3, tall - 1), tall // 2, max(0, tall - 4)]
    if isinstance(widget.parent(), QAbstractItemView):
        down = range(4, min(tall, 400), 29)
    return [QPoint(x, y) for y in down for x in across if widget.rect().contains(QPoint(x, y))]


def touch(widget: QWidget):
    """The mouse comes, goes over it, rests, and leaves."""
    send = QApplication.sendEvent
    spots = points(widget)
    if not spots:
        return
    first = QPointF(spots[0])
    send(widget, QEnterEvent(first, first, QPointF(widget.mapToGlobal(spots[0]))))
    for spot in spots:
        there = widget.mapToGlobal(spot)
        kind = QEvent.Type.MouseMove
        none = Qt.KeyboardModifier.NoModifier
        send(widget, QMouseEvent(kind, QPointF(spot), QPointF(there), NOTHING, NOTHING, none))
        send(widget, QHelpEvent(QEvent.Type.ToolTip, spot, there))
    send(widget, QEvent(QEvent.Type.Leave))
    QToolTip.hideText()


def sweep(view: QWidget):
    for part in parts(view):
        # one that closed because of another is no part of the view any more
        if part.isVisible():
            touch(part)
    QApplication.processEvents()


def rules(view: QWidget) -> list[str]:
    """What every control has to keep to."""
    wrong = []
    for part in parts(view):
        name = f"{type(part).__name__}#{part.objectName()}"
        if isinstance(part, QAbstractButton) and not isinstance(part.parent(), QAbstractSpinBox):
            if not part.text().strip():
                if not part.toolTip():
                    wrong.append(f"{name} has only an icon and no tooltip")
                if not part.accessibleName() and not part.toolTip():
                    wrong.append(f"{name} has no name for a screen reader")
            if part.text().strip().endswith("."):
                wrong.append(f"{name} ends with a period: {part.text()}")
        if isinstance(part, QTabBar):
            wrong += [
                f"{name}: a tab without a name"
                for i in range(part.count())
                if not (part.tabText(i) or part.tabToolTip(i) or part.tabData(i))
            ]
        if part.toolTip().endswith(" ()"):
            wrong.append(f"{name}: a tooltip with an empty hotkey")
    return wrong


def look_at(qtbot, window, view: QWidget | None = None):
    view = view or window
    for size in (WIDE, NARROW):
        window.resize(*size)
        QApplication.processEvents()
        assert not view.grab().isNull()
        sweep(view)
        # moving something wider than the window would cut it off
        assert window.width() == size[0], "a view that does not fit makes the window wider"
    window.resize(*WIDE)
    assert rules(view) == []


def open_menus(view: QWidget, menus: list) -> list[QMenu]:
    """The menus of the first rows of every list."""
    before = len(menus)
    for part in parts(view):
        if part.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu:
            # lines between the rows have a menu of their own or none
            for down in range(12, min(part.height(), 260), 24):
                part.customContextMenuRequested.emit(QPoint(part.width() // 2, down))
    return menus[before:]


def check_menus(found: list[QMenu]):
    for menu in found:
        actions = [action for action in menu.actions() if not action.isSeparator()]
        assert actions, "an empty menu helps nobody"
        for action in actions:
            assert action.text().strip(), "an entry without words"
        ends = menu.actions()
        assert not ends[0].isSeparator() or ends[0].text(), "a line before the first entry"


def test_the_repositories(qtbot, window, menus):
    seen = menus(*MENUS)
    window.show_repos()
    view = window.repo_view
    view.show_repo(str(window.alpha))
    qtbot.waitUntil(lambda: window.idle() and len(view.commits.rows()) > 3, timeout=WAIT)
    view.commits.setCurrentIndex(view.commits.model().index(2, 0))
    qtbot.wait(300)
    look_at(qtbot, window)
    check_menus(open_menus(window, seen))
    assert len(seen) >= 2
    for index in range(view.pages.count()):
        if view.pages.isTabEnabled(index):
            view.pages.setCurrentIndex(index)
            qtbot.wait(100)
            sweep(view)
    keys = (Qt.Key.Key_Down, Qt.Key.Key_End, Qt.Key.Key_Up, Qt.Key.Key_Home, Qt.Key.Key_PageDown)
    for part in (view.list, view.commits):
        part.setFocus()
        for key in keys:
            qtbot.keyClick(part, key)
    qtbot.waitUntil(window.idle, timeout=WAIT)


def test_the_review(qtbot, window, menus):
    seen = menus(*MENUS)
    window.show_patches()
    tab = window.current_tab()
    qtbot.waitUntil(lambda: not tab.study.running() and bool(tab.diff.changes), timeout=WAIT)
    for index in range(len(tab.patch.files)):
        tab._select_file(index)
        qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
        qtbot.wait(50)
        sweep(tab)
    look_at(qtbot, window)
    for index in range(tab.tabs.count()):
        if tab.tabs.isTabVisible(index):
            tab.tabs.setCurrentIndex(index)
            qtbot.wait(50)
            sweep(tab)
    check_menus(open_menus(window, seen))


def test_the_builds(qtbot, window, menus):
    seen = menus(*MENUS)
    (window.alpha / SESSION).write_text(BAD)
    window.builds.save_setup(window.alpha, RELEASE)
    window.show_builds(str(window.alpha))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)
    view.build()
    qtbot.waitUntil(lambda: window.builds.report(window.alpha) is not None, timeout=WAIT)
    qtbot.waitUntil(window.idle, timeout=WAIT)
    for index in range(view.pages.count()):
        view.pages.setCurrentIndex(index)
        qtbot.waitUntil(lambda: not view._jobs, timeout=WAIT)
        qtbot.wait(100)
        look_at(qtbot, window)
        check_menus(open_menus(view.pages.currentWidget(), seen))
    check_menus(open_menus(view.list, seen))


def test_the_history(qtbot, window, menus):
    seen = menus(*MENUS)
    tab = window.current_tab()
    window.show_patches()
    tab.commit_panel.set_message("Change the session")
    tab.ack.setChecked(True)
    window.builds.save_setup(window.alpha, RELEASE)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    window.show_history()
    view = window.history_view
    qtbot.waitUntil(window.idle, timeout=WAIT)
    qtbot.wait(200)
    look_at(qtbot, window)
    check_menus(open_menus(view, seen))


@pytest.mark.parametrize("page", PAGES)
def test_the_settings(qtbot, window, page):
    dialog = SettingsDialog(window, page)
    qtbot.addWidget(dialog)
    dialog.show()
    QApplication.processEvents()
    assert not dialog.grab().isNull() and dialog.categories.currentItem().text().strip() == page
    sweep(dialog)
    assert rules(dialog) == []


def test_every_icon_is_drawn():
    """One with a mistake in its path would be an empty place on a button."""
    for name in icons.PATHS:
        picture = icons.pixmap(name, "signal", 24).toImage()
        inked = sum(
            picture.pixelColor(x, y).alpha() > 40
            for x in range(picture.width())
            for y in range(picture.height())
        )
        assert inked > 10, name
