"""The history is there at once and fills up in the background."""

import json
import threading
import time
import zipfile

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_finish import applied
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from flowcodr.components import FileRow
from flowcodr.history import SEARCHED, HistoryView, fate
from flowcodr.storage import HistoryEntry, Store


@pytest.fixture
def window(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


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
    qtbot.waitUntil(lambda: dialog.list.topLevelItemCount() == 3, timeout=10000)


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
    assert dialog.search.placeholderText() == "Search patch, repository, commit or file"

    def place(widget):
        return widget.mapTo(dialog, widget.rect().topLeft())

    assert place(dialog.list).x() < place(dialog.files).x()
    assert place(dialog.title).y() < place(dialog.detail).y() < place(dialog.files).y()
    assert all(place(button).y() > place(dialog.files).y() for button in dialog.buttons)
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
    names = [dialog.list.topLevelItem(i).text(1) for i in range(dialog.list.topLevelItemCount())]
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
    texts = [dialog.list.topLevelItem(i).text(3) for i in range(2)]
    assert any("From another program" in text for text in texts)
    assert any(entry.subject == "From another program" for entry in dialog.entries)


def test_only_searched_entries_claim_that_no_commit_exists(qtbot, window):
    add(window.store, SEARCHED + 2)
    dialog = open_history(qtbot, window)
    assert dialog.list.topLevelItem(0).text(3) == "Applied, no commit found"
    assert dialog.list.topLevelItem(SEARCHED + 1).text(3) == "Applied"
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
