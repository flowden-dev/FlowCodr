"""The history is there at once and fills up in the background."""

import json
import threading
import time
import zipfile
from datetime import date, timedelta

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_finish import applied
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from flowcodr.components import ROLE_INFO, FileRow
from flowcodr.history import SEARCHED, HistoryView, fate
from flowcodr.projects import Scope
from flowcodr.storage import HistoryEntry, Store


@pytest.fixture
def window(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


def lines(dialog):
    """The entries on screen, without the days between them."""
    items = [dialog.list.topLevelItem(i) for i in range(dialog.list.topLevelItemCount())]
    return [item for item in items if item.data(0, ROLE_INFO) is None]


def days(dialog):
    items = [dialog.list.topLevelItem(i) for i in range(dialog.list.topLevelItemCount())]
    return [head.text for item in items if (head := item.data(0, ROLE_INFO)) is not None]


def open_history(qtbot, window) -> HistoryView:
    window.show_history()
    dialog = window.history_view
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    return dialog


def add(store, count, **values):
    now = time.time()
    for n in range(count):
        store.add_history(
            HistoryEntry(
                now - 60 * n, f"{n:03}.patch", "/none", files=("src/a.cpp", "b.py"), **values
            )
        )


def test_the_window_does_not_wait_for_the_disk(qtbot, window, monkeypatch):
    add(window.store, 3)
    release, real = threading.Event(), Store.history

    def slow(self):
        release.wait(20)
        return real(self)

    monkeypatch.setattr(Store, "history", slow)
    window.show_history()
    dialog = window.history_view
    assert dialog.isVisible()
    assert dialog.list.topLevelItemCount() == 0
    release.set()
    qtbot.waitUntil(lambda: len(lines(dialog)) == 3, timeout=10000)


def test_closing_does_not_wait_for_a_running_read(qtbot, window, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(Store, "history", lambda self: release.wait(20) and [])
    window.show_history()
    started = time.monotonic()
    window.show_patches()
    assert time.monotonic() - started < 2
    assert window._retired
    release.set()
    qtbot.waitUntil(lambda: not window._retired, timeout=10000)


def test_the_details_are_beside_the_list(qtbot, window):
    applied(qtbot, window, window.current_tab())
    dialog = open_history(qtbot, window)
    assert dialog.search.placeholderText() == "Search patch, commit or file"

    def place(widget):
        return widget.mapTo(dialog, widget.rect().topLeft())

    assert place(dialog.list).x() < place(dialog.files).x()
    assert place(dialog.title).y() < place(dialog.detail).y() < place(dialog.files).y()
    # what can be done is above the list
    assert all(place(button).y() < place(dialog.list).y() for button in dialog.buttons)
    assert dialog.title.text() == "sample.patch"
    rows = dialog.files.rows
    assert [row.path for row in rows] == [c.path for c in window.current_tab().patch.files]
    assert all(row.kind and row.counts for row in rows)
    assert dialog.files.grab().width() > 0
    dialog.files.selectAll()
    qtbot.keyClick(dialog.files, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text().split("\n") == [row.path for row in rows]


def test_an_entry_without_its_recovery_copy_still_lists_the_files(qtbot, window):
    add(window.store, 1)
    dialog = open_history(qtbot, window)
    assert dialog.files.rows == (FileRow("src/a.cpp"), FileRow("b.py"))
    assert not any(button.isEnabled() for button in dialog.buttons)


def test_recovery_copies_of_earlier_versions_come_in_later(qtbot, window, patch):
    folder = window.store.folder / "backups"
    folder.mkdir(exist_ok=True)
    manifest = {
        "patch": "old.patch",
        "created_utc": "20260101T100000Z",
        "repo": "/old",
        "files": [],
    }
    with zipfile.ZipFile(folder / "old.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("reviewed.patch", patch.data)
    add(window.store, 2)
    window.store.set("backups_imported", False)
    dialog = open_history(qtbot, window)
    names = [item.text(1) for item in lines(dialog)]
    assert names == ["000.patch", "001.patch", "old.patch"]
    assert window.store.backups_imported()
    dialog.search.setText("old.patch")
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    assert dialog.files.rows == (FileRow("hello.cpp", "Modified", (1, 1)),)
    assert dialog.open_button.isEnabled()


def test_the_import_can_be_interrupted(qtbot, window, patch, monkeypatch):
    from flowcodr import storage

    folder = window.store.folder / "backups"
    folder.mkdir(exist_ok=True)
    for name in ("one.zip", "two.zip"):
        (folder / name).write_bytes(b"")
    window.store.set("backups_imported", False)
    begun, release = threading.Event(), threading.Event()

    def slow(file):
        begun.set()
        release.wait(20)

    monkeypatch.setattr(storage, "_from_backup", slow)
    window.show_history()
    qtbot.waitUntil(begun.is_set, timeout=10000)
    window.show_patches()
    release.set()
    qtbot.waitUntil(lambda: not window._retired, timeout=10000)
    # it starts again next time
    assert not window.store.backups_imported()


def test_a_commit_shows_up_in_its_row(qtbot, window, repo):
    applied(qtbot, window, window.current_tab())
    run(repo, "commit", "-qam", "From another program")
    add(window.store, 1)
    dialog = open_history(qtbot, window)
    texts = [item.text(3) for item in lines(dialog)]
    assert any("From another program" in text for text in texts)
    assert any(entry.subject == "From another program" for entry in dialog.entries)


def test_only_searched_entries_claim_that_no_commit_exists(qtbot, window):
    add(window.store, SEARCHED + 2)
    dialog = open_history(qtbot, window)
    assert lines(dialog)[0].text(3) == "Applied, no commit found"
    assert lines(dialog)[SEARCHED + 1].text(3) == "Applied"
    assert fate(HistoryEntry(0, "a", "b"), False)[2] == "Applied"


def test_the_width_of_the_details_is_kept(qtbot, window):
    dialog = open_history(qtbot, window)
    dialog.parts.moveSplitter(dialog.parts.width() - 333, 1)
    wide = dialog.parts.sizes()[1]
    assert abs(wide - 333) <= 2 and window.place("history_split", 1) == (wide,)
    dialog.parts.setSizes([600, 300])
    dialog.divide()
    assert dialog.parts.sizes()[1] == wide


def test_the_keyboard_is_enough(qtbot, window):
    applied(qtbot, window, window.current_tab())
    add(window.store, 1)
    view = open_history(qtbot, window)
    assert view.search.hasFocus()
    qtbot.keyClicks(view.search, "sample")
    qtbot.keyClick(view.search, Qt.Key.Key_Down)
    assert view.list.hasFocus() and view.current().patch == "sample.patch"
    qtbot.waitUntil(lambda: view.open_button.isEnabled(), timeout=10000)
    qtbot.keyClick(view.list, Qt.Key.Key_Return)
    assert window.shows_patches()


def test_many_files_stay_readable(qtbot):
    from flowcodr.components import FileList

    files = FileList()
    qtbot.addWidget(files)
    files.show_rows(tuple(FileRow(f"src/{n}.cpp", "Modified", (n, 1)) for n in range(1200)))
    assert files.count() == files.LIMIT + 1
    assert files.item(files.LIMIT).text() == "… 200 more"
    files.show_rows((FileRow("a.png", "Added", None, True), FileRow("b.txt", "Deleted", (3, 0))))
    files.show()
    files.grab()
    assert files.count() == 2


def test_an_undo_goes_on_when_the_history_is_closed(qtbot, window, repo):
    tab = window.current_tab()
    applied(qtbot, window, tab)
    window.close_tab(tab)
    dialog = open_history(qtbot, window)
    dialog._undo()
    window.show_patches()
    qtbot.waitUntil(window.idle, timeout=10000)
    assert run(repo, "status", "--porcelain") == b""


def test_the_days_have_their_own_lines(qtbot, window):
    now = time.time()
    for i, age in enumerate((0, 10, 86400, 86400 * 40)):
        window.store.add_history(HistoryEntry(now - age, f"{i}.patch", "/repo", files=("a",)))
    dialog = open_history(qtbot, window)
    assert days(dialog)[:2] == ["Today", "Yesterday"] and len(days(dialog)) == 3
    # the arrow keys go past them
    dialog.list.setFocus()
    seen = [dialog.current().patch]
    for _ in range(3):
        qtbot.keyClick(dialog.list, Qt.Key.Key_Down)
        seen.append(dialog.current().patch)
    assert seen == ["0.patch", "1.patch", "2.patch", "3.patch"]
    dialog.search.setText("2.patch")
    assert days(dialog) == ["Yesterday"] and dialog.search.note == "1"
    dialog.grab()


def test_back_to_the_history(qtbot, window):
    applied(qtbot, window, window.current_tab())
    assert window.current_tab().finish_button.text().strip() == "Close"
    dialog = open_history(qtbot, window)
    dialog._open()
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    tab = window.current_tab()
    button = tab.finish_button if tab.finish_button.isVisible() else tab.back_button
    assert button.isVisible() and button.text().strip() == "Back"
    assert button.toolTip() == "Back to the history (Ctrl+Q)"
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert window.shows_history() and window.isVisible() and window.tab_count() == 1
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    assert dialog.current() is not None
    # the patch that was there before still closes as usual
    window.show_patches()
    assert window.way_back(window.current_tab()) == ""


def test_the_last_patch_from_the_history_leads_back_too(qtbot, window):
    applied(qtbot, window, window.current_tab())
    window.close_tab(window.current_tab())
    dialog = open_history(qtbot, window)
    for leave in (
        lambda: window.finish(),
        lambda: window.close_front(),
        lambda: window._close_requested(0),
    ):
        dialog._open()
        qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=10000)
        assert window.shows_patches()
        leave()
        assert window.shows_history() and window.isVisible() and not window.tab_count()


def menu_of(dialog, menus, row: int = 0):
    item = lines(dialog)[row]
    dialog._menu(dialog.list.visualItemRect(item).center())
    return {action.text().split("\t")[0]: action for action in menus[-1].actions() if action.text()}


def test_the_menu_of_an_entry(qtbot, window, repo, menus, monkeypatch):
    opened = menus("history", "repomenu", "scopes")
    revealed = []
    monkeypatch.setattr("flowcodr.history.reveal", revealed.append)
    window.projects.create("Harbor")
    applied(qtbot, window, window.current_tab())
    dialog = open_history(qtbot, window)
    found = menu_of(dialog, opened)
    assert list(found)[:5] == ["Open", "Undo", "Copy commit ID", "Copy name", "Show recovery copy"]
    assert found["Undo"].isEnabled() and not found["Copy commit ID"].isEnabled()
    found["Copy name"].trigger()
    assert QApplication.clipboard().text() == "sample.patch"
    found["Show recovery copy"].trigger()
    assert revealed and revealed[0].suffix == ".zip"
    found["Add to favorites"].trigger()
    assert window.projects.is_favorite(str(repo))
    found["Undo"].trigger()
    qtbot.waitUntil(lambda: window.idle() and not dialog.busy(), timeout=10000)
    assert run(repo, "status", "--porcelain") == b"" and dialog.current().undone
    found = menu_of(dialog, opened)
    assert not found["Undo"].isEnabled()
    found["Show in Repositories"].trigger()
    assert window.shows_repos() and window.repo_view.chosen == [str(repo)]


def test_the_menu_of_a_repository_that_is_gone(qtbot, window, tmp_path, menus):
    """The entry stays, and everything that needs the folder is switched off."""
    opened = menus("history", "repomenu", "scopes")
    window.store.add_history(
        HistoryEntry(time.time(), "a.patch", str(tmp_path / "gone"), commit_id="a" * 40)
    )
    dialog = open_history(qtbot, window)
    found = menu_of(dialog, opened)
    for text in ("Open", "Undo", "Show in Repositories", "Open folder", "Show recovery copy"):
        assert not found[text].isEnabled(), text
    assert "Add to favorites" not in found
    found["Copy commit ID"].trigger()
    assert QApplication.clipboard().text() == "a" * 40
    # the line of a day has no menu
    count = len(opened)
    head = dialog.list.visualItemRect(dialog.list.topLevelItem(0))
    dialog._menu(head.center())
    assert len(opened) == count


def test_only_the_patches_of_one_repository(qtbot, window, tmp_path, repo):
    store = window.store
    for name in ("alpha", "beta", "alpha"):
        store.add_history(HistoryEntry(time.time(), f"{name}.patch", str(tmp_path / name)))
    dialog = open_history(qtbot, window)
    window.show_history_of(str(tmp_path / "alpha"))
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    assert [item.text(1) for item in lines(dialog)] == ["alpha.patch"] * 2
    window.projects.show(Scope(favorites=True))
    dialog.search.clear()
    qtbot.waitUntil(lambda: lines(dialog) == [], timeout=10000)
    assert dialog.title.text() == "No match"


def test_problems_are_named(qtbot, window, tmp_path, monkeypatch):
    backup = tmp_path / "broken.zip"
    backup.write_bytes(b"no archive")
    window.store.add_history(
        HistoryEntry(time.time(), "a.patch", str(tmp_path), backup=str(backup), files=("x",))
    )
    dialog = open_history(qtbot, window)
    assert [row.path for row in dialog.files.rows] == ["x"]
    dialog._open()
    assert dialog.status.tone == "error" and window.tab_count() == 1
    dialog._undo()
    qtbot.waitUntil(lambda: window.idle() and not dialog.busy(), timeout=10000)
    assert dialog.status.tone == "error"
    monkeypatch.setattr(Store, "history", lambda self: 1 / 0)
    dialog.load()
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    assert dialog.status.label.text() == "History not readable"


def test_the_lines_move_on_at_midnight(qtbot, window, monkeypatch):
    add(window.store, 1)
    dialog = open_history(qtbot, window)
    assert days(dialog) == ["Today"]

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date.today() + timedelta(days=1)

    monkeypatch.setattr("flowcodr.history.date", Tomorrow)
    dialog._tick()
    assert days(dialog) == ["Yesterday"]


def test_an_undo_in_the_status_bar(qtbot, window):
    """The history shares the projects, so a deleted one comes back from here too."""
    dialog = open_history(qtbot, window)
    asked = []
    dialog.offer_undo("Harbor deleted", lambda: asked.append(1))
    assert dialog.status.label.text() == "Harbor deleted"
    dialog.status.action.click()
    assert asked == [1] and dialog.status.label.text() == "Ready"


def test_the_search_ends_where_the_list_ends(qtbot, window):
    window.resize(1600, 900)
    view = open_history(qtbot, window)
    qtbot.wait(20)

    def gap() -> int:
        search = view.search.mapTo(view, view.search.rect().topRight()).x()
        edge = view.list.mapTo(view, view.list.rect().topRight()).x()
        return edge - search

    assert 0 <= gap() <= 20
    sizes = view.parts.sizes()
    view.parts.setSizes([sizes[0] - 200, sizes[1] + 200])
    view.parts.splitterMoved.emit(sizes[0] - 200, 1)
    QApplication.processEvents()
    assert 0 <= gap() <= 20
    # a narrow window loses buttons that the menu of an entry has too, and keeps the search there
    window.resize(1000, 700)
    qtbot.waitUntil(lambda: view.width() < 1000 and 0 <= gap() <= 20, timeout=2000)
    assert view.recovery_button.isHidden() and not view.open_button.isHidden()
