"""The button that starts something is the one that stops it, so nobody has to move the mouse."""

import time

import pytest
from PySide6.QtCore import Qt
from test_build_flow import (  # noqa: F401
    RELEASE,
    SESSION,
    WAIT,
    built,
    opened,
    place,
)

from flowcodr import actionbar
from flowcodr.actionbar import BarButton

LEFT = Qt.MouseButton.LeftButton
SLOW = "// TAKE_TIME(30)\nint Run() { return 0; }\nint Count() { return 5; }\n"


@pytest.fixture
def settled(monkeypatch):
    """Clicks count at once."""
    monkeypatch.setattr(actionbar, "SETTLE", -1.0)
    monkeypatch.setattr("flowcodr.review.SETTLE", -1.0)


def test_the_second_half_of_a_double_click_stops_nothing(qtbot, monkeypatch):
    heard = []
    button = BarButton(
        "play", "Run", lambda: heard.append("run"), stop=lambda: heard.append("stop")
    )
    qtbot.addWidget(button)
    button.show()
    button.clicked.connect(lambda: button.offer_stop(True))
    qtbot.mouseClick(button, LEFT)
    qtbot.mouseClick(button, LEFT)
    assert heard == ["run"] and button.stops
    monkeypatch.setattr(actionbar, "SETTLE", 0.0)
    time.sleep(0.01)
    qtbot.mouseClick(button, LEFT)
    assert heard == ["run", "stop"]
    button.offer_stop(False)
    qtbot.mouseClick(button, LEFT)
    assert heard == ["run", "stop", "run"]


def test_it_keeps_its_size(qtbot):
    """Another size would move the button away from the mouse, and everything beside it."""
    for name in ("Run", "Build"):
        button = BarButton("play", name, main=True)
        qtbot.addWidget(button)
        before = button.sizeHint()
        button.offer_stop(True)
        button.say("Stop")
        button.set_working(True)
        assert button.sizeHint() == before and not button.grab().isNull()


def test_a_build_ends_with_the_button_that_began_it(qtbot, place, settled):  # noqa: F811
    repo = place.repository("alpha")
    (repo / SESSION).write_text(SLOW)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    button, where = view.main_button, view.main_button.geometry()
    assert button.text() == "Build" and not button.stops
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: window.builds.running is not None, timeout=WAIT)
    assert button.stops and button.text() == "Stop" and button.isEnabled()
    assert button.geometry() == where and "Stop" in button.toolTip()
    assert not view.rebuild_button.isEnabled()
    qtbot.waitUntil(lambda: window.builds.running.state.phase == "Compiling", timeout=WAIT)
    qtbot.mouseClick(button, LEFT)
    # it ends in a moment, and until then there is nothing more to click
    assert not button.isEnabled() or window.builds.running is None
    qtbot.waitUntil(lambda: window.builds.running is None, timeout=WAIT)
    assert button.text() == "Build" and button.isEnabled() and not built(repo)
    assert window.builds.report(repo).stopped == "cancelled"


def test_a_test_ends_with_the_button_that_began_it(qtbot, place, settled):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: SLOW}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    button = tab.test_button
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: tab._ticket_of_build is not None, timeout=WAIT)
    assert button.text() == " Stop" and button.isVisible()
    assert tab.apply_button.text() == " Testing…" and not tab.apply_button.isEnabled()
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: not tab.busy(), timeout=WAIT)
    assert button.text() == " Test" and tab.status_label.text() == "Test build cancelled"


def test_applying_ends_with_its_own_button_while_it_tests(qtbot, place, settled):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: SLOW}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    tab.ack.setChecked(True)
    button = tab.apply_button
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: tab._ticket_of_build is not None, timeout=WAIT)
    assert button.text() == " Stop" and button.isEnabled()
    assert not tab.test_button.isVisible(), "one button to stop is enough"
    # the hotkey for the next step never stops by accident
    tab.primary()
    assert not tab._ticket_of_build.cancelled
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=WAIT)
    assert not tab._applied and "return 4" in (repo / SESSION).read_text()
    assert button.text().strip() != "Stop" and tab.ack.isChecked()


def test_a_build_that_waits_for_new_commits_can_be_left_out(  # noqa: F811
    qtbot,
    place,  # noqa: F811
    settled,
    monkeypatch,
):
    repo = place.repository("alpha", server=True)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    monkeypatch.setattr(window.repos, "pull", lambda roots: None)
    view.pull_and_build()
    assert view.main_button.stops and view._pull_first
    qtbot.mouseClick(view.main_button, LEFT)
    assert not view._pull_first and not view.main_button.stops
