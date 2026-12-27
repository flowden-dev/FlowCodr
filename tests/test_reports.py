"""The Code-Patcher page of the settings: reports can be ignored, and notes need not hold the tool."""

import json
import zipfile

import pytest
from conftest import run
from test_flow_after_push import with_server
from test_settings import save_settings
from test_tabs import diff, new_repo, open_window, report_html

from patch2repo.dialogs import SettingsDialog
from patch2repo.notes import REPORT_NAME
from patch2repo.review import TAB_COMPARE, TAB_NOTES
from patch2repo.storage import Store

TODO = [{"level": "required", "text": "Run the database script."}]


@pytest.fixture
def parts(tmp_path):
    """Two patches. The report puts the second one first."""
    (tmp_path / "no-hooks").mkdir()
    body = "// {}\nint main() {{\n    return {};\n}}\n"
    archive, store = tmp_path / "parts.zip", Store(tmp_path / "prefs")
    with zipfile.ZipFile(archive, "w") as bundle:
        for name in ("alpha", "beta"):
            repo = new_repo(tmp_path, name, body.format(name, 1))
            with_server(tmp_path, repo)
            store.remember(repo)
            bundle.writestr(f"{name}.patch", diff(repo, {"main.cpp": body.format(name, 2)}))
        messages = [("beta.patch", "Beta returns two"), ("alpha.patch", "Alpha returns two")]
        bundle.writestr(REPORT_NAME, report_html(messages, attention=TODO))
    return archive, store


def opened(qtbot, parts):
    archive, store = parts
    window = open_window(qtbot, store, archive)
    qtbot.waitUntil(
        lambda: window.idle() and window.tab_count() == 2 and all(t.review for t in window.tabs()),
        timeout=20000,
    )
    return window


def switch(qtbot, window, monkeypatch, key, on):
    def change(dialog):
        dialog.report_options[key].setChecked(on)

    save_settings(monkeypatch, window, change, "Code-Patcher")
    qtbot.waitUntil(window.idle, timeout=10000)


def go(qtbot, window):
    for key in ("commit_after_apply", "push_after_commit", "close_after_apply"):
        window.set_option(key, True)
    for tab in window.tabs():
        tab.commit_panel.editor.setPlainText("Return two")
        tab.ack.setChecked(True)
    window.apply_all()


def test_the_page(qtbot, parts):
    window = opened(qtbot, parts)
    dialog = SettingsDialog(window, "Code-Patcher")
    qtbot.addWidget(dialog)
    dialog.show()
    names = [dialog.pages.tabText(i) for i in range(dialog.pages.count())]
    assert names == ["General", "Commit", "Code-Patcher", "Repositories", "System"]
    assert dialog.pages.tabText(dialog.pages.currentIndex()) == "Code-Patcher"
    use, stay = dialog.report_options["use_reports"], dialog.report_options["stay_for_notes"]
    assert use.isChecked() and stay.isChecked()
    assert stay.text() == "Keep the program open for notes"
    use.setChecked(False)
    assert not stay.isEnabled()
    use.setChecked(True)
    assert stay.isEnabled()


def test_the_notes_keep_the_program_open(qtbot, parts):
    window = opened(qtbot, parts)
    go(qtbot, window)
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=30000)
    tab = window.current_tab()
    qtbot.waitUntil(lambda: tab.tabs.currentIndex() == TAB_NOTES, timeout=5000)
    assert window.isVisible()


def test_the_program_closes_in_spite_of_notes(qtbot, parts, tmp_path, monkeypatch):
    window = opened(qtbot, parts)
    switch(qtbot, window, monkeypatch, "stay_for_notes", False)
    go(qtbot, window)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    for name in ("alpha", "beta"):
        repo = tmp_path / name
        assert run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "@{u}")


def test_reports_can_be_switched_off_and_on(qtbot, parts, monkeypatch):
    window = opened(qtbot, parts)
    beta, alpha = window.tabs()
    assert beta.title() == "beta.patch"
    assert beta.tabs.isTabVisible(TAB_NOTES)
    alpha.commit_panel.editor.setPlainText("My own words")
    reviews = beta.review, alpha.review
    window.select_tab(beta)
    beta.tabs.setCurrentIndex(TAB_NOTES)

    switch(qtbot, window, monkeypatch, "use_reports", False)
    for tab in (beta, alpha):
        assert not tab.tabs.isTabVisible(TAB_NOTES)
        assert tab.notes is None
        assert not tab.note_title.isVisible()
    assert beta.tabs.currentIndex() != TAB_NOTES
    assert beta.commit_panel.message() == ""
    assert alpha.commit_panel.message() == "My own words"

    switch(qtbot, window, monkeypatch, "use_reports", True)
    assert beta.tabs.isTabVisible(TAB_NOTES)
    assert beta.tabs.tabText(TAB_NOTES) == "Notes  1"
    assert beta.commit_panel.message() == "Beta returns two"
    assert alpha.commit_panel.message() == "My own words"
    assert (beta.review, alpha.review) == reviews


def test_without_reports_a_bundle_is_just_its_patches(qtbot, parts):
    parts[1].set("use_reports", False)
    window = opened(qtbot, parts)
    assert [tab.title() for tab in window.tabs()] == ["alpha.patch", "beta.patch"]
    for tab in window.tabs():
        assert not tab.tabs.isTabVisible(TAB_NOTES)
        assert tab.commit_panel.message() == ""
    go(qtbot, window)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)


def test_the_message_of_a_mail_patch_needs_no_report(qtbot, tmp_path, monkeypatch):
    (tmp_path / "no-hooks").mkdir()
    repo = new_repo(tmp_path, "mail", "int main() {}\n")
    (repo / "main.cpp").write_text("int main() { return 0; }\n")
    run(repo, "commit", "-qam", "Return zero")
    data = run(repo, "format-patch", "-1", "--stdout")
    run(repo, "reset", "-q", "--hard", "HEAD~1")
    folder = tmp_path / "box"
    folder.mkdir()
    (folder / "mail.patch").write_bytes(data)
    (folder / REPORT_NAME).write_text(report_html([("mail.patch", "From the report")]))
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = open_window(qtbot, store, folder / "mail.patch")
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 1, timeout=20000)
    tab = window.current_tab()
    assert tab.commit_panel.message() == "From the report"
    switch(qtbot, window, monkeypatch, "use_reports", False)
    assert tab.commit_panel.message() == "Return zero"
    assert not tab.tabs.isTabVisible(TAB_NOTES)
    assert tab.tabs.currentIndex() == TAB_COMPARE


def test_a_broken_report_is_no_topic_without_reports(tmp_path):
    from patch2repo.sources import expand

    archive = tmp_path / "broken.zip"
    patch = b"diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1 @@\n-1\n+2\n"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("a.patch", patch)
        bundle.writestr(REPORT_NAME, json.dumps("x" * (5 * 1024 * 1024)))
    assert expand(archive).warnings
    found = expand(archive, reports=False)
    assert found.warnings == ()
    assert found.sources[0].plain is None


def test_the_menu_beside_the_main_button(qtbot, parts):
    window = opened(qtbot, parts)
    window._update_repo_actions()
    names = [a.text() for a in window.options_menu.actions() if not a.isSeparator()]
    assert names == [
        "Apply, commit and push\tAlt+Enter",
        "Confirm review after viewing all changes",
        "Commit after apply",
        "Push after commit",
        "Close the tab when done",
        "Check beta for updates before applying",
        "Only apply, no commit and push",
        "Settings",
    ]
