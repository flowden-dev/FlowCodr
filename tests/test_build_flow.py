"""Builds in the window: a test before a patch is applied, builds after it, and the build view."""

import threading
from pathlib import Path

import pytest
from conftest import run
from cpp_project import fill, install_studio, project_text
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from test_patch_all import answer  # noqa: F401

from flowcodr import testcopy
from flowcodr.buildmodel import TEST, Setup
from flowcodr.buildpage import PAGE_OUTPUT, PAGE_PROBLEMS, PAGE_PROJECT, PAGE_SETUP
from flowcodr.components import ROLE_INFO
from flowcodr.review import TAB_BUILD
from flowcodr.solution import Mode
from flowcodr.storage import Store
from flowcodr.vcxproj import SETTINGS
from flowcodr.window import MainWindow

GOOD = "int Run() { return 0; }\nint Count() { return 5; }\n"
BAD = "int Run() { return 0; }\nint Count()\n{\n#error Clients is not declared\n\treturn 5;\n}\n"
SESSION = "app/server/Session.cpp"
RELEASE = Setup("app.sln", ("Release|x64",))
WAIT = 30000
CONTROL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


class Place:
    def __init__(self, folder: Path):
        self.folder = folder
        self.store = Store(folder / "data")

    def repository(self, name: str, server: bool = False) -> Path:
        path = self.folder / name
        path.mkdir()
        run(path, "init", "-q", "-b", "main")
        for key, value in (
            ("user.name", "Test"),
            ("user.email", "test@example.invalid"),
            ("core.autocrlf", "false"),
            ("commit.gpgSign", "false"),
        ):
            run(path, "config", key, value)
        fill(path)
        text = (path / SESSION).read_bytes()
        # patches have to tell the repositories apart
        (path / SESSION).write_bytes(f"// {name}\n".encode() + text)
        (path / "about.md").write_bytes(f"# {name}\n".encode())
        run(path, "add", ".")
        run(path, "commit", "-qm", "base")
        if server:
            origin = self.folder / f"{name}.git"
            run(path, "clone", "-q", "--bare", str(path), str(origin))
            run(path, "remote", "add", "origin", str(origin))
            run(path, "fetch", "-q")
            run(path, "branch", "-q", "--set-upstream-to=origin/main")
        self.store.remember(path)
        return path

    def patch(self, repo: Path, files: dict[str, str], name: str = "") -> str:
        for path, text in files.items():
            text = f"// {repo.name}\n{text}" if path == SESSION else text
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_bytes(text.encode())
        run(repo, "add", "-N", ".")
        raw = run(repo, "diff", "--binary")
        run(repo, "reset", "-q", "--hard")
        run(repo, "clean", "-qfd")
        file = self.folder / (name or f"{repo.name}.patch")
        file.write_bytes(raw)
        return str(file)


@pytest.fixture
def place(tmp_path, monkeypatch):
    install_studio(monkeypatch, tmp_path / "studio")
    return Place(tmp_path)


def opened(qtbot, place, *paths) -> MainWindow:
    window = MainWindow(place.store, list(paths))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(
        lambda: (
            window.idle()
            and window.engine is not None
            and window.tab_count() == len(paths)
            and all(tab.review for tab in window.tabs())
        ),
        timeout=WAIT,
    )
    return window


def content(repo: Path) -> str:
    return (repo / SESSION).read_text()


def built(repo: Path) -> bool:
    return (repo / "build/Release/app.exe").is_file()


def test_a_patch_is_tested_applied_and_then_built(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    seen = []
    window.builds.finished.connect(lambda ticket, report: seen.append((ticket.test, report.ok)))
    tab.ack.setChecked(True)
    assert "Test, then apply" in tab.apply_button.toolTip()
    assert tab.apply()
    qtbot.waitUntil(lambda: tab.apply_button.text() == " Stop", timeout=WAIT)
    assert tab.busy() and not tab.test_button.isVisible()
    # nothing is written before the test is through
    assert "return 4" in content(repo) and not built(repo)
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert "return 5" in content(repo) and built(repo)
    assert seen == [(True, True), (False, True)]
    assert [step for step, _ in tab.steps()][:2] == ["Test", "Apply"]
    assert "Build succeeded" in window._result[0]


def test_a_patch_that_does_not_compile_is_not_applied(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: BAD}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=WAIT)
    assert not tab._applied and "return 4" in content(repo) and not built(repo)
    assert run(repo, "status", "--porcelain") == b""
    assert tab.status_label.text() == "Test build failed: 1 error"
    assert tab.tabs.currentIndex() == TAB_BUILD
    problem = tab.problems.current()
    assert (problem.name, problem.line) == ("Session.cpp", 5)
    # the code comes from the patch, because the file on the disk is still the old one
    qtbot.waitUntil(lambda: "Clients" in tab.problems.code.toPlainText(), timeout=WAIT)
    assert tab.state()[0] == "x-circle"
    assert tab.ack.isChecked() and tab.apply_button.text().strip() == "Test again"
    assert tab.anyway_button.isVisible() and tab.anyway_button.isEnabled()
    assert ("Test", "failed") in tab.steps()

    qtbot.mouseClick(tab.status.action, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not tab.busy(), timeout=WAIT)
    message = QApplication.clipboard().text().replace("\\", "/")
    assert "I tested your patch `alpha.patch` and the result does not compile" in message
    assert "app/server/Session.cpp(5,1): error C1189" in message
    assert "> 5  #error Clients is not declared" in message
    assert "Release x64" in message and "Visual Studio Community 2022" in message
    assert str(place.folder) not in message

    tab.apply_untested()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert "Clients" in content(repo)
    # the build after it fails as well, and is shown where the user is
    assert not window.builds.report(repo).ok
    assert "alpha: Build failed: 1 error" in tab.status_label.text()
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=WAIT)
    assert "I applied your patch `alpha.patch` and now the build fails" in (
        QApplication.clipboard().text()
    )


def test_a_test_is_not_repeated_for_the_same_files(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    seen = []
    window.builds.finished.connect(lambda ticket, report: seen.append(ticket.test))
    qtbot.keyClick(window, Qt.Key.Key_B, CONTROL_SHIFT)
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=WAIT)
    assert seen == [True] and not tab._applied
    assert "Test build succeeded" in tab.status_label.text()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert seen == [True, False]


def test_the_first_test_keeps_the_proposed_setup(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    tab = window.current_tab()
    assert not window.builds.is_ready(repo)
    qtbot.waitUntil(lambda: tab.test_button.isVisible(), timeout=WAIT)
    # also without a setup of its own a repository is tested
    assert tab.wants_test()
    qtbot.mouseClick(tab.test_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=WAIT)
    assert window.builds.is_ready(repo)
    again = Store(place.folder / "data").get("builds")
    assert again[0]["solution"] == "app.sln" and again[0]["modes"] == ["Release|x64"]


def test_a_text_file_needs_no_test(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {"docs/notes.md": "# Notes\n"}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    assert not tab.can_test()
    tab._controls()
    assert not tab.test_button.isVisible()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert window.builds.report(repo) is None


def test_a_test_can_be_stopped(qtbot, place):
    repo = place.repository("alpha")
    slow = GOOD + "TAKE_TIME(20)\n"
    window = opened(qtbot, place, place.patch(repo, {SESSION: slow}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: "Session.cpp" in tab.problems.empty_text.text(), timeout=WAIT)
    qtbot.keyClick(window, Qt.Key.Key_X, CONTROL_SHIFT)
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=8000)
    assert not tab._applied and tab.ack.isChecked()
    assert tab.status_label.text() == "Test build cancelled"
    assert tab.failed_test() is None


def test_closing_a_patch_ends_its_test(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD + "TAKE_TIME(20)\n"}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    tab.test_build()
    qtbot.waitUntil(lambda: window.builds.running is not None, timeout=WAIT)
    assert window.close_tab(tab)
    qtbot.waitUntil(window.idle, timeout=8000)
    assert window.tab_count() == 0 and window.isVisible()


def test_a_chain_only_commits_what_compiles(qtbot, place):
    good, bad = place.repository("alpha", True), place.repository("beta", True)
    place.store.set("commit_after_apply", True)
    place.store.set("push_after_commit", True)
    window = opened(
        qtbot, place, place.patch(good, {SESSION: GOOD}), place.patch(bad, {SESSION: BAD})
    )
    for repo in (good, bad):
        window.builds.save_setup(repo, RELEASE)
    for tab in window.tabs():
        tab.commit_panel.set_message("Count returns five")
        tab.ack.setChecked(True)
        window.select_tab(tab)
        window.primary()
    first, second = window.tabs()
    qtbot.waitUntil(lambda: first.stage == "pushed" and window.idle(), timeout=WAIT)
    assert run(good, "rev-parse", "HEAD") == run(good, "rev-parse", "@{u}")
    assert second.stage == "review" and not second._applied
    assert run(bad, "log", "--format=%s").decode().split() == ["base"]


def test_projects_outside_of_the_repository_are_built_in_place(qtbot, place):
    """A copy would miss the shared files, so the real folder is built before the commit."""
    shared = place.folder / "shared"
    shared.mkdir()
    (shared / "Common.cpp").write_text("int Common() { return 1; }\n")
    repos = {}
    for name, text in (("alpha", GOOD), ("beta", BAD)):
        repo = place.repository(name)
        project = project_text(
            "app", ["main.cpp", "server\\Session.cpp", "..\\..\\shared\\Common.cpp"]
        )
        (repo / "app/app.vcxproj").write_bytes(project.encode())
        run(repo, "commit", "-qam", "shared")
        repos[repo] = place.patch(repo, {SESSION: text})
    place.store.set("commit_after_apply", True)
    window = opened(qtbot, place, *repos.values())
    for repo in repos:
        window.builds.save_setup(repo, RELEASE)
        assert "Common.cpp" in window.builds.leads_outside(repo)
        assert not window.builds.tests(repo)
    good, bad = window.tabs()
    for tab in (good, bad):
        assert not tab.can_test()
        tab.commit_panel.set_message("Count returns five")
        tab.ack.setChecked(True)
        assert tab.apply()
    qtbot.waitUntil(lambda: good.stage == "committed" and window.idle(), timeout=WAIT)
    assert bad.stage == "applied"
    assert bad.status_label.text() == "Build failed: 1 error, applied but not committed"
    assert ("Build", "failed") in bad.steps()
    # each folder was built once, not again after the commit
    assert len(list(window.builds.logs.rglob("*.json"))) == 2
    # the user can still commit, or undo
    assert bad.can_undo() and bad.offers_commit()


def test_patch_all_tests_every_patch_and_builds_once(qtbot, place, answer):  # noqa: F811
    good, bad = place.repository("alpha", True), place.repository("beta", True)
    texts = [GOOD, GOOD.replace("5", "6")]
    patches = []
    for number, text in enumerate(texts, 1):
        patches.append(place.patch(good, {SESSION: text}, f"alpha-{number}.patch"))
        (good / SESSION).write_bytes(f"// alpha\n{text}".encode())
        run(good, "commit", "-qam", "step")
    run(good, "reset", "-q", "--hard", "@{u}")
    patches.append(place.patch(bad, {SESSION: BAD}))
    place.store.set("copy_commit_on_apply", False)
    window = MainWindow(place.store, patches)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 3, timeout=WAIT)
    for repo in (good, bad):
        window.builds.save_setup(repo, RELEASE)
    for tab in window.tabs():
        tab.commit_panel.set_message(f"Apply {tab.title()}")
    builds = []
    window.builds.finished.connect(
        lambda ticket, report: builds.append((Path(ticket.root).name, ticket.test, report.ok))
    )
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window._batch is None and window.idle(), timeout=2 * WAIT)
    assert run(good, "log", "--format=%s").decode().split("\n")[:2] == [
        "Apply alpha-2.patch",
        "Apply alpha-1.patch",
    ]
    assert run(good, "rev-parse", "HEAD") == run(good, "rev-parse", "@{u}")
    assert builds.count(("alpha", True, True)) == 2
    assert builds.count(("alpha", False, True)) == 1
    assert builds.count(("beta", True, False)) == 1 and len(builds) == 4
    assert [tab.title() for tab in window.tabs()] == ["beta.patch"]
    assert window.isVisible() and "return 4" in content(bad)
    view = window.overview
    assert view.names[0] == "Test"
    assert [e.state for e in view.entries] == ["done", "done", "failed"]
    assert [(e.title, e.state) for e in view.builds.values()] == [("alpha", "done")]
    view.entries[2].row.button.click()
    assert window.current_tab().tabs.currentIndex() == TAB_BUILD


@pytest.mark.parametrize("works", [True, False])
def test_the_window_stays_open_until_the_build_is_over(qtbot, place, answer, works):  # noqa: F811
    repo = place.repository("alpha", True)
    window = opened(
        qtbot, place, place.patch(repo, {SESSION: (GOOD if works else BAD) + "TAKE_TIME(1)\n"})
    )
    window.builds.save_setup(repo, Setup("app.sln", ("Release|x64",), test="off"))
    window.current_tab().commit_panel.set_message("Count returns five")
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window.tab_count() == 0, timeout=WAIT)
    view = window.overview
    assert window.isVisible() and window.overview_in_front() and not view.over
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    if works:
        qtbot.waitUntil(lambda: not window.isVisible(), timeout=WAIT)
        return
    qtbot.wait(200)
    assert window.isVisible() and view.over and not view.counting
    (entry,) = view.builds.values()
    assert not entry.row.visibleRegion().isEmpty()
    assert entry.state == "failed" and "1 error" in entry.row.line.text()
    entry.row.button.click()
    assert window.shows_builds()
    qtbot.wait(100)
    assert window.isVisible() and window.build_view.pages.currentIndex() == PAGE_PROBLEMS
    assert window.build_view.agent_button.isVisible()


def test_closing_during_a_build_asks_once(qtbot, place):
    repo = place.repository("alpha")
    (repo / SESSION).write_text(GOOD + "TAKE_TIME(20)\n")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    window.show_builds(str(repo))
    window.build_view.build()
    qtbot.waitUntil(lambda: window.builds.running is not None, timeout=WAIT)
    window.close()
    assert window.isVisible()
    assert "close again" in window.build_view.status.label.text()
    window.close()
    assert not window.isVisible() and window.builds.running is None


def test_a_file_is_not_written_while_it_is_compiled(qtbot, place):
    repo = place.repository("alpha")
    patch = place.patch(repo, {"app/main.cpp": "int main() { return 1; }\n"})
    (repo / SESSION).write_text(GOOD + "TAKE_TIME(1)\n")
    run(repo, "commit", "-qam", "slow")
    window = opened(qtbot, place, patch)
    window.builds.save_setup(repo, Setup("app.sln", ("Release|x64",), test="off"))
    tab = window.current_tab()
    window.show_builds(str(repo))
    window.build_view.build()
    qtbot.waitUntil(lambda: window.builds.holds(repo), timeout=WAIT)
    window.show_patches()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._pending is not None, timeout=WAIT)
    assert not tab._applied
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    # built again with the patch in it
    assert len(list(window.builds.logs.rglob("*.json"))) == 2


def test_patches_and_builds_never_wait_for_each_other(qtbot, place):
    """A later patch waits for the first one, whose test waits for another build."""
    repo, other = place.repository("alpha"), place.repository("beta")
    (other / SESSION).write_text(GOOD + "TAKE_TIME(1)\n")
    place.store.set("skip_update_check", [str(repo)])
    window = opened(
        qtbot,
        place,
        place.patch(repo, {SESSION: GOOD}, "code.patch"),
        place.patch(repo, {"about.md": "# alpha\n\nNotes\n"}, "notes.patch"),
    )
    for path in (repo, other):
        window.builds.save_setup(path, RELEASE)
    window.builds.start(other)
    code, notes = window.tabs()
    for tab in (code, notes):
        tab.ack.setChecked(True)
        assert tab.apply()
    assert not code._ticket_of_build.running and notes.queued_write()
    qtbot.waitUntil(lambda: code._applied and notes._applied and window.idle(), timeout=WAIT)


def test_a_stopped_build_is_not_started_again(qtbot, place):
    repo = place.repository("alpha")
    (place.folder / "shared.cpp").write_text("int a;\n")
    project = project_text("app", ["main.cpp", "server\\Session.cpp", "..\\..\\shared.cpp"])
    (repo / "app/app.vcxproj").write_bytes(project.encode())
    run(repo, "commit", "-qam", "shared")
    place.store.set("commit_after_apply", True)
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD + "TAKE_TIME(20)\n"}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    tab.commit_panel.set_message("Slow")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._doing == "build" and window.builds.holds(repo), timeout=WAIT)
    tab.stop_build()
    qtbot.waitUntil(window.idle, timeout=8000)
    assert tab.stage == "applied" and window.builds.running is None
    assert tab.status_label.text() == "Build cancelled, applied but not committed"


def test_the_build_view(qtbot, place):
    repo, other = place.repository("alpha"), place.repository("beta")
    (other / SESSION).write_text(BAD)
    plain = place.folder / "plain"
    plain.mkdir()
    run(plain, "init", "-q")
    place.store.remember(plain)
    window = opened(qtbot, place)
    qtbot.keyClick(window, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    assert window.shows_builds() and window.build_button.isChecked()
    # only what has a solution
    assert roots(view) == [str(repo), str(other)]
    assert view.main_button.toolTip() == "Build Release x64 (Ctrl+Shift+B)"
    # nothing was built, and the page says so
    assert view.pages.currentIndex() == PAGE_OUTPUT and view.quiet_text.isVisible()
    names = [view.pages.tabText(i) for i in range(view.pages.count())]
    assert names == ["Output", "Problems", "Project", "Setup", "Investigator"]
    assert view.builds.setup(repo).solution == ""
    qtbot.mouseClick(view.main_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert view.builds.is_ready(repo) and "Build succeeded" in view.status.label.text()
    assert built(repo) and "app.exe" in view.output.toPlainText()
    assert not view.agent_button.isVisible()

    view.list.setCurrentRow(1)
    window.build()
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    assert view.pages.tabText(PAGE_PROBLEMS) == "Problems  1"
    assert view.agent_button.isVisible()
    window.copy_for_agent()
    qtbot.waitUntil(
        lambda: "The build of my project fails" in QApplication.clipboard().text(), timeout=WAIT
    )
    # keys work on the problems, and the output can be searched
    window.step_change(1)
    assert view.problems.list.currentRow() == 0
    window.focus_find()
    assert view.pages.currentIndex() == PAGE_OUTPUT and view.find_text.isVisible()
    view.find_text.setText("session.cpp(")
    assert view.output.textCursor().selectedText().casefold() == "session.cpp("
    view.find_text.setText("nowhere")
    assert view.find_text.property("missing")
    # the first repository still has its own result
    view.list.setCurrentRow(0)
    assert "Build succeeded" in view.status.label.text() and not view.agent_button.isVisible()
    view._fill_menu()
    labels = [action.text() for action in view.menu.actions()]
    assert "Open the full log" in labels and any("Build succeeded" in text for text in labels)
    # once more changes nothing
    qtbot.keyClick(window, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    assert window.shows_builds()
    qtbot.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.AltModifier)
    assert not window.shows_builds() and window.stack.currentWidget() is window.empty


def test_the_build_key_never_builds_another_repository(qtbot, place):
    place.repository("alpha")
    plain = place.folder / "plain"
    plain.mkdir()
    run(plain, "init", "-q")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid")):
        run(plain, "config", key, value)
    (plain / "a.txt").write_bytes(b"one\n")
    run(plain, "add", ".")
    run(plain, "commit", "-qm", "base")
    place.store.remember(plain)
    window = opened(qtbot, place, place.patch(plain, {"a.txt": "two\n"}))
    window.build()
    assert not window.shows_builds()
    assert window.current_tab().status_label.text() == "Nothing to build"
    assert not list(window.builds.logs.rglob("*.json"))


def roots(view):
    """What is on the list, from the top."""
    rows = [view.list.item(i).data(ROLE_INFO) for i in range(view.list.count())]
    return [row.root for row in rows if hasattr(row, "root")]


def choose(box, value):
    box.setCurrentIndex(box.findData(value))
    box.activated.emit(box.currentIndex())


def pick(qtbot, box, name: str, add: bool = False):
    """Choose a configuration in an open dropdown, or add it with its box."""
    box.showPopup()
    rows = box.list
    item = next(rows.item(i) for i in range(rows.count()) if rows.item(i).text() == name)
    spot = rows.visualItemRect(item).center()
    if add:
        spot.setX(14)
    qtbot.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=spot)
    assert box.popup.isVisible() == add
    box.hidePopup()


def test_the_setup_is_saved_with_every_change(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view, page = window.build_view, window.build_view.setup_page
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    window.show_page(PAGE_SETUP)
    assert page.studio.currentText() == "Automatic (Visual Studio Community 2022)"
    assert page.toolset.currentText() == "As in the project (v143)"
    assert view.modes.chosen() == ("Release|x64",)
    pick(qtbot, view.modes, "Shipping x64", add=True)
    assert window.builds.setup(repo).modes == ("Release|x64", "Shipping|x64")
    assert view.modes.currentText() == "Release x64, Shipping x64"
    assert view.main_button.toolTip().startswith("Build Release x64 and Shipping x64")
    # the steps around a patch stay with the release build
    assert page.test.modes.currentText() == page.later.modes.currentText() == "Release x64"
    choose(page.test.when, "off")
    assert not page.test.modes.isEnabled() and not window.builds.tests(repo)
    assert page.quick_test.when.currentText() == "As above (off)"
    choose(page.quick_test.when, "on")
    pick(qtbot, page.quick_test.modes, "Debug x64")
    assert window.builds.tests(repo, quick=True) and not window.builds.tests(repo)
    page.arguments.setText("-p:Extra=1")
    page.arguments.editingFinished.emit()
    saved = window.builds.setup(repo)
    assert saved.test == "off" and saved.arguments == "-p:Extra=1"
    assert saved.wanted(TEST, quick=True) == ("Debug|x64",)
    assert not page.after_modes.isEnabled()
    page.after.setText('"C:\\\\Tools\\\\copy.exe"')
    page.after.editingFinished.emit()
    pick(qtbot, page.after_modes, "Shipping x64")
    assert window.builds.setup(repo).after_modes == ("Shipping|x64",)
    # the last configuration of the button cannot be taken away
    pick(qtbot, view.modes, "Shipping x64")
    pick(qtbot, view.modes, "Shipping x64", add=True)
    assert view.modes.chosen() == ("Shipping|x64",)
    assert window.builds.setup(repo).after == '"C:\\\\Tools\\\\copy.exe"'
    assert Setup.load(place.store.get("builds")[0]) == window.builds.setup(repo)
    page.studio.setCurrentIndex(1)
    page.studio.activated.emit(1)
    assert window.builds.setup(repo).studio == str(place.folder / "studio")


def test_project_settings_become_a_patch(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    window.show_builds(str(repo))
    view, page = window.build_view, window.build_view.project_page
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    window.show_page(PAGE_PROJECT)
    assert page.project.currentText() == "app" and page.mode.currentText() == "Release x64"
    page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level3")
    page.set_value(SETTINGS["ClCompile/LanguageStandard"], None)
    page.project.setCurrentIndex(1)
    page.mode.setCurrentIndex(0)
    page.set_value(SETTINGS["ClCompile/TreatWarningAsError"], "true")
    assert page.changes() == 3
    assert view.review_button.text().strip() == "Review 3 changes"
    before = (repo / "app/app.vcxproj").read_bytes()
    qtbot.waitUntil(lambda: view.review_button.width() > 60)
    qtbot.mouseClick(view.review_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    tab = window.current_tab()
    assert tab.back_button.isVisible() and "the builds" in tab.back_button.toolTip()
    assert not window.shows_builds() and tab.review.repo.root == repo
    assert [change.path for change in tab.patch.files] == ["app/app.vcxproj", "core/core.vcxproj"]
    message = tab.commit_panel.message()
    assert message.startswith("Change build settings of app and core\n")
    assert "- Warnings: Level 3 (Release x64)" in message
    assert "- C++ standard: Default (Release x64)" in message
    assert "- Warnings are errors: Yes (all configurations)" in message
    assert (repo / "app/app.vcxproj").read_bytes() == before
    assert page.changes() == 0
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    after = (repo / "app/app.vcxproj").read_bytes()
    assert after != before and after.count(b"\r\n") == before.count(b"\r\n") - 1
    window.show_builds()
    qtbot.waitUntil(lambda: not view._jobs, timeout=WAIT)
    window.show_page(PAGE_PROJECT)
    assert page.tree.isEnabled()
    shown = page._shown(SETTINGS["ClCompile/WarningLevel"])
    page.project.setCurrentIndex(0)
    page.mode.setCurrentIndex(page.mode.findText("Release x64"))
    shown = page._shown(SETTINGS["ClCompile/WarningLevel"])
    assert shown.text == "Level3" and not shown.changed


def test_changed_settings_wait_for_their_repository(qtbot, place, monkeypatch):
    repo = place.repository("alpha")
    place.repository("beta")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view, page = window.build_view, window.build_view.project_page
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    window.show_page(PAGE_PROJECT)
    page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level1")
    view.list.setCurrentRow(1)
    qtbot.waitUntil(lambda: not view._jobs and page.root.endswith("beta"), timeout=WAIT)
    assert page.changes() == 0 and page.pending() == [str(repo)]
    asked = []

    def ask(*texts):
        asked.append(texts[2])
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", ask)
    window.close()
    assert window.isVisible() and "alpha" in asked[0]
    view.list.setCurrentRow(0)
    qtbot.waitUntil(lambda: not view._jobs, timeout=WAIT)
    assert page.changes() == 1
    page.discard()
    window.close()
    assert not window.isVisible()


def test_changed_settings_follow_a_project_that_changes_on_the_disk(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view, page = window.build_view, window.build_view.project_page
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    window.show_page(PAGE_PROJECT)
    page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level1")
    file = repo / "app/app.vcxproj"
    file.write_bytes(file.read_bytes().replace(b"stdcpp20", b"stdcpp17"))
    view.review_changes()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    changes = window.current_tab().patch.files[0].raw
    assert b"+      <WarningLevel>Level1</WarningLevel>" in changes and b"stdcpp20" not in changes


def test_a_large_table_is_named_before_it_is_compiled(qtbot, place):
    repo = place.repository("alpha")
    table = """#pragma once
#include <array>
struct Entry { int id = 0; int kind = 1; int score = 2; int extra = 3; };
constexpr int kEntries = 40000;
inline std::array<Entry, kEntries * 2> kTable{};
"""
    window = opened(qtbot, place, place.patch(repo, {"core/Table.hpp": table}))
    tab = window.current_tab()
    qtbot.waitUntil(lambda: bool(tab._hazards), timeout=WAIT)
    assert tab.status_label.text() == "Table.hpp:5 may fill the memory while compiling"
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=WAIT)
    message = QApplication.clipboard().text()
    assert "can fill the memory" in message and "core/Table.hpp(5)" in message


def test_a_repository_that_is_forgotten_loses_its_setup(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    restore = window.forget_repos([str(repo)])
    assert not window.builds.is_ready(repo) and place.store.get("builds") == []
    restore()
    assert window.builds.setup(repo) == RELEASE and window.saved_repos() == [str(repo)]


def test_single_modes_and_clean(qtbot, place):
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    view.build(modes=(Mode("Debug", "x64").key,))
    assert view.pages.currentIndex() in (PAGE_PROBLEMS, PAGE_OUTPUT)
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert (repo / "build/Debug/app.exe").is_file() and not built(repo)
    view.build("Rebuild")
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert built(repo) and view.status.label.text().startswith("Rebuild succeeded")
    view.build("Clean")
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert not built(repo) and view.status.label.text().startswith("Build files deleted")


def test_a_changed_project_is_noticed_without_a_wait_in_the_window(qtbot, place, monkeypatch):
    shared = place.folder / "shared"
    shared.mkdir()
    (shared / "Common.cpp").write_text("int Common() { return 1; }\n")
    repo = place.repository("alpha")
    patch = place.patch(repo, {SESSION: GOOD})
    readers, real = [], testcopy.leads_outside

    def reads(root, solution):
        readers.append(threading.current_thread() is threading.main_thread())
        return real(root, solution)

    monkeypatch.setattr(testcopy, "leads_outside", reads)
    window = opened(qtbot, place, patch)
    builds, tab = window.builds, window.current_tab()
    builds.save_setup(repo, RELEASE)
    qtbot.waitUntil(lambda: builds.prepared(repo) and builds.settled)
    assert tab.can_test() and readers == [False]
    # nothing changed, so nothing is read again
    builds.prepare(repo)
    qtbot.waitUntil(lambda: builds.settled)
    assert readers == [False]
    project = project_text("app", ["main.cpp", "server\\Session.cpp", "..\\..\\shared\\Common.cpp"])
    (repo / "app/app.vcxproj").write_bytes(project.encode())
    builds.prepare(repo)
    qtbot.waitUntil(lambda: len(readers) == 2 and builds.settled)
    assert not tab.can_test() and readers == [False, False]
