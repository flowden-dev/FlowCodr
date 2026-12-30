"""The Settings window explains itself without descriptions."""

import sys
import threading

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QLabel, QPushButton
from test_flow_after_push import bundle  # noqa: F401
from test_tabs import new_repo, open_window
from test_ui import make_window, ready

from flowcodr import dialogs
from flowcodr.desktop import Editor
from flowcodr.dialogs import SettingsDialog
from flowcodr.integration import KINDS
from flowcodr.theme import code_family


@pytest.fixture
def window(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    return window


def settings(qtbot, window, page="General") -> SettingsDialog:
    dialog = SettingsDialog(window, page)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def test_no_descriptions(qtbot, window):
    dialog = settings(qtbot, window)
    labels = [label.text() for label in dialog.findChildren(QLabel) if label.text()]
    assert not any("git version" in text for text in labels)
    # headings and field names only
    assert all(len(text) < 50 for text in labels)
    assert [box.text() for box in dialog.options.values()] == [
        "Auto-confirm review",
        "Secret check",
        "Commit",
        "Push",
        "Close the tab",
        "Close after Patch all",
        "Copy the commit message to clipboard",
    ]
    assert {
        "Code review",
        "Font",
        "Default editor",
        "Path",
        "Context menu installation",
        "App data",
    } <= set(labels)
    assert dialog.repo_list.headerItem().text(0) == "Path"
    buttons = [button.text().strip() for button in dialog.findChildren(QPushButton)]
    assert not any("Forget" in text for text in buttons)
    assert {"Add", "Remove", "Remove missing"} <= set(buttons)
    # the changes count when the window closes
    assert not {"Save", "Cancel", "OK"} & set(buttons)


def test_saved_repositories(qtbot, tmp_path, window, repo):
    gone = tmp_path / "gone"
    gone.mkdir()
    window.store.remember(gone)
    gone.rmdir()
    dialog = settings(qtbot, window, "Repositories")
    heading = dialog.repo_heading
    assert heading.text() == "Repositories: 2"
    assert not dialog.remove_repo.isEnabled()
    dialog.remove_missing.click()
    assert heading.text() == "Repositories: 1"
    assert not dialog.remove_missing.isEnabled()
    dialog.repo_list.topLevelItem(0).setSelected(True)
    dialog.remove_repo.click()
    assert heading.text() == "Repositories: 0"
    assert repo.is_dir()


@pytest.fixture
def choose(monkeypatch):
    """The folder that the next folder dialog returns."""
    chosen = [""]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(chosen[0]))
    return lambda folder: chosen.__setitem__(0, folder)


def add(qtbot, dialog):
    qtbot.mouseClick(dialog.add_repo, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._add_job is None, timeout=10000)


def listed(dialog):
    items = [dialog.repo_list.topLevelItem(i) for i in range(dialog.repo_list.topLevelItemCount())]
    return [item.text(0) for item in items]


@pytest.fixture
def other(tmp_path):
    (tmp_path / "no-hooks").mkdir(exist_ok=True)
    return new_repo(tmp_path, "other app", "int main() {}\n")


def test_the_order_of_the_repository_buttons(qtbot, window):
    dialog = settings(qtbot, window, "Repositories")
    buttons = (dialog.add_repo, dialog.remove_repo, dialog.remove_missing)
    assert [button.text().strip() for button in buttons] == ["Add", "Remove", "Remove missing"]
    assert dialog.add_repo.x() < dialog.remove_repo.x() < dialog.remove_missing.x()
    assert all(not button.icon().isNull() and button.toolTip() for button in buttons)


def test_add_a_repository(qtbot, window, choose, other):
    dialog = settings(qtbot, window, "Repositories")
    heading = dialog.repo_heading
    inside = other / "src"
    inside.mkdir()
    choose(inside)
    add(qtbot, dialog)
    assert heading.text() == "Repositories: 2"
    assert str(other) in listed(dialog)
    assert str(other) in window.saved_repos()
    assert dialog.repo_list.currentItem().text(0) == str(other)
    assert dialog.repo_list.currentItem().checkState(1) == Qt.CheckState.Checked
    assert dialog.remove_repo.isEnabled()
    assert not dialog.repo_note.isVisible()
    choose(other)
    add(qtbot, dialog)
    assert heading.text() == "Repositories: 2"
    dialog.remove_repo.click()
    assert heading.text() == "Repositories: 1"


def test_adding_keeps_boxes_that_are_not_saved_yet(qtbot, window, repo, choose, other):
    dialog = settings(qtbot, window, "Repositories")
    dialog.repo_list.topLevelItem(0).setCheckState(2, Qt.CheckState.Checked)
    choose(other)
    add(qtbot, dialog)
    assert dialog.values()["commit_elsewhere"] == [str(repo)]
    row = next(
        dialog.repo_list.topLevelItem(i)
        for i, path in enumerate(listed(dialog))
        if path == str(repo)
    )
    assert row.checkState(2) == Qt.CheckState.Checked


def test_a_folder_without_git_is_not_added(qtbot, tmp_path, window, choose):
    dialog = settings(qtbot, window, "Repositories")
    plain = tmp_path / "plain"
    plain.mkdir()
    choose(plain)
    add(qtbot, dialog)
    assert dialog.repo_note.text() == "Not a Git repository: plain"
    assert dialog.repo_note.isVisible()
    assert len(listed(dialog)) == 1
    assert dialog.add_repo.isEnabled()
    choose("")
    dialog.add_repo.click()
    assert not dialog.repo_note.isVisible()


def test_no_repository_is_pushed_off_a_full_list(qtbot, tmp_path, window, choose, other):
    window.store.set("repository_limit", 50)
    for i in range(49):
        window.store.remember(tmp_path / f"r{i}")
    before = window.saved_repos()
    assert len(before) == 50
    dialog = settings(qtbot, window, "Repositories")
    choose(other)
    add(qtbot, dialog)
    assert dialog.repo_note.text() == "Limit of 50 repositories reached"
    assert window.saved_repos() == before


def test_the_window_closes_while_a_folder_is_checked(qtbot, window, choose, other, monkeypatch):
    dialog = settings(qtbot, window, "Repositories")
    go, real = threading.Event(), window.engine.repo_state

    def slow(folder):
        go.wait(10)
        return real(folder)

    monkeypatch.setattr(window.engine, "repo_state", slow)
    choose(other)
    dialog.add_repo.click()
    assert dialog.repo_note.text() == "Checking other app…"
    assert not dialog.add_repo.isEnabled()
    dialog.reject()
    assert not dialog.isVisible()
    go.set()
    qtbot.waitUntil(lambda: not window._retired, timeout=10000)
    assert str(other) not in window.saved_repos()


@pytest.mark.parametrize("save", [True, False])
def test_open_patches_are_checked_against_a_new_repository(
    qtbot,
    bundle,  # noqa: F811
    choose,
    monkeypatch,
    save,
):
    window = open_window(qtbot, bundle.store, bundle.archive)
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 3, timeout=20000)
    maps = next(tab for tab in window.tabs() if tab.title() == "maps.patch")
    assert maps.review is None
    choose(bundle.maps)

    def use(dialog):
        add(qtbot, dialog)
        code = QDialog.DialogCode.Accepted if save else QDialog.DialogCode.Rejected
        dialog.done(code)
        return code

    monkeypatch.setattr(SettingsDialog, "exec", use)
    window.settings("Repositories")
    qtbot.waitUntil(lambda: maps.review is not None and window.idle(), timeout=20000)
    assert maps.target() == str(bundle.maps)
    assert run(bundle.maps, "status", "--porcelain") == b""


def test_the_program_of_the_editor_is_in_its_field(qtbot, tmp_path, window, monkeypatch):
    found = str(tmp_path / "notepad++.exe")
    chosen = tmp_path / "mine.exe"
    chosen.write_text("")
    real = dialogs.resolve_editor

    def resolve(preset, custom="", paths=None):
        if preset == "custom":
            return real(preset, custom, paths)
        return Editor("notepadpp", "Notepad++", found, ("{file}",))

    monkeypatch.setattr(dialogs, "resolve_editor", resolve)
    dialog = settings(qtbot, window)
    assert dialog.editor.currentData() == "auto"
    assert dialog.editor_path.text() == found
    assert dialog.editor_path.isReadOnly()
    assert not dialog.editor_browse.isVisible()
    dialog.editor.setCurrentIndex(dialog.editor.findData("notepadpp"))
    assert dialog.editor_path.text() == found
    assert not dialog.editor_path.isReadOnly()
    # a program that was found is not a choice, so it is looked up again next time
    assert dialog.values()["editor_paths"] == {}
    dialog.editor_path.setText(str(chosen))
    assert dialog.values()["editor_paths"] == {"notepadpp": str(chosen)}
    assert not dialog.editor_problem.isVisible()
    dialog.editor_path.setText(str(tmp_path / "missing.exe"))
    assert dialog.editor_problem.text() == "This file does not exist."
    assert dialog.editor_problem.isVisible()
    dialog.editor_path.clear()
    dialog.editor_path.editingFinished.emit()
    assert dialog.editor_path.text() == found
    assert dialog.values()["editor_paths"] == {}
    dialog.editor.setCurrentIndex(dialog.editor.findData("custom"))
    assert dialog.editor_command.isVisible()
    assert not dialog.editor_path.isVisible()
    dialog.editor_command.setText("run.bat {file}")
    assert "batch file" in dialog.editor_problem.text()


@pytest.mark.parametrize("state", ["installed", "broken", "absent"])
def test_the_context_menu(qtbot, window, monkeypatch, state):
    monkeypatch.setattr(window, "integration_state", lambda: (state, "The program is missing."))
    dialog = settings(qtbot, window, "System")
    for box in dialog.menu_kinds.values():
        box.setEnabled(True)
        box.click()
    assert set(dialog.values()["menu_kinds"]) == set(KINDS) - set(window.menu_kinds())
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert ("The program is missing." in texts) is (state == "broken")
    assert dialog.install.text().strip() == ("Install" if state == "absent" else "Repair")


def save_settings(monkeypatch, window, change=lambda dialog: None, page="General"):
    def use(dialog):
        change(dialog)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(SettingsDialog, "exec", use)
    window.settings(page)


@pytest.fixture
def opened(qtbot, bundle):  # noqa: F811
    window = open_window(qtbot, bundle.store, bundle.archive)
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 3, timeout=20000)
    return window


def named(window, name):
    return next(tab for tab in window.tabs() if tab.title() == f"{name}.patch")


def test_closing_the_window_keeps_the_changes(qtbot, window, monkeypatch):
    saved = []
    monkeypatch.setattr(window, "_run", lambda *args, **kwargs: saved.append(args[0]))
    save_settings(monkeypatch, window)
    assert saved == []

    def leave(dialog):
        dialog.options["close_after_apply"].click()
        dialog.reject()

    save_settings(monkeypatch, window, leave)
    assert saved == ["Saving settings…"]


def test_a_wrong_field_does_not_cost_the_other_changes(qtbot, window, monkeypatch):
    git = window.engine.git.executable

    def change(dialog):
        dialog.git_path.setText(sys.executable)
        dialog.editor.setCurrentIndex(dialog.editor.findData("custom"))
        dialog.editor_command.setText("C:/tools/editor.bat")
        dialog.font_size.box.setValue(15)

    save_settings(monkeypatch, window, change)
    qtbot.waitUntil(window.idle, timeout=10000)
    assert window.engine.git.executable == git
    assert window.store.get("git") == git
    assert window.store.get("font_size") == 15
    assert window.store.get("editor", "auto") != "custom"
    said = window.current_tab().status_label
    assert "Git not changed" in said.toolTip() and "Editor not changed" in said.toolTip()


def test_a_saved_font_that_is_gone_shows_the_one_in_use(qtbot, window):
    window.store.set("code_font", "A Font Nobody Has")
    dialog = settings(qtbot, window)
    assert dialog.code_font.currentFont().family() == code_family("A Font Nobody Has")


def test_a_switch_is_one_line_to_click(qtbot, window):
    dialog = settings(qtbot, window, "Commit")
    box = dialog.options["close_after_apply"]
    before = box.isChecked()
    for x in (6, box.width() // 2, box.width() - 10):
        qtbot.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(x, box.height() // 2))
        before = not before
        assert box.isChecked() is before
    assert len({option.width() for option in dialog.options.values()}) == 1
    assert not box.grab().isNull()


def test_saving_keeps_every_open_review(qtbot, opened, monkeypatch):
    tab = named(opened, "editor")
    opened.select_tab(tab)
    tab.ack.setChecked(True)
    reviews = [t.review for t in opened.tabs()]
    texts = [t.status_label.text() for t in opened.tabs()]
    save_settings(monkeypatch, opened, lambda dialog: dialog.font_size.box.setValue(14))
    qtbot.waitUntil(opened.idle, timeout=10000)
    assert [t.review for t in opened.tabs()] == reviews
    assert tab.ack.isChecked()
    assert tab.apply_button.isEnabled()
    assert tab.diff.rendered.left
    assert tab.status_label.text() == "Settings saved"
    qtbot.waitUntil(lambda: tab.status_label.text() != "Settings saved", timeout=8000)
    assert [t.status_label.text() for t in opened.tabs()] == texts


def test_the_next_patch_works_after_a_push_and_saved_settings(
    qtbot,
    bundle,  # noqa: F811
    opened,
    choose,
    monkeypatch,
):
    maps, editor = named(opened, "maps"), named(opened, "editor")
    opened.select_tab(maps)
    choose(bundle.maps)
    qtbot.mouseClick(maps.add_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: opened.idle() and maps.review is not None, timeout=20000)

    def switch_on(dialog):
        for key in ("commit_after_apply", "push_after_commit", "close_after_apply"):
            dialog.options[key].setChecked(True)

    save_settings(monkeypatch, opened, switch_on, "Commit")
    qtbot.waitUntil(opened.idle, timeout=10000)
    for tab in (maps, editor):
        assert opened.current_tab() is tab
        tab.commit_panel.editor.setPlainText("Return two")
        qtbot.mouseClick(tab.ack, Qt.MouseButton.LeftButton)
        assert tab.apply_button.isEnabled()
        qtbot.mouseClick(tab.apply_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda tab=tab: tab not in opened.tabs() and opened.idle(), timeout=20000)
        save_settings(monkeypatch, opened, page="Commit")
        qtbot.waitUntil(opened.idle, timeout=10000)
    for repo in (bundle.maps, bundle.editor):
        assert run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "@{u}")


def test_another_git_checks_again_and_keeps_the_marks(qtbot, tmp_path, opened, monkeypatch):
    tab = named(opened, "editor")
    opened.select_tab(tab)
    tab.ack.setChecked(True)
    old = tab.review
    link = tmp_path / "git"
    link.write_text(f'#!/bin/sh\nexec "{opened.engine.git.executable}" "$@"\n')
    link.chmod(0o755)
    save_settings(monkeypatch, opened, lambda dialog: dialog.git_path.setText(str(link)))
    qtbot.waitUntil(lambda: tab.review is not old and opened.idle(), timeout=20000)
    assert tab.review is not None
    assert tab.ack.isChecked()
    assert opened.engine.git.executable == str(link)


def test_a_new_git_checks_patches_without_a_preview(qtbot, opened, monkeypatch):
    engine, opened.engine = opened.engine, None
    tab = named(opened, "editor")
    tab.review = None
    tab._needs_target = True
    path = engine.git.executable
    save_settings(monkeypatch, opened, lambda dialog: dialog.git_path.setText(path))
    qtbot.waitUntil(lambda: tab.review is not None and opened.idle(), timeout=20000)


def test_updates_are_looked_up_once_the_box_is_ticked(
    qtbot,
    bundle,  # noqa: F811
    opened,
    monkeypatch,
):
    opened.set_checks_updates(str(bundle.editor), False)
    asked = []
    monkeypatch.setattr(opened, "look_for_updates", lambda root, **kwargs: asked.append(root))

    def tick(dialog):
        rows = [dialog.repo_list.topLevelItem(i) for i in range(2)]
        row = next(row for row in rows if row.text(0) == str(bundle.editor))
        row.setCheckState(1, Qt.CheckState.Checked)

    save_settings(monkeypatch, opened, tick, "Repositories")
    qtbot.waitUntil(opened.idle, timeout=10000)
    assert asked == [str(bundle.editor)]


def test_removed_and_added_again(qtbot, bundle, opened, choose, monkeypatch):  # noqa: F811
    tab = named(opened, "editor")
    choose(bundle.editor)

    def swap(dialog):
        rows = [dialog.repo_list.topLevelItem(i) for i in range(2)]
        next(row for row in rows if row.text(0) == str(bundle.editor)).setSelected(True)
        dialog.remove_repo.click()
        assert tab.review is None
        add(qtbot, dialog)

    save_settings(monkeypatch, opened, swap, "Repositories")
    qtbot.waitUntil(lambda: tab.review is not None and opened.idle(), timeout=20000)
