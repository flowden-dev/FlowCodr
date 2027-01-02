"""What can be done with an open patch besides applying it: its files, copies and drafts, going
through it, and what is said when something is not possible."""

from pathlib import Path

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from test_code_tools import hub, show, spot, window  # noqa: F401
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from flowcodr import desktop, review
from flowcodr.engine import ApplyError
from flowcodr.patch import Patch, PatchError
from flowcodr.review import TAB_BUILD, TAB_SOURCE, misfit_text

EDITOR = desktop.Editor("x", "My editor", "x", ("{file}", "{line}"))


@pytest.fixture
def tab(window):  # noqa: F811
    return window.current_tab()


def says(tab) -> str:
    return tab.status.label.toolTip() or tab.status.label.text()


# a file of the patch


def test_the_menu_of_a_file(qtbot, tab, menus, monkeypatch):
    opened, revealed = menus("review"), []
    monkeypatch.setattr(review, "reveal", revealed.append)
    row = tab.files.visualItemRect(tab.files.item_of(1)).center()
    tab._file_menu(row)
    assert tab._current == 1, "a right click chooses the file"
    actions = {action.text(): action for action in opened[0].actions() if action.text()}
    assert list(actions)[1:] == ["Open in editor", "Open folder", "Copy path"]
    reviewed = 1 in tab._reviewed
    marks = ("Mark as reviewed", "Mark as not reviewed")
    assert list(actions)[0] == marks[reviewed]
    actions["Open folder"].trigger()
    actions["Copy path"].trigger()
    path = tab.patch.files[1].path
    assert revealed == [Path(tab.target()) / path] and QApplication.clipboard().text() == path
    actions[marks[reviewed]].trigger()
    assert (1 in tab._reviewed) is not reviewed
    tab._file_menu(row)
    assert opened[1].actions()[0].text() == marks[not reviewed]
    # below the files there is nothing
    tab._file_menu(QPoint(5, 5000))
    assert len(opened) == 2


def test_the_explorer_may_fail(tab, monkeypatch):
    def refuse(_):
        raise OSError("not allowed")

    monkeypatch.setattr(review, "reveal", refuse)
    tab._reveal_file()
    assert "not allowed" in says(tab) and tab.status.tone == "error"


def test_a_file_opens_at_its_line(qtbot, window, monkeypatch):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    opened, found = [], [EDITOR, None, EDITOR]
    monkeypatch.setattr(review, "resolve_editor", lambda *_: found.pop(0))

    def start(editor, path, line, root):
        if not found:
            raise OSError("not allowed")
        opened.append((path.name, line))
        return True

    monkeypatch.setattr(review, "open_in_editor", start)
    tab.show_line("hub.cpp", 4, False)
    for words in ("Opened in My editor: hub.cpp", "No editor found", "not allowed"):
        tab._open_in_editor()
        qtbot.waitUntil(lambda words=words: words in says(tab), timeout=5000)
    assert opened == [("hub.cpp", 4)]


def test_a_new_file_is_not_there_yet(qtbot, tmp_path, repo):
    patch = Patch.parse(
        b"diff --git a/new.txt b/new.txt\nnew file mode 100644\n--- /dev/null\n+++ b/new.txt\n"
        b"@@ -0,0 +1 @@\n+x\n",
        "new.patch",
    )
    window = make_window(qtbot, tmp_path, repo, patch)  # noqa: F811
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    tab._open_in_editor()
    assert tab.status.label.text() == "File not created yet: new.txt"
    tab.tabs.setCurrentIndex(TAB_BUILD)
    tab._open_problem(str(repo / "gone.cpp"), 3)
    assert "gone.cpp" in tab.status.label.text()


def test_the_folder_of_the_repository(tab, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    tab._open_repo()
    assert opened == [str(tab.target())]


# going through it


def test_the_search_for_a_file_ends_in_the_list(qtbot, tab):
    tab.focus_filter()
    tab.file_filter.setText("notes")
    qtbot.waitUntil(lambda: len(tab._visible_rows()) == 1)
    tab._filter_accept()
    assert tab.current_change().path == "notes.txt"
    tab.step_file(1)
    assert tab.host.notice.text() == "Only file"
    tab.file_filter.setText("no such file")
    qtbot.waitUntil(lambda: tab._visible_rows() == [])
    tab._filter_accept()
    assert tab.current_change() is not None
    tab.file_filter.clear()


def test_a_selected_word_goes_into_the_search(qtbot, window):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "total +=")
    tab.show_line("hub.cpp", tab.diff.right.lines.numbers[row], True)
    mark = tab.diff.right.word_mark(row, column, 5, "#ffffff")
    tab.diff.right.setTextCursor(mark.cursor)
    tab.focus_find()
    assert tab.find_text.text() == "total"


def test_changes_without_a_change(qtbot, tmp_path, repo):
    """Only the name is different, so there is nothing to go to."""
    patch = Patch.parse(
        b"diff --git a/hello.cpp b/hi.cpp\nsimilarity index 100%\nrename from hello.cpp\n"
        b"rename to hi.cpp\n",
        "name.patch",
    )
    window = make_window(qtbot, tmp_path, repo, patch)  # noqa: F811
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    tab.step_change(1)
    assert window.notice.text() == "No changes"
    window.notice.clear()
    tab.look_on(1)
    assert window.notice.text() == "No changes"


# copies, drafts and edits


def test_a_copy_is_saved(qtbot, tab, tmp_path, monkeypatch):
    target = tmp_path / "copy.patch"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    tab._save_copy()
    assert target.read_bytes() == tab.patch.data and "copy.patch" in says(tab)
    # with a draft the copy has what is on the screen
    tab.tabs.setCurrentIndex(TAB_SOURCE)
    tab._edit_draft()
    tab.source_view.selectAll()
    tab.source_view.insertPlainText("draft")
    tab._save_copy()
    assert target.read_bytes() == b"draft"
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: told.append(args[2]))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(tmp_path / "no/a"), ""))
    tab._save_copy()
    assert told
    tab._discard_draft()


def test_a_draft_is_thrown_away(qtbot, tab):
    tab.tabs.setCurrentIndex(TAB_SOURCE)
    tab._discard_draft()
    tab._edit_draft()
    tab.source_view.insertPlainText("x")
    assert tab._draft_dirty and "check required" in tab.status.label.text()
    tab._discard_draft()
    wait_idle(qtbot, tab.window())
    assert not tab._draft_dirty and tab.review
    assert tab.source_view.toPlainText().encode() == tab.patch.data


def test_a_draft_that_is_no_patch(qtbot, tab):
    tab.tabs.setCurrentIndex(TAB_SOURCE)
    tab._edit_draft()
    tab.source_view.setPlainText("nothing")
    tab._use_draft()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=5000)
    assert tab.status.tone == "error" and tab._draft_dirty, "the text stays, so it can be mended"
    tab._discard_draft()


def test_why_a_result_cannot_be_edited(qtbot, window, monkeypatch):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    monkeypatch.setattr(review, "edit_blocker", lambda change: "it is a picture")
    tab.edit_result()
    assert tab.status.label.text() == "hub.cpp is not editable: it is a picture"
    monkeypatch.setattr(review, "edit_blocker", lambda change: "")

    def refuse(content):
        raise PatchError("mixed line endings")

    monkeypatch.setattr(review, "editable", refuse)
    tab.edit_result()
    assert "mixed line endings" in tab.status.label.text() and tab._editing is None


# repositories


def test_a_repository_is_added_from_a_patch(qtbot, tmp_path, repo, hub, monkeypatch):  # noqa: F811
    from flowcodr.storage import Store
    from flowcodr.window import MainWindow

    other = tmp_path / "other"
    other.mkdir()
    run(other, "init", "-q")
    store = Store(tmp_path / "settings")
    store.remember(other)
    path = tmp_path / "sample.patch"
    path.write_bytes(hub.data)
    window = MainWindow(store, [str(path)])  # noqa: F811
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=15_000)
    tab = window.current_tab()
    assert not tab.review
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
    tab.add_repo()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    tab.add_repo()
    wait_idle(qtbot, window)
    assert tab.status.tone == "error", "a folder without Git is none"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(repo))
    window.add_repo()
    qtbot.waitUntil(lambda: bool(tab.review), timeout=15_000)
    assert tab.target() == str(repo) and str(repo) in window.saved_repos()


def test_a_repository_that_is_removed_from_the_list(qtbot, window, tab):  # noqa: F811
    root = tab.target()
    window.store.forget(root)
    tab.forget_repos([root])
    wait_idle(qtbot, window)
    assert not tab.review and not tab.ack.isChecked()


def test_a_cell_of_the_scan_chooses_its_repository(qtbot, tmp_path, repo, patch):
    other = tmp_path / "second"
    run(repo, "clone", "-q", str(repo), str(other))
    run(other, "config", "core.autocrlf", "false")
    window = make_window(qtbot, tmp_path, repo, patch, (other,))  # noqa: F811
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=15_000)
    tab = window.current_tab()
    assert not tab.review, "two of them fit, so somebody has to choose"
    tab._pick_repo(str(other))
    wait_idle(qtbot, window)
    assert tab.target() == str(other)


# when something goes wrong


def test_what_does_not_fit():
    assert misfit_text(ValueError("one\ntwo")) == "Check failed: one"


def test_a_failed_apply_names_its_recovery_copy(qtbot, tab, monkeypatch, tmp_path):
    """Files may be half written, so the way back is the first thing to know."""
    told = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: told.append(args[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: told.append(args[2]))
    backup = tmp_path / "backup.zip"

    def broken(*_, **__):
        raise ApplyError("The drive is full.", backup)

    monkeypatch.setattr(tab.engine, "apply", broken)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=10_000)
    assert "backup.zip" in tab.diagnostics.toPlainText() and tab.status.tone == "error"
    assert "drive is full" in says(tab) and tab._last_backup == backup


def test_the_message_of_the_commit_is_copied(tab):
    tab.commit_panel.set_message("")
    assert tab._copy_commit() is False
    tab.commit_panel.set_message("Change the hub")
    assert tab._copy_commit() is True
    assert QApplication.clipboard().text() == "Change the hub"


def test_another_encoding_shows_the_file_again(qtbot, window):  # noqa: F811
    tab = show(qtbot, window, "notes.txt")
    before = tab.diff.rendered
    index = next(i for i in range(tab.encoding.count()) if "1252" in tab.encoding.itemText(i))
    tab.encoding.setCurrentIndex(index)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: tab.diff.rendered is not before, timeout=5000)
    assert Qt.MouseButton.LeftButton and tab.diff.rendered.left
