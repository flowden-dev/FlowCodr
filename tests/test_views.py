"""Patches, Builds and History are views of the same window."""

import pytest
from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMenu
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from flowcodr.history import HistoryView
from flowcodr.sidepanel import WIDTH

LEFT = Qt.MouseButton.LeftButton
ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def window(qtbot, tmp_path, cpp_repo, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


def view_of(window) -> tuple[bool, bool, bool]:
    return window.shows_patches(), window.shows_builds(), window.shows_history()


def pressed(window) -> list[str]:
    return [button.accessibleName() for button in window.modes.buttons() if button.isChecked()]


def test_one_view_at_a_time(qtbot, window):
    tab = window.current_tab()
    assert view_of(window) == (True, False, False) and pressed(window) == ["Patches"]
    qtbot.mouseClick(window.build_button, LEFT)
    # a second click stays there
    qtbot.mouseClick(window.build_button, LEFT)
    assert view_of(window) == (False, True, False) and pressed(window) == ["Builds"]
    assert not window.header.isVisible() and window.windowTitle().startswith("Builds")
    qtbot.mouseClick(window.history_button, LEFT)
    qtbot.mouseClick(window.history_button, LEFT)
    assert view_of(window) == (False, False, True) and pressed(window) == ["History"]
    assert isinstance(window.stack.currentWidget(), HistoryView)
    assert not window.panel_button.isVisible()
    qtbot.mouseClick(window.patches_button, LEFT)
    assert view_of(window) == (True, False, False) and pressed(window) == ["Patches"]
    assert window.stack.currentWidget() is tab and window.header.isVisible()
    for key, name in (
        (Qt.Key.Key_W, "Builds"),
        (Qt.Key.Key_E, "History"),
        (Qt.Key.Key_Q, "Patches"),
    ):
        qtbot.keyClick(window, key, ALT)
        assert pressed(window) == [name]


def test_the_keys_of_a_patch_do_nothing_in_another_view(qtbot, window):
    tab = window.current_tab()
    window.show_history()
    reviewed = set(tab._reviewed)
    qtbot.keyClick(window, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(window, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    assert tab._reviewed == reviewed and tab in window.tabs()
    # the next patch leads back to them
    qtbot.keyClick(window, Qt.Key.Key_F2)
    assert window.shows_patches()


def test_a_new_patch_comes_to_the_front(qtbot, window, tmp_path):
    window.show_history()
    other = tmp_path / "other.patch"
    other.write_bytes(window.current_tab().patch.data)
    window.open_paths([str(other)])
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=15000)
    assert window.shows_patches() and pressed(window) == ["Patches"]


def test_every_view_has_its_own_side_panel(qtbot, window):
    tab, builds = window.current_tab(), window.build_view
    window.show_builds()
    qtbot.waitUntil(lambda: builds.list.count() == 1 and window.idle(), timeout=10000)
    assert window.panel_button.isVisible() and window.front_panels() is window.build_panels
    window.build_panels.dock("right")
    assert builds.splitter.widget(1) is builds.sidebar and builds.sidebar.isVisible()
    # the one of the patches stays where it was
    assert tab.splitter.widget(0) is tab.sidebar
    qtbot.mouseClick(window.panel_button, LEFT)
    assert not builds.sidebar.isVisible()
    window.show_patches()
    assert tab.sidebar.isVisible()
    window.panels.float_at(QRect(200, 150, 320, 500))
    assert window.panels.frame().isVisible()
    window.show_builds()
    assert not window.panels.frame().isVisible() and not builds.sidebar.isVisible()
    window.toggle_panel()
    window.build_panels.float_at(QRect(240, 180, 320, 500))
    assert window.build_panels.frame().stack.currentWidget() is builds.sidebar
    window.show_history()
    assert not window.build_panels.frame().isVisible()
    window.reset_layout()
    window.show_builds()
    QApplication.processEvents()
    assert builds.splitter.widget(0) is builds.sidebar and builds.splitter.sizes()[0] == WIDTH
    assert window.store.get("side_panel") != "" and "hidden" not in window.store.get("build_panel")


def test_a_hidden_panel_is_back_after_a_start(qtbot, window, tmp_path, repo):
    patch = window.current_tab().patch
    window.toggle_panel()
    assert not window.current_tab().sidebar.isVisible()
    window.close()
    # as an earlier version saved it
    window.store.set("side_panel", {"side": "right", "hidden": True, "width": 340})
    again = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, again)
    assert tab.sidebar.isVisible() and tab.splitter.widget(1) is tab.sidebar


def test_no_part_of_a_window_opens_as_a_window(qtbot, window):
    """A child that is shown before it has a parent flashes up, takes the focus and closes the
    popup it belongs to."""

    class Watch(QObject):
        found = []

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Show and watched.isWidgetType() and watched.isWindow():
                if watched.parent() is None and not isinstance(
                    watched, (QDialog, QMainWindow, QMenu)
                ):
                    self.found.append(type(watched).__name__)
            return False

    watch = Watch()
    QApplication.instance().installEventFilter(watch)
    tab = window.current_tab()
    row = next(i for i, n in enumerate(tab.diff.right.lines.numbers) if n)
    for text in ("why?", "because"):
        # the second time it exists, and has a button to delete it
        tab.diff.right.gutter_pressed(tab.diff.right.cursorRect().center())
        tab.tools.write_remark(True, row)
        popup = tab.tools._remark_popup
        assert popup.isVisible()
        popup.editor.setPlainText(text)
        popup.close()
    assert [r.text for r in tab.tools.remarks] == ["because"]
    tab.tools.show_remarks(tab.remarks_button)
    tab.tools._list_popup.close()
    window.show_builds()
    window.show_history()
    window.show_patches()
    QApplication.instance().removeEventFilter(watch)
    assert watch.found == []
