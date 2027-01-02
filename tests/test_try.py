"""Starting the program with a patch before anything is applied, and what is shown when a program
crashes."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_build_flow import BAD, GOOD, RELEASE, SESSION, WAIT, content, opened, place  # noqa: F401
from test_stop_button import settled  # noqa: F401

from flowcodr import runs
from flowcodr.buildmodel import Setup
from flowcodr.buildpage import PAGE_PROBLEMS
from flowcodr.launcher import Running
from flowcodr.programs import Launch
from flowcodr.review import TAB_BUILD

LEFT = Qt.MouseButton.LeftButton
SHOWS = """import pathlib, time
print("window of", pathlib.Path(__file__).read_text().count("fresh"), flush=True)
time.sleep(60)
"""
CRASHES = """def draw(items):
    return items[5]


draw([])
"""


@pytest.fixture
def python(place):  # noqa: F811
    """A Python project with a program, and a way to patch it."""
    from conftest import run

    repo = place.folder / "viewer"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname = "viewer"\n')
    (repo / "main.pyw").write_text("print('old', flush=True)\n")
    run(repo, "init", "-q", "-b", "main")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "base")
    place.store.remember(repo)

    def patched(text: str) -> str:
        return place.patch(repo, {"main.pyw": text}, "viewer.patch")

    return repo, patched


@pytest.fixture
def started(monkeypatch):
    """Programs that would be started, without starting them."""
    found = []

    def start(launcher, launch: Launch, owner=None):
        running = Running(launch, owner)
        found.append(running)
        launcher.running.append(running)
        launcher.changed.emit(running)
        return running

    monkeypatch.setattr(runs.Launcher, "start", start)
    yield found


def ready(qtbot, tab):
    qtbot.waitUntil(lambda: tab.try_button.isVisible() and tab.try_button.isEnabled(), timeout=WAIT)


def test_the_program_starts_from_a_copy(qtbot, place, python, settled):  # noqa: F811
    repo, patched = python
    window = opened(qtbot, place, patched("# fresh fresh\n" + SHOWS))
    tab, programs = window.current_tab(), window.programs
    ready(qtbot, tab)
    button, where = tab.try_button, tab.try_button.geometry()
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: programs.of(repo, True) is not None, timeout=WAIT)
    running = programs.of(repo, True)
    qtbot.waitUntil(lambda: "window of 3" in running.lines, timeout=WAIT)
    assert (repo / "main.pyw").read_text() == "print('old', flush=True)\n", "nothing was applied"
    assert running.launch.env["FLOWCODR_DATA"] != str(place.store.folder)
    qtbot.waitUntil(lambda: button.text() == " Stop", timeout=WAIT)
    assert button.isEnabled() and abs(button.width() - where.width()) < 12
    assert tab.status_label.text() == "main is running" and not tab.busy()
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: programs.of(repo, True) is None, timeout=WAIT)
    assert button.text() == " Try" and tab.status_label.text() == "main ended"
    assert tab.apply_button.text() == " Apply patch", "the next step is the same as before"


def test_a_crash_is_shown_at_the_patch(qtbot, place, python):  # noqa: F811
    repo, patched = python
    window = opened(qtbot, place, patched(CRASHES))
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    qtbot.waitUntil(lambda: tab._crash is not None, timeout=WAIT)
    assert tab.tabs.currentIndex() == TAB_BUILD
    assert tab.status_label.text().startswith("main crashed: IndexError: list index out of range")
    problem = tab.problems.current()
    assert problem.line == 2 and Path(problem.path) == repo / "main.pyw", "not a file of the copy"
    qtbot.waitUntil(lambda: bool(tab.problems.code.isVisible()), timeout=WAIT)
    assert tab.shows_crash_of(str(repo))
    QApplication.clipboard().clear()
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: bool(QApplication.clipboard().text()), timeout=WAIT)
    text = QApplication.clipboard().text()
    assert "I tried your patch" in text and "`main` crashes" in text
    assert "## Crash" in text and "IndexError" in text and "return items[5]" in text
    assert str(repo.parent) not in text, "no folders of this computer"
    # another step begins, so the old crash is no longer what matters
    tab.try_patch()
    assert tab._crash is None
    qtbot.waitUntil(lambda: tab._crash is not None, timeout=WAIT)


def test_a_native_program_is_built_first(qtbot, place, started):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    assert tab.busy() and tab.apply_button.text() == " Building…"
    qtbot.waitUntil(lambda: bool(started), timeout=WAIT)
    (running,) = started
    copy = window.builds.copy_of(repo)
    assert Path(running.launch.command[0]).is_relative_to(copy), "the one of the copy"
    assert running.launch.copy == copy and running.launch.root == str(repo)
    assert "return 4" in content(repo) and not (repo / "build").exists()
    # it was the same build as before applying, so nothing is built twice
    assert tab.test_result() is not None and not tab.wants_test()


def test_code_that_does_not_compile_starts_nothing(qtbot, place, started):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: BAD}))
    window.builds.save_setup(repo, RELEASE)
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=WAIT)
    assert not started and tab.tabs.currentIndex() == TAB_BUILD
    assert "failed: 1 error" in tab.status_label.text() and tab.failed_test() is not None


def test_a_test_ends_the_program_that_holds_its_files(qtbot, place, python):  # noqa: F811
    """Windows does not replace the file of a program that runs."""
    repo, patched = python
    window = opened(qtbot, place, patched(SHOWS))
    window.builds.save_setup(repo, Setup("pyproject.toml", ("Syntax|",)))
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    qtbot.waitUntil(lambda: window.programs.of(repo, True) is not None, timeout=WAIT)
    running = window.programs.of(repo, True)
    qtbot.waitUntil(lambda: bool(running.lines), timeout=WAIT)
    window.builds.start(repo, test=True, modes=("Syntax|",))
    qtbot.waitUntil(lambda: running.over.is_set(), timeout=WAIT)
    qtbot.waitUntil(lambda: not window.builds.active(), timeout=WAIT)
    assert running.stopped and running.crash is None


def test_when_there_is_nothing_to_try(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    tab = window.current_tab()
    only = ("Pack = pack.py",)
    window.builds.save_setup(repo, Setup(".", ("Pack|$",), commands=only))
    tab._controls()
    assert not tab.can_try() and not tab.try_button.isVisible()
    window.builds.save_setup(repo, Setup(".", ("Pack|$",), start="hub.exe", commands=only))
    tab._controls()
    qtbot.waitUntil(lambda: tab.can_try() and tab.try_button.isVisible())


def test_a_program_that_is_not_found_is_named(qtbot, place, python):  # noqa: F811
    repo, patched = python
    window = opened(qtbot, place, patched("x = 1\n"))
    window.builds.save_setup(
        repo, Setup("pyproject.toml", ("Syntax|",), start="no-such-program --all")
    )
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    qtbot.waitUntil(
        lambda: tab.status_label.text().startswith("no-such-program did not start"), timeout=WAIT
    )
    assert tab.try_button.text() == " Try"


# the real folder


def test_run_stop_and_crash_in_the_builds(qtbot, place, python, settled):  # noqa: F811
    repo, _ = python
    (repo / "main.pyw").write_text(SHOWS)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view, programs = window.build_view, window.programs
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)
    button = view.run_button
    assert button.text() == "Start" and button.isEnabled(), "the other button runs the tests"
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: "window of" in view.output.toPlainText(), timeout=WAIT)
    assert (
        button.stops and button.text() == "Stop" and view.status.label.text() == "main is running"
    )
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: programs.of(repo) is None, timeout=WAIT)
    assert not button.stops and view.status.label.text() == "main ended"
    (repo / "main.pyw").write_text(CRASHES)
    window.start_program()
    qtbot.waitUntil(lambda: programs.crash(repo) is not None, timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    assert view.problems.current().text == "IndexError: list index out of range in draw"
    assert "main crashed" in view.status.label.text() and view.agent_button.isVisible()
    QApplication.clipboard().clear()
    view.copy_for_agent()
    qtbot.waitUntil(lambda: bool(QApplication.clipboard().text()), timeout=WAIT)
    text = QApplication.clipboard().text()
    assert text.startswith("`main` crashes. Find the cause and fix it.")
    assert "return items[5]" in text and "## Last output" in text


def test_the_menu_starts_and_stops(qtbot, place, python, menus, started):  # noqa: F811
    from PySide6.QtWidgets import QMenu

    repo, _ = python
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)

    def entry(text):
        menu = QMenu()
        view._fill_repo_menu(menu, [str(repo)])
        return next((a for a in menu.actions() if a.text() == text), None), menu

    action, _menu = entry("Start the program")
    action.trigger()
    qtbot.waitUntil(lambda: bool(started), timeout=WAIT)
    action, _menu = entry("Stop the program")
    action.trigger()
    assert started[0].stopped and entry("Start the program")[0] is None


def test_a_click_on_the_message_leads_to_the_crash(qtbot, place, python):  # noqa: F811
    """Once to the patch that was tried, once to the builds."""
    repo, patched = python
    window = opened(qtbot, place, patched(CRASHES))
    tab = window.current_tab()
    ready(qtbot, tab)
    tab.try_patch()
    qtbot.waitUntil(lambda: tab._crash is not None, timeout=WAIT)
    window.show_repos()
    window.show_crash(str(repo))
    assert window.shown_tab() is tab
    tab._crash = None
    (repo / "main.pyw").write_text(CRASHES)
    window.programs.start(str(repo), [])
    qtbot.waitUntil(lambda: not window.programs.active(repo), timeout=WAIT)
    window.show_crash(str(repo))
    assert window.shows_builds() and window.build_view.root == str(repo)


def test_one_program_at_a_time(qtbot, place, python, started):  # noqa: F811
    repo, _ = python
    window = opened(qtbot, place)
    for _ in range(3):
        window.programs.start(str(repo), [])
    qtbot.waitUntil(lambda: bool(started), timeout=WAIT)
    window.programs.start(str(repo), [])
    assert len(started) == 1 and window.programs.active(repo)


@pytest.mark.parametrize(
    "own, everywhere, watches",
    [("", True, True), ("", False, False), ("on", False, True), ("off", True, False)],
)
def test_who_decides_about_the_crash_catcher(qtbot, place, own, everywhere, watches):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    place.store.set("catch_crashes", everywhere)
    window.builds.save_setup(repo, Setup("app.sln", ("Release|x64",), crashes=own))
    assert window.programs.watches(repo) is watches


def test_start_settings(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)
    page = view.setup_page
    page.start.setText('"{output}" --dev')
    page.start.editingFinished.emit()
    page.start_in.setText("data")
    page.start_in.editingFinished.emit()
    page.crashes.setCurrentIndex(2)
    page.crashes.activated.emit(2)
    setup = window.builds.setup(repo)
    assert (setup.start, setup.start_in, setup.crashes) == ('"{output}" --dev', "data", "off")
    assert view.run_button.isEnabled() or view._can_start(str(repo))
