"""What the window looks like and what it says: activity, status texts, rows, buttons, tooltips."""

import re
from itertools import pairwise

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QAbstractButton, QApplication
from test_finish import applied, remote  # noqa: F401
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from flowcodr.components import ElidedLabel, StatusBanner, brief
from flowcodr.dialogs import SettingsDialog
from flowcodr.history import HistoryDialog
from flowcodr.review import FILTER_FROM, TAB_COMPARE, TAB_LOG

LEFT = Qt.MouseButton.LeftButton


def test_the_spinner_is_at_the_bottom_right(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    status = tab.status
    for background in ("", "Checking for updates…"):
        status.set_background(background)
        QApplication.processEvents()
        right = status.spinner.mapTo(window, QPoint(status.spinner.width(), 0)).x()
        assert window.width() - right == 12
    status.set_background("")
    assert not status._timer.isActive()


# the status bar gives a status, not sentences


@pytest.mark.parametrize(
    ("full", "short"),
    [
        ("Push failed. Your commit is safe locally.\nmore", "Push failed"),
        ("Matches app", "Matches app"),
        ("No longer matches: main.cpp was changed.", "No longer matches: main.cpp was changed"),
        ("Pushed abc to origin/v1.2 Beta", "Pushed abc to origin/v1.2 Beta"),
        ("", ""),
    ],
)
def test_brief(full, short):
    assert brief(full) == short


def test_long_messages_stay_in_the_tooltip(qtbot):
    status = StatusBanner()
    qtbot.addWidget(status)
    status.set("Push failed. Your commit is safe locally.", "error")
    assert status.label.text() == "Push failed"
    assert status.label.toolTip() == "Push failed. Your commit is safe locally."
    assert status.height() == 28


SENTENCE = re.compile(r"\.$|\. [A-Z]|\b(you|your|click|nothing|please)\b", re.IGNORECASE)


def test_the_whole_way_is_told_in_short_status_texts(
    qtbot,
    tmp_path,
    repo,
    patch,
    remote,  # noqa: F811
    monkeypatch,
):
    said = []
    show = StatusBanner._show

    def listen(self, message, tone):
        show(self, message, tone)
        said.append(self.label.text())

    monkeypatch.setattr(StatusBanner, "_show", listen)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    applied(qtbot, window, tab)
    tab.commit_panel.editor.setPlainText("Return two")
    window.primary()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    window.primary()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    window.close_tab(tab)
    window.open_paths([str(tmp_path / "sample.patch")])
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=15000)
    again = window.current_tab()
    qtbot.waitUntil(lambda: "Already applied" in again.status_label.text(), timeout=15000)
    assert again.status_label.text() == "Already applied and pushed to origin/master"
    assert len(said) > 6
    assert [line for line in said if SENTENCE.search(line) or len(line) > 90] == []


def test_a_long_status_is_cut_with_dots(qtbot):
    label = ElidedLabel("a long status text " * 20)
    qtbot.addWidget(label)
    label.resize(120, 20)
    assert label.minimumSizeHint().width() == 40
    assert not label.grab().isNull()


# rows, pages and buttons


def test_the_repository_row_is_above_the_patch(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)

    def top(widget):
        return widget.mapTo(tab, QPoint(0, 0)).y()

    order = [tab.repos, tab.repo_buttons[0], tab.scan_strip, tab.patch_label, tab.files]
    assert all(top(a) + a.height() <= top(b) for a, b in pairwise(order))
    assert len({top(button) for button in tab.repo_buttons}) == 1


def test_the_pages_have_the_usual_order(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    names = [tab.tabs.tabText(i).split()[0] for i in range(tab.tabs.count())]
    assert names == ["Compare", "Notes", "Commit", "Patch", "Build", "Log"]
    # without a report there are no notes and without a test no build, and the keys count the pages that are there
    assert not tab.tabs.isTabVisible(1) and not tab.tabs.isTabVisible(4)
    shown = [i for i in range(tab.tabs.count()) if tab.tabs.isTabVisible(i)]
    assert len(shown) == 4
    for number, i in enumerate(shown):
        assert tab.tabs.tabToolTip(i) == f"{names[i]} (Alt+{number + 1})"
        tab.set_page(number)
        assert tab.tabs.currentIndex() == i


def test_buttons_without_text_have_a_name_and_a_tooltip(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    groups = (tab.repo_buttons, tab.code_buttons, tab.file_buttons, window.rail_buttons)
    for button in [button for group in groups for button in group]:
        assert not button.text()
        assert not button.icon().isNull()
        assert button.toolTip()
        assert button.accessibleName()


def test_the_rail_shows_the_tools_of_the_patch_in_front(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    first = ready(qtbot, window)
    other = tmp_path / "other.patch"
    other.write_bytes(patch.data.replace(b"return 2", b"return 3"))
    window.open_paths([str(other)])
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=15000)
    for tab in window.tabs():
        window.select_tab(tab)
        assert window.rail_tools.currentWidget() is tab.palette_bar
        assert tab.cleanup_button.isVisible() and tab.references_button.isVisible()
    for tab in window.tabs():
        window.close_tab(tab)
    assert window.rail_tools.count() == 1
    assert first not in window.tabs()


def test_the_view_buttons_are_only_there_for_the_comparison(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    for page in (TAB_LOG, TAB_COMPARE):
        tab.tabs.setCurrentIndex(page)
        for part in (tab.view_bar, tab.steps_bar):
            assert part.isVisible() is (page == TAB_COMPARE)
        assert tab.apply_button.isVisible()


def test_the_search_opens_from_its_button_and_closes_with_escape(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert not tab.find_text.isVisible()
    qtbot.mouseClick(tab.find_button, LEFT)
    assert tab.find_text.isVisible() and not tab.find_button.isVisible()
    qtbot.keyClicks(tab.find_text, "return")
    qtbot.keyClick(tab.find_text, Qt.Key.Key_Escape)
    assert not tab.find_text.text()
    assert tab.find_button.isVisible() and not tab.find_text.isVisible()


def test_a_short_file_list_has_no_filter_until_it_is_wanted(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert len(tab.patch.files) < FILTER_FROM
    assert not tab.file_filter.isVisible()
    tab.focus_filter()
    assert tab.file_filter.isVisible()
    qtbot.keyClick(tab.file_filter, Qt.Key.Key_Escape)
    assert not tab.file_filter.isVisible()


def test_a_long_path_leaves_the_file_buttons_their_room(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    window.resize(1000, 900)
    QApplication.processEvents()
    for button in tab.file_buttons:
        if button.isVisible():
            right = button.mapTo(tab, QPoint(button.width(), 0)).x()
            assert right <= tab.width()


def test_tooltips_name_the_shortcut_in_brackets(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    tips = [w.toolTip() for w in window.findChildren(QAbstractButton) if w.toolTip()]
    assert "History (Ctrl+H)" in tips
    assert [tip for tip in tips if " · " in tip] == []
    named = [w.accessibleName() for w in window.findChildren(QAbstractButton)]
    assert [name for name in named if "Ctrl+" in name] == []


def test_a_tab_shows_its_full_name(qtbot, tmp_path, repo, patch):
    name = f"{'a-very-long-patch-name-' * 4}end.patch"
    window = make_window(qtbot, tmp_path, repo, patch, name=name)
    ready(qtbot, window)
    assert window.tab_bar.tabToolTip(0).split("\n")[0] == name


# settings and recovery


def test_the_font_size_has_visible_buttons(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    size = dialog.font_size
    start = size.value()
    for button in (size.less, size.more):
        assert button.isVisible() and button.width() >= 24 and button.height() >= 24
        assert not button.icon().isNull()
    qtbot.mouseClick(size.more, LEFT)
    qtbot.mouseClick(size.more, LEFT)
    assert size.value() == start + 2
    qtbot.mouseClick(size.less, LEFT)
    assert size.value() == start + 1
    size.box.setValue(size.box.maximum())
    assert not size.more.isEnabled() and size.less.isEnabled()
    size.box.setValue(size.box.minimum())
    assert size.more.isEnabled() and not size.less.isEnabled()


def test_the_history_opens_the_recovery_folder(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    folders = []
    monkeypatch.setattr(QDesktopServices, "openUrl", folders.append)
    button = next(b for b in dialog.findChildren(QAbstractButton) if "Recovery folder" in b.text())
    qtbot.mouseClick(button, LEFT)
    assert len(folders) == 1


# a commit in another program


def test_a_partial_commit_in_another_program(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    applied(qtbot, window, tab)
    first = tab.review.patch.files[0].path
    run(repo, "add", "--", first)
    run(repo, "commit", "-qm", "Half of it")
    tab.look_outside(force=True)
    qtbot.waitUntil(lambda: "Partly committed" in tab.status_label.text(), timeout=10000)
    assert tab.status_label.text() == "Partly committed, 1 file left"
    assert tab.stage == "applied"
    run(repo, "add", "-u")
    run(repo, "commit", "-qm", "The rest")
    tab.look_outside(force=True)
    qtbot.waitUntil(lambda: tab.stage == "committed", timeout=10000)
    assert "not pushed" in tab.status_label.text() or "no upstream" in tab.status_label.text()
