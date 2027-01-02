"""The side panel: hiding, docking, floating, and what is kept for the next start."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu
from test_review_workflow import two_file_patch, wait_idle
from test_tabs import all_ready, open_window, two  # noqa: F401
from test_ui import make_window, ready

from flowcodr.components import Pace
from flowcodr.review import TAB_COMPARE, TAB_LOG
from flowcodr.sidepanel import WIDTH, Layout

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def shown(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    window.resize(1440, 860)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    qtbot.wait(20)
    return window, tab


def send(widget, kind, point: QPoint, button=LEFT):
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else LEFT
    local = QPointF(widget.mapFromGlobal(point))
    none = Qt.KeyboardModifier.NoModifier
    QApplication.sendEvent(widget, QMouseEvent(kind, local, QPointF(point), button, held, none))


def drag(tab, to: QPoint, drop=True):
    header = tab.panel_header
    start = header.mapToGlobal(QPoint(120, 12))
    send(header, QEvent.Type.MouseButtonPress, start)
    send(header, QEvent.Type.MouseMove, start + QPoint(30, 30), Qt.MouseButton.NoButton)
    send(header, QEvent.Type.MouseMove, to, Qt.MouseButton.NoButton)
    header._pace.end()
    if drop:
        send(header, QEvent.Type.MouseButtonRelease, to)


def edge(window, side: str) -> QPoint:
    stack = window.stack
    return stack.mapToGlobal(QPoint(20 if side == "left" else stack.width() - 20, 300))


def test_it_starts_at_the_left_with_its_usual_width(shown):
    window, tab = shown
    assert tab.splitter.widget(0) is tab.sidebar
    assert tab.splitter.sizes()[0] == WIDTH
    window.resize(1800, 900)
    QApplication.processEvents()
    assert tab.splitter.sizes()[0] == WIDTH


def test_the_button_hides_it_and_brings_it_back_in_the_same_size(qtbot, shown):
    window, tab = shown
    tab.splitter.setSizes([380, 1000])
    tab.splitter.splitterMoved.emit(380, 1)
    width = tab.splitter.sizes()[0]
    qtbot.mouseClick(window.panel_button, LEFT)
    QApplication.processEvents()
    assert not tab.sidebar.isVisible()
    assert tab.tabs.width() == tab.splitter.width()
    assert window.panel_button.accessibleName() == "Show side panel"
    qtbot.mouseClick(window.panel_button, LEFT)
    QApplication.processEvents()
    assert tab.sidebar.isVisible() and tab.splitter.sizes()[0] == width


def test_dragging_to_the_other_side_docks_it_there(shown):
    window, tab = shown
    drag(tab, edge(window, "right"), drop=False)
    assert window.panels.guides.isVisible() and window.panels.guides.target == "right"
    window.panels.guides.grab()
    send(tab.panel_header, QEvent.Type.MouseButtonRelease, edge(window, "right"))
    assert not window.panels.guides.isVisible()
    assert tab.splitter.widget(1) is tab.sidebar
    QApplication.processEvents()
    assert tab.splitter.sizes()[1] == WIDTH
    drag(tab, edge(window, "left"))
    assert tab.splitter.widget(0) is tab.sidebar


def test_dropped_anywhere_else_it_floats_and_docks_again(shown):
    window, tab = shown
    middle = window.stack.mapToGlobal(QPoint(700, 260))
    drag(tab, middle)
    frame = window.panels.frame()
    assert frame.isVisible() and frame.isAncestorOf(tab.sidebar)
    assert tab.splitter.count() == 1
    assert (frame.pos() - (middle - QPoint(120, 12))).manhattanLength() < 6
    # the files still work
    tab._select_file(1)
    assert tab._current == 1
    # moving it is not docking it
    drag(tab, middle + QPoint(60, 40))
    assert window.panels.layout.floating
    place = window.panels.layout.place
    drag(tab, edge(window, "right"))
    assert not frame.isVisible() and tab.splitter.widget(1) is tab.sidebar
    assert window.panels.layout.place == place


def test_escape_leaves_everything_as_it_was(qtbot, shown):
    window, tab = shown
    drag(tab, edge(window, "right"), drop=False)
    qtbot.keyClick(tab.panel_header, Qt.Key.Key_Escape)
    assert not window.panels.guides.isVisible()
    send(tab.panel_header, QEvent.Type.MouseButtonRelease, edge(window, "right"))
    assert tab.splitter.widget(0) is tab.sidebar and not window.panels.layout.floating


def test_the_menu_has_the_same_places(shown):
    window, tab = shown
    menu = QMenu()
    window.panels.fill_menu(menu)
    actions = {action.text().split("\t")[0]: action for action in menu.actions()}
    assert actions["Left"].isChecked() and not actions["Floating"].isChecked()
    actions["Right"].trigger()
    assert window.panels.layout.side == "right"
    actions["Floating"].trigger()
    assert window.panels.frame().isVisible()
    actions["Hide"].trigger()
    assert not window.panels.frame().isVisible()


def test_every_tab_has_the_same_layout(qtbot, tmp_path, shown):
    window, first = shown
    window.panels.float_at(QRect(200, 150, 320, 500))
    other = tmp_path / "other.patch"
    other.write_bytes(first.patch.data)
    window.open_paths([str(other)])
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=15000)
    second = next(tab for tab in window.tabs() if tab is not first)
    frame = window.panels.frame()
    for tab in (first, second):
        window.select_tab(tab)
        assert frame.stack.currentWidget() is tab.sidebar
    window.show_builds()
    assert not frame.isVisible() and not window.panel_button.isVisible()
    window.show_patches()
    assert frame.isVisible()
    window.close_tab(second)
    assert frame.stack.count() == 1
    window.close_tab(first)
    assert not frame.isVisible() and frame.stack.count() == 0


def test_the_layout_is_kept_and_can_be_reset(qtbot, tmp_path, repo, shown):
    window, tab = shown
    window.panels.dock("right")
    window.panels.toggle()
    window.keep_place("inspector", [600])
    window.close()
    again = make_window(qtbot, tmp_path, repo, tab.patch, name="again.patch")
    tab = ready(qtbot, again)
    assert tab.splitter.widget(1) is tab.sidebar
    # it is only hidden until the program ends
    assert tab.sidebar.isVisible()
    assert again.place("inspector", 1) == (600,)
    again.reset_layout()
    QApplication.processEvents()
    assert tab.splitter.widget(0) is tab.sidebar and tab.sidebar.isVisible()
    assert tab.splitter.sizes()[0] == WIDTH
    assert again.place("inspector", 1) is None


def test_broken_settings_give_the_usual_layout():
    assert Layout.load(None) == Layout()
    assert Layout.load({"side": "top", "width": "wide", "place": [1, 2]}) == Layout()
    assert Layout.load({"width": True, "floating": 1}) == Layout()


def test_a_place_on_a_missing_screen_is_not_used(shown):
    window, tab = shown
    window.panels.float_at(QRect(50000, 50000, 320, 500))
    assert window.screen().geometry().intersects(window.panels.frame().geometry())


# files bring the comparison to the front


def test_a_click_on_a_file_shows_it_from_any_page(qtbot, shown):
    window, tab = shown

    def click(row):
        rect = tab.files.visualItemRect(tab.files.item_of(row))
        qtbot.mouseClick(tab.files.viewport(), LEFT, pos=rect.center())

    for row in (1, 1, 0):
        tab.tabs.setCurrentIndex(TAB_LOG)
        click(row)
        assert tab.tabs.currentIndex() == TAB_COMPARE and tab._current == row
    page = tab.tools.inspectors.open("references", tab.tools._place(True, 0, 4))
    wait_idle(qtbot, window)
    assert tab.tabs.currentWidget() is page
    click(1)
    assert tab.tabs.currentIndex() == TAB_COMPARE and tab._current == 1
    # the page of the reference stays open
    assert page in tab.tools.inspectors.pages
    tab.tabs.setCurrentWidget(page)
    tab.files.setFocus()
    qtbot.keyClick(tab.files, Qt.Key.Key_Up)
    assert tab.tabs.currentIndex() == TAB_COMPARE and tab._current == 0


def test_pictures_follow_the_setting(qtbot, shown):
    from flowcodr.dialogs import SettingsDialog

    window, tab = shown
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    assert dialog.values()["picture_view"] == "beside"
    assert not tab.diff.picture.prefers_slider
    window.store.set("picture_view", "slider")
    window.apply_view_settings(tab)
    assert tab.diff.picture.prefers_slider


def test_a_fast_mouse_moves_the_panel_once_per_picture(qtbot):
    """The first step counts at once and the last one always."""
    seen = []
    pace = Pace(20, seen.append, None)
    for step in range(200):
        pace.step(step)
    assert seen == [0]
    qtbot.waitUntil(lambda: seen == [0, 199], timeout=1000)
    pace.step(200)
    pace.step(201)
    pace.end()
    assert seen[-1] == 201
    pace.step(202)
    pace.drop()
    qtbot.wait(50)
    assert seen[-1] == 201


def test_only_the_tab_in_front_is_laid_out(qtbot, two):  # noqa: F811
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    window.panels.dock("right")
    assert first.splitter.indexOf(first.sidebar) == 1
    assert second.splitter.indexOf(second.sidebar) == 0
    window.select_tab(second)
    assert second.splitter.indexOf(second.sidebar) == 1
    assert not window.panels._late


def test_the_side_panel_does_not_count_as_another_program(qtbot, shown, monkeypatch):
    window, _ = shown
    looks = []
    monkeypatch.setattr(window, "_look_outside", lambda force=False: looks.append(force))
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    window._was_away = True
    event = QEvent(QEvent.Type.ActivationChange)
    window.changeEvent(event)
    window.changeEvent(event)
    assert looks == [True]
    window._application_state(Qt.ApplicationState.ApplicationInactive)
    window._application_state(Qt.ApplicationState.ApplicationActive)
    window.changeEvent(event)
    assert looks == [True, True]


def test_it_slides_in_and_out(qtbot, shown, monkeypatch):
    window, tab = shown
    monkeypatch.setattr("flowcodr.sidepanel.SLIDE", 60)
    panels, slide = window.panels, window.panels.slide
    assert not slide.running
    qtbot.mouseClick(window.panel_button, LEFT)
    # the window is ready at once, and only a picture moves over it
    assert slide.running and slide.isVisible() and not tab.sidebar.isVisible()
    assert slide.geometry().size() == tab.splitter.size()
    assert slide.shown == 1.0 and not slide.grab().isNull()
    seen = []
    slide._way.valueChanged.connect(seen.append)
    qtbot.waitUntil(lambda: not slide.running, timeout=3000)
    assert seen == sorted(seen, reverse=True) and seen[-1] == 0.0
    assert slide.panel.isNull(), "the pictures are not kept"
    panels.toggle()
    assert slide.running and tab.sidebar.isVisible() and slide.shown == 0.0
    qtbot.waitUntil(lambda: slide.shown > 0.2, timeout=3000)
    # a second click turns it around where it is
    at = slide.shown
    panels.toggle()
    assert abs(slide.shown - at) < 0.01 and not tab.sidebar.isVisible()
    window.resize(window.width() - 80, window.height())
    QApplication.processEvents()
    assert not slide.running


def test_it_slides_at_the_right_side_too(qtbot, shown):
    window, tab = shown
    window.panels.dock("right")
    QApplication.processEvents()
    window.panels.toggle()
    slide = window.panels.slide
    assert slide.side == "right" and not slide.grab().isNull()
    slide.end()
    assert tab.tabs.width() == tab.splitter.width()


def test_nothing_slides_for_those_who_do_not_want_it(shown, monkeypatch):
    window, tab = shown
    monkeypatch.setattr("flowcodr.sidepanel.wants_motion", lambda: False)
    window.panels.toggle()
    assert not window.panels.slide.running and not tab.sidebar.isVisible()
    monkeypatch.setattr("flowcodr.sidepanel.wants_motion", lambda: True)
    window.panels.toggle()
    window.panels.slide.end()
    window.panels.float_at()
    window.panels.toggle()
    assert not window.panels.slide.running, "a floating panel is a window of its own"
