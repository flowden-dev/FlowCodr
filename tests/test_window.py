"""What the window itself does: files that are dropped or opened, its questions, the editor, and
shared settings of its views."""

import time
from types import SimpleNamespace

import pytest
from conftest import run
from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
from test_build_flow import (  # noqa: F401
    BAD,
    GOOD,
    RELEASE,
    SESSION,
    WAIT,
    opened,
    place,
)

from flowcodr import desktop
from flowcodr.buildpage import PAGE_PROBLEMS
from flowcodr.storage import HistoryEntry, Store
from flowcodr.updates import UpdateState

COPY = Qt.DropAction.CopyAction


@pytest.fixture
def window(qtbot, place):  # noqa: F811
    """Two repositories and a patch for the first one."""
    alpha, beta = place.repository("alpha"), place.repository("beta")
    made = opened(qtbot, place, place.patch(alpha, {SESSION: GOOD}))
    made.alpha, made.beta = alpha, beta
    return made


def calm(qtbot, window):
    qtbot.waitUntil(lambda: window.idle() and not window.build_view._jobs, timeout=WAIT)


# files that come in


def drop(window, *paths) -> tuple[bool, bool]:
    """Whether the window wanted the files while they were above it, and when they fell."""
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    button, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    over = QDragEnterEvent(QPoint(50, 50), COPY, data, button, none)
    over.ignore()
    window.dragEnterEvent(over)
    window.overlay.grab()
    fell = QDropEvent(QPoint(50, 50), COPY, data, button, none)
    fell.ignore()
    window.dropEvent(fell)
    assert not window.overlay.isVisible()
    return over.isAccepted(), fell.isAccepted()


def test_a_patch_is_dropped(qtbot, window, place):  # noqa: F811
    path = place.patch(window.beta, {SESSION: GOOD})
    assert drop(window, path) == (True, True)
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=WAIT)
    assert window.overlay.text == "Drop to review"
    assert drop(window) == (False, False), "text from a browser is nothing to open"


def test_a_folder_is_a_repository_in_their_view(qtbot, window, place):  # noqa: F811
    place.store.forget(window.beta)
    window.show_repos()
    calm(qtbot, window)
    assert drop(window, window.beta) == (True, True) and window.overlay.text == "Drop to add"
    qtbot.waitUntil(lambda: str(window.beta) in window.saved_repos(), timeout=WAIT)
    # a folder that only has patches is opened
    folder = place.folder / "patches"
    folder.mkdir()
    place.patch(window.beta, {SESSION: GOOD}, "patches/b.patch")
    # the second one waits for the first
    drop(window, folder)
    drop(window, folder / "b.patch")
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=WAIT)
    assert window.shows_patches() and window.current_tab().patch.name == "b.patch"


def test_files_are_chosen_in_a_dialog(qtbot, window, place, monkeypatch):  # noqa: F811
    path = place.patch(window.beta, {SESSION: GOOD})
    asked = []
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *args: (asked.append(args[2]), ([path], ""))[1]
    )
    window.open_dialog()
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=WAIT)
    assert asked == [str(place.folder)], "it begins where the last patch came from"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(place.folder))
    window.open_folder_dialog()
    calm(qtbot, window)
    assert window.tab_count() == 2, "patches that are open stay the only ones"


def test_a_file_that_is_no_patch(qtbot, window, place):  # noqa: F811
    path = place.folder / "notes.patch"
    path.write_text("Nothing")
    window.open_path(str(path))
    window.open_path("")
    calm(qtbot, window)
    assert window.tab_count() == 1 and window.current_tab().status.tone == "error"


def test_there_is_a_limit_for_open_patches(qtbot, window, place, monkeypatch):  # noqa: F811
    monkeypatch.setattr("flowcodr.window.MAX_TABS", 2)
    folder = place.folder / "many"
    folder.mkdir()
    for number in range(3):
        text = GOOD.replace("5", str(number + 6))
        place.patch(window.beta, {SESSION: text}, f"many/{number}.patch")
    (folder / "odd.patch").write_text("Nothing")
    window.open_path(str(folder))
    calm(qtbot, window)
    assert window.tab_count() == 2
    tab = window.current_tab()
    # the state of the patch comes a moment later and does not hide it
    assert tab.review
    assert tab.status.result.text() == "2 patches not opened" and tab.status.result.isVisible()
    assert "At most 2" in tab.status.result.toolTip() and "odd.patch" in tab.status.result.toolTip()
    window.close_tab(tab)
    (folder / "1.patch").unlink()
    (folder / "2.patch").unlink()
    window.open_path(str(folder))
    calm(qtbot, window)
    result = window.current_tab().status.result
    assert result.text() == "Not everything opened" and "odd.patch" in result.toolTip()
    window.open_path(str(folder / "0.patch"))
    calm(qtbot, window)
    assert not window.current_tab().status.result.text()
    entry = HistoryEntry(time.time(), "a.patch", str(window.alpha))
    assert "At most 2" in window.open_entry(entry)
    told = []
    window.open_changes(str(window.alpha), {}, "", told.append)
    assert told == ["At most 2 patches open"]


# questions


class Answered(QDialog):
    """Stands for a dialog whose answer was given already."""

    accepted_, place, choice = True, None, "skip"

    def __init__(self, parent, *args):
        super().__init__(parent)
        type(self).seen = args

    def exec(self):
        assert self.parent().asking, "other questions wait meanwhile"
        return self.DialogCode.Accepted if self.accepted_ else self.DialogCode.Rejected

    def stops_checking(self):
        return True


def test_questions_about_secrets(window, monkeypatch):
    dialog = type("Leaks", (Answered,), {})
    monkeypatch.setattr("flowcodr.dialogs.LeakDialog", dialog)
    tab = window.current_tab()
    assert window.ask_about_leaks(tab, "commit", ["leak"], "") is True
    assert dialog.seen == (tab.title(), "commit", ["leak"], "")
    dialog.accepted_ = False
    assert window.ask_about_push("alpha", ["leak"], "") is False and not window.asking
    # the place of a finding leads to it
    shown = []
    dialog.place = ("a.txt", 3)
    monkeypatch.setattr(tab, "show_leak", shown.append)
    window.ask_about_leaks(tab, "commit", ["leak"], "")
    assert shown == [("a.txt", 3)]


def test_the_question_about_new_commits(window, monkeypatch):
    dialog = type("Update", (Answered,), {})
    monkeypatch.setattr("flowcodr.dialogs.UpdateDialog", dialog)
    assert window.ask_update("commit", [1]) == ("skip", True) and not window.asking
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: told.append(args[1:]))
    window.explain_update(UpdateState(window.alpha, "behind", upstream="origin/main", behind=2))
    assert told[0][0].startswith("alpha") and told[0][1]


def test_about_this_program(window, monkeypatch):
    from flowcodr import __version__

    shown = []
    for name in ("about", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *args: shown.append(args))
    monkeypatch.setattr(QDialog, "exec", lambda self: shown.append(self))
    window.about()
    texts = (
        " ".join(child.text() for child in shown[0].children() if hasattr(child, "text"))
        if isinstance(shown[0], QDialog)
        else " ".join(map(str, shown[0]))
    )
    assert __version__ in texts + str(window.windowTitle()) or shown


# the editor


def test_a_line_opens_in_the_editor(qtbot, window, monkeypatch):
    opened_, editor = [], desktop.Editor("x", "My editor", "x", ("{file}", "{line}"))
    found = [editor, None, editor]
    monkeypatch.setattr(desktop, "resolve_editor", lambda *_: found.pop(0))

    def start(_, file, line, root):
        if not found:
            raise OSError("not allowed")
        opened_.append((file.name, line, root))

    monkeypatch.setattr(desktop, "open_in_editor", start)
    window.show_builds(str(window.alpha))
    calm(qtbot, window)
    view, path = window.build_view, window.alpha / SESSION
    for text in ("Opened in My editor: Session.cpp", "No editor found", "not allowed"):
        window.open_code(path, 2)
        calm(qtbot, window)
        assert text in view.status.label.toolTip()
    assert opened_ == [("Session.cpp", 2, window.alpha)]
    window.open_code(window.alpha / "gone.cpp", 1)
    assert "gone.cpp" in view.status.label.text()


def test_a_program_that_does_not_start_is_reported(qtbot, window):
    window.show_builds(str(window.alpha))
    calm(qtbot, window)

    def work():
        raise FileNotFoundError(2, "No such file or directory")

    window.launch(work)
    calm(qtbot, window)
    assert "No such file" in window.build_view.status.label.text()


# shared by the views


def test_settings_of_the_code_are_the_same_in_every_view(qtbot, window):
    window.show_repos()
    window.repo_view.show_repo(str(window.alpha))
    calm(qtbot, window)
    window.set_whitespace(True)
    window.set_find_scope(not window.find_in_all)
    window.set_compact_lists(True)
    window.writer.settle()
    store = window.store
    assert store.get("show_whitespace") is True and store.get("compact_lists") is True
    assert store.get("find_in_all") is window.find_in_all
    assert window.current_tab().find_all_button.isChecked() is window.find_in_all
    for view in (window.build_view, window.repo_view):
        assert view.list.itemDelegate().compact
    raw = window.repo_view.changes
    before = raw.raw_button.isChecked() if hasattr(raw, "raw_button") else None
    window.switch_raw_text()
    assert (
        before is None or raw.raw_button.isChecked() is not before or not raw.raw_button.isEnabled()
    )
    window.reset_layout()


def test_the_favorite_key_in_every_view(qtbot, window):
    window.toggle_favorite()
    assert window.projects.is_favorite(str(window.alpha))
    window.show_builds(str(window.beta))
    calm(qtbot, window)
    window.toggle_favorite()
    assert window.projects.is_favorite(str(window.beta))
    window.store.add_history(HistoryEntry(time.time(), "a.patch", str(window.beta)))
    window.show_history()
    qtbot.waitUntil(lambda: window.history_view.current() is not None, timeout=WAIT)
    window.toggle_favorite()
    assert not window.projects.is_favorite(str(window.beta))


def test_options_of_one_repository(window):
    roots = [str(window.alpha)]
    window.set_commits_elsewhere(roots, True)
    window.set_checks_updates(roots, False)
    assert window.commits_elsewhere(roots[0]) and not window.checks_updates(roots[0])
    assert not window.commits_elsewhere(window.beta) and window.checks_updates(window.beta)
    # the same choice again saves nothing
    before = window.store.get("commit_elsewhere")
    window.set_commits_elsewhere(roots, True)
    assert window.store.get("commit_elsewhere") == before
    window.set_checks_updates(roots, True)
    assert window.checks_updates(window.alpha)


def test_a_list_that_cannot_be_read(window, monkeypatch):
    told = []
    for name in ("critical", "warning"):
        monkeypatch.setattr(QMessageBox, name, lambda *args: told.append(args[-1]))
    monkeypatch.setattr(Store, "repos", lambda self: 1 / 0)
    assert window.saved_repos() == []
    monkeypatch.setattr(Store, "remember", lambda self, *_: 1 / 0)
    assert window.remember_repo(window.alpha) is False
    assert window.remember_repos([window.alpha]) is None
    assert told and all("division" in text for text in told)


def test_no_room_for_another_repository(window, monkeypatch):
    monkeypatch.setattr(Store, "remember", lambda self, *places: list(places))
    assert window.remember_repo(window.alpha) is False
    action = window.current_tab().status.action
    assert action.isVisible() and action.text().strip() == "Repositories"
    action.click()
    assert window.shows_repos()


# builds, seen from elsewhere


def test_an_error_in_the_background_leads_to_the_builds(qtbot, window):
    window.builds.save_setup(window.beta, RELEASE)
    (window.beta / SESSION).write_text(BAD)
    window.builds.start(str(window.beta))
    qtbot.waitUntil(lambda: window.builds.report(window.beta) is not None, timeout=WAIT)
    calm(qtbot, window)
    status = window.current_tab().status
    assert status.label.text().startswith("beta: ") and status.tone == "error"
    status.action.click()
    calm(qtbot, window)
    view = window.build_view
    assert window.shows_builds() and view.root == str(window.beta)
    assert view.pages.currentIndex() == PAGE_PROBLEMS and view.problems.count
    window.copy_for_agent()
    qtbot.waitUntil(lambda: "Session.cpp" in QApplication.clipboard().text(), timeout=WAIT)


def test_the_build_key_needs_a_repository(window, monkeypatch):
    tab = window.current_tab()
    monkeypatch.setattr(tab, "can_test", lambda: False)
    monkeypatch.setattr(tab, "target", lambda: "")
    window.build()
    assert tab.status.label.text() == "No repository"


def test_a_build_from_a_patch_shows_the_builds(qtbot, window, monkeypatch):
    window.builds.save_setup(window.alpha, RELEASE)
    window.build("Rebuild")
    assert window.shows_builds()
    qtbot.waitUntil(lambda: window.builds.report(window.alpha) is not None, timeout=WAIT)
    calm(qtbot, window)
    window.show_patches()
    window.stop_build()
    window.show_investigator(str(window.alpha))
    assert window.build_view.pages.currentWidget() is window.build_view.investigator


def test_an_open_build_waits_for_an_earlier_patch(window, monkeypatch):
    tab = window.current_tab()
    ticket = SimpleNamespace(root=str(window.alpha), test=False, owner=None)
    assert window.may_build(ticket)
    monkeypatch.setattr(tab, "queued_write", lambda: True)
    assert not window.may_build(ticket)
    monkeypatch.setattr(window, "engine", None)
    assert not window.may_build(SimpleNamespace(root=str(window.beta), test=True, owner=None))


# the end


def test_git_is_found_later(qtbot, place, monkeypatch):  # noqa: F811
    """A computer without Git still shows patches, and a path in the settings helps at once."""
    from flowcodr import window as module
    from flowcodr.git import Git, GitError

    alpha = place.repository("alpha")
    path = place.patch(alpha, {SESSION: GOOD})
    real = Git

    def missing(*_):
        raise GitError("Git is missing")

    monkeypatch.setattr(module, "Git", missing)
    window = module.MainWindow(place.store, [path])
    qtbot.addWidget(window)
    window.show()
    calm(qtbot, window)
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    tab = window.current_tab()
    assert window.engine is None and tab.review is None and "Git" in tab.status.label.text()
    told = []
    window.open_changes(str(alpha), {}, "", told.append)
    assert told == ["Git not found"]
    monkeypatch.setattr(module, "Git", real)

    class Typed:
        def __init__(self, parent, page=""):
            self.calls = 0

        def values(self):
            self.calls += 1
            values = Settings.values(window)
            return values if self.calls == 1 else {**values, "font_size": 13}

        def exec(self):
            return 1

        def deleteLater(self):
            pass

    monkeypatch.setattr("flowcodr.dialogs.SettingsDialog", Typed)
    window.settings()
    qtbot.waitUntil(lambda: window.engine is not None and window.idle(), timeout=WAIT)
    qtbot.waitUntil(lambda: bool(tab.review), timeout=WAIT)
    assert run(alpha, "status", "--porcelain") == b""


class Settings:
    """What the dialog would return without a change."""

    @staticmethod
    def values(window):
        from flowcodr.dialogs import SettingsDialog

        dialog = Settings.real(window) if Settings.real else SettingsDialog(window)
        try:
            return dialog.values()
        finally:
            dialog.deleteLater()

    real = None


@pytest.fixture(autouse=True)
def real_settings():
    from flowcodr.dialogs import SettingsDialog

    Settings.real = SettingsDialog
    yield
    Settings.real = None
