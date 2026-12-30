"""The page of Patch all: its rows, its progress and closing at the end."""

import pytest
from conftest import run
from PySide6.QtCore import Qt
from test_patch_all import answer, folder_of, hook, messages, start, store_of  # noqa: F401
from test_reports import parts  # noqa: F401
from test_update_flow import team  # noqa: F401

from flowcodr import batchview
from flowcodr.batchview import BatchView


@pytest.fixture
def seconds(monkeypatch):
    def use(value):
        monkeypatch.setattr(batchview, "CLOSE_SECONDS", value)

    return use


def patched(qtbot, parts, answer, count=2):  # noqa: F811
    parts[1].set("stay_for_notes", False)
    window = start(qtbot, parts[1], parts[0], count=count)
    answer()
    window.patch_all()
    return window


def test_it_opens_in_front_of_the_patches(qtbot, parts, answer, seconds):  # noqa: F811
    seconds(60)
    window = patched(qtbot, parts, answer)
    view = window.overview
    assert isinstance(view, BatchView) and window.overview_in_front()
    assert window.tab_bar.tabText(0) == "Patch all" and window.tab_bar.currentIndex() == 0
    assert window.stack.currentWidget() is view and window.current_tab() is None
    # it is no patch
    assert window.tab_count() == 2 and len(window.tabs()) == 2 and view not in window.tabs()
    assert [entry.title for entry in view.entries] == [tab.title() for tab in window.tabs()]
    assert not view.over and view.stop_button.isVisible() and not view.close_button.isVisible()
    window.show_patch(0)
    assert window.current_tab() is window.tabs()[0]
    window.tab_bar.setCurrentIndex(0)
    qtbot.waitUntil(lambda: view.over, timeout=30000)
    assert all(entry.state == "done" for entry in view.entries)
    assert all(set(entry.steps.values()) == {"done"} for entry in view.entries)
    assert view.status.label.text() == "Pushed 2 patches"


def test_the_ring_never_goes_back(qtbot, parts, answer, seconds):  # noqa: F811
    seconds(60)
    window = patched(qtbot, parts, answer)
    seen = []
    view = window.overview
    view.changed.connect(lambda: view.over or seen.append(view.ring.value))
    qtbot.waitUntil(lambda: view.over, timeout=30000)
    assert seen == sorted(seen) and seen[-1] < 1


def test_it_counts_down_and_closes(qtbot, parts, answer, seconds):  # noqa: F811
    seconds(1.2)
    window = patched(qtbot, parts, answer)
    view = window.overview
    qtbot.waitUntil(lambda: view.counting, timeout=30000)
    assert view.title.text() == "Closing in 2 seconds" and view.keep_button.isVisible()
    assert window.isVisible() and window.tab_count() == 0
    qtbot.waitUntil(lambda: view.title.text() == "Closing in 1 second", timeout=3000)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


@pytest.mark.parametrize("way", ["button", "escape", "builds", "file"])
def test_it_can_be_kept_open(qtbot, parts, answer, seconds, tmp_path, way):  # noqa: F811
    seconds(0.8)
    window = patched(qtbot, parts, answer)
    view = window.overview
    qtbot.waitUntil(lambda: view.counting, timeout=30000)
    if way == "button":
        view.keep_button.click()
    elif way == "escape":
        qtbot.keyClick(view.keep_button, Qt.Key.Key_Escape)
    elif way == "builds":
        window.show_builds()
    else:
        window.open_path(str(tmp_path / "missing.patch"))
    qtbot.wait(1300)
    assert window.isVisible()
    if way != "builds":
        assert not view.counting and view.title.text() == "Done"
        return
    # the time starts again when somebody can see it
    window.leave_builds()
    assert window.isVisible() and window.stack.currentWidget() is view
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


def test_without_the_option_it_stays(qtbot, parts, answer):  # noqa: F811
    parts[1].set("close_after_all", False)
    window = patched(qtbot, parts, answer)
    view = window.overview
    qtbot.waitUntil(lambda: view.over, timeout=30000)
    qtbot.wait(200)
    assert window.isVisible() and not view.counting and view.title.text() == "Done"
    assert view.close_button.toolTip() == "Close FlowCodr"
    view.close_button.click()
    assert not window.isVisible()


def test_stop_leaves_the_rest_alone(qtbot, tmp_path, team, answer):  # noqa: F811
    patches = [team.patch({5 + 12 * i: f"part {i}"}) for i in range(3)]
    window = start(qtbot, store_of(tmp_path, team), folder_of(tmp_path, patches), count=3)
    messages(window)
    hook(team.repo, "pre-commit", "sleep 1")
    answer()
    window.patch_all()
    view = window.overview
    qtbot.waitUntil(lambda: view.entries[0].state == "active", timeout=20000)
    view.stop_button.click()
    assert view.title.text() == "Stopping" or view.stopped
    qtbot.waitUntil(lambda: view.over, timeout=30000)
    assert [entry.state for entry in view.entries] == ["done", "skipped", "skipped"]
    assert view.entries[1].note == "Not started" and view.title.text() == "Stopped"
    assert team.on_server()[0] == "Part 0"
    assert run(team.repo, "status", "--porcelain", "-uno") == b""
    assert window.isVisible() and window.tab_count() == 2
    # and it can go on
    window.patch_all()
    assert window.overview is view and not view.over and len(view.entries) == 2
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    assert team.on_server()[:3] == ["Part 2", "Part 1", "Part 0"]


def test_it_is_not_closed_while_it_works(qtbot, parts, answer, seconds):  # noqa: F811
    seconds(60)
    window = patched(qtbot, parts, answer)
    view = window.overview
    window.tab_bar.tabCloseRequested.emit(0)
    assert window.overview is view
    qtbot.waitUntil(lambda: view.over, timeout=30000)
    window.tab_bar.tabCloseRequested.emit(0)
    assert window.overview is None and window.isVisible()
    assert window.stack.currentWidget() is window.empty


def test_unsaved_settings_stop_the_closing(qtbot, parts, answer, monkeypatch):  # noqa: F811
    parts[1].set("stay_for_notes", False)
    window = start(qtbot, parts[1], parts[0], count=2)
    monkeypatch.setattr(window.build_view, "can_close", lambda: False)
    answer()
    window.patch_all()
    view = window.overview
    qtbot.waitUntil(lambda: view.over and not view.counting, timeout=30000)
    qtbot.wait(100)
    assert window.isVisible() and not window._closing_done
    monkeypatch.undo()
