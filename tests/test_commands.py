"""Own commands of a repository: kept with its setup, started like a configuration, and never
through a command line interpreter."""

import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_build_flow import WAIT, opened, place  # noqa: F401

from flowcodr import guard
from flowcodr.builder import builder_for, open_solution, own_command, setup_for, solutions
from flowcodr.buildmodel import NO_PROJECT, Order, Setup
from flowcodr.buildpage import PAGE_PROJECT, PAGE_SETUP
from flowcodr.commandrows import CommandRows, with_commands
from flowcodr.git import Git

PYTHON = f'"{sys.executable}"'.replace("\\", "/")
HELLO = f"Hello = {PYTHON} -c \"print('hello')\""


@pytest.fixture
def go(tmp_path):
    root = tmp_path / "tools"
    root.mkdir()

    def start(setup, *keys, **more):
        order = Order(root, root / setup.solution, keys, setup, **more)
        return builder_for(order, Git(), lambda *_: None, lambda *_: None).run()

    start.root = root
    return start


def own(*rows):
    return Setup(NO_PROJECT, commands=rows)


def test_a_command_has_a_name_and_a_program():
    setup = own("Pack = pack.py --all", "Same = a", "Same = b=c", "Empty =", "= nothing", "odd")
    assert setup.own_commands() == [("Pack", "pack.py --all"), ("Same", "b=c")]
    assert [str(mode) for mode in setup.own_modes()] == ["Pack", "Same"]
    assert setup.kind == "own" and not setup.ready
    again = Setup.load(setup.dump())
    assert again == setup


def test_it_runs_in_the_folder_of_the_repository(go):
    setup = own(f'Where = {PYTHON} -c "import os; print(os.getcwd())"')
    report = go(setup, "Where|$")
    assert report.ok and report.summary == "Where passed"
    assert Path(report.lines[-1]) == go.root


def test_its_end_decides(go):
    setup = own(f"Bad = {PYTHON} -c \"print('about to fail'); raise SystemExit(3)\"", HELLO)
    report = go(setup, "Bad|$", "Hello|$")
    (problem,) = report.problems
    assert not report.ok and problem.text == "Bad ended with code 3."
    assert "about to fail" in problem.details, "its last words, because nothing else says why"
    assert report.summary == "Bad failed: 1 error"
    assert "hello" not in report.lines, "nothing goes on after a failure"


def test_messages_of_compilers_are_found_in_it(go):
    line = "src/a.c(3): error C2059: syntax error"
    setup = own(f"Check = {PYTHON} -c \"print('{line}'); raise SystemExit(1)\"")
    (problem,) = go(setup, "Check|$").problems
    assert (problem.code, problem.line) == ("C2059", 3)


def test_a_program_that_is_missing_is_named(go):
    report = go(own("Gone = no-such-program-here --all"), "Gone|$")
    assert not report.ok and "no-such-program-here" in report.problems[0].text


def test_scripts_get_the_program_that_runs_them(tmp_path):
    (tmp_path / "tools").mkdir()
    script, shell = tmp_path / "tools/pack.py", tmp_path / "tools/pack.ps1"
    for file in (script, shell):
        file.write_text("")
    env = {"Path": ""}
    command = own_command(["tools/pack.py", "x; y"], tmp_path, env)
    assert command[1:] == [str(script), "x; y"] and "python" in Path(command[0]).name
    command = own_command(["tools/pack.ps1"], tmp_path, env)
    assert command[-2:] == ["-File", str(shell)] and "-NoProfile" in command
    assert own_command(["nothing", "a"], tmp_path, env) == ["nothing", "a"]


def test_commands_stand_beside_the_configurations(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    setup = Setup("pyproject.toml", commands=(HELLO,))
    modes = open_solution(tmp_path / "pyproject.toml", setup).modes
    assert str(modes[-1]) == "Hello" and len(modes) > 1
    assert solutions(tmp_path) == ["pyproject.toml"]
    only = setup_for(tmp_path, NO_PROJECT, setup)
    assert only.modes == ("Hello|$",) and only.commands == setup.commands
    assert setup_for(tmp_path, "pyproject.toml", only).commands == setup.commands


def test_a_new_name_goes_into_every_step():
    setup = Setup(
        "a.sln",
        ("Release|x64", "Pack|$"),
        test_modes=("Check|$",),
        quick_later_modes=("Pack|$",),
        commands=("Pack = pack.py", "Check = check.py"),
    )
    fresh = with_commands(setup, [("Pack", "Bundle", "pack.py")])
    assert fresh.modes == ("Release|x64", "Bundle|$") and fresh.quick_later_modes == ("Bundle|$",)
    assert fresh.test_modes == (), "a command that is gone leaves the steps"
    assert fresh.commands == ("Bundle = pack.py",)


def test_the_first_command_is_what_the_button_does():
    fresh = with_commands(Setup(NO_PROJECT), [("", "Pack", "pack.py")])
    assert fresh.modes == ("Pack|$",) and fresh.ready and fresh.only_steps


def test_rows(qtbot):
    rows = CommandRows()
    qtbot.addWidget(rows)
    rows.show()
    saved = []
    rows.edited.connect(saved.append)
    rows.show_setup(own())
    assert len(rows.rows) == 1 and not rows.rows[0].remove.isVisible()
    first = rows.rows[0]
    QTest.keyClicks(first.name, "Pa=ck")
    assert len(rows.rows) == 2, "there is always room for one more"
    first.name.editingFinished.emit()
    assert not saved, "a name alone is no command"
    QTest.keyClicks(first.line, "pack.py {repository}")
    first.line.editingFinished.emit()
    assert saved[-1].commands == ("Pa ck = pack.py {repository}",)
    second = rows.rows[1]
    QTest.keyClicks(second.name, "Pa ck")
    QTest.keyClicks(second.line, "other.py")
    second.line.editingFinished.emit()
    assert second.name.property("missing") and "Another" in second.name.toolTip()
    QTest.keyClicks(second.name, " 2")
    second.name.editingFinished.emit()
    assert not second.name.property("missing") and len(saved[-1].commands) == 2
    count = len(saved)
    second.name.editingFinished.emit()
    assert len(saved) == count, "nothing is different"
    first.remove.click()
    assert saved[-1].commands == ("Pa ck 2 = other.py",) and len(rows.rows) == 2


def test_a_repository_without_anything_to_build(qtbot, place):  # noqa: F811
    """It gets on the list for its commands, and the button starts the first one."""
    repo = place.repository("alpha")
    for file in repo.rglob("*"):
        if file.suffix in (".sln", ".vcxproj"):
            file.unlink()
    place.store.remember(repo)
    window = opened(qtbot, place)
    window.show_builds()
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    assert not window.builds.shown(str(repo))
    view._add(str(repo))
    qtbot.waitUntil(lambda: window.builds.shown(str(repo)) and not view._jobs, timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_SETUP
    assert not view.pages.isTabVisible(PAGE_PROJECT)
    assert view.list.rows()[0].words[0][0] == "Nothing chosen"
    view.build()
    assert view.status.label.text() == "No command chosen"
    row = view.setup_page.commands.rows[0]
    row.name.setText("Hello")
    row.line.setText(HELLO.partition("= ")[2])
    row.line.editingFinished.emit()
    qtbot.waitUntil(lambda: not view._jobs, timeout=WAIT)
    assert window.builds.setup(str(repo)).modes == ("Hello|$",)
    assert view.main_button.text() == "Run" and not view.rebuild_button.isVisible()
    qtbot.mouseClick(view.main_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.builds.report(str(repo)) is not None, timeout=WAIT)
    report = window.builds.report(str(repo))
    assert report.ok and "hello" in report.lines
    assert view.status.label.text().startswith("Hello passed")


@pytest.fixture
def small(monkeypatch):
    """A limit that a test can reach."""
    allowed = guard.Allowance(200 * guard.MB, 3, 0)
    monkeypatch.setattr(guard, "allowance", lambda *a, **k: allowed)
    monkeypatch.setattr(guard, "is_enough", lambda allowed: True)


def script(go, text: str) -> str:
    (go.root / "task.py").write_text(text)
    return f"Task = {PYTHON} task.py"


def test_the_guard_stops_a_command_that_fills_the_memory(go, small):
    setup = own(script(go, "import time\nx = bytearray(300 << 20)\ntime.sleep(30)\n"), HELLO)
    report = go(setup, "Task|$", "Hello|$")
    (problem,) = report.problems
    assert not report.ok and problem.source == "Build guard"
    assert problem.text == "Task needs more than 0 GB of memory"
    assert "hello" not in report.lines


@pytest.mark.parametrize(
    ("size", "source"),
    # a program with a lot of memory that says it got no more, and one that only has the word
    ((120, "Build guard"), (1, "Task")),
)
def test_a_program_that_gives_up_by_itself(go, small, size, source):
    text = f"import time\nx = bytearray({size} << 20)\ntime.sleep(0.8)\nraise MemoryError\n"
    (problem,) = go(own(script(go, text)), "Task|$").problems
    assert problem.source == source


def test_other_build_tools_get_the_same_limit(go, small, monkeypatch):
    names = ("CMAKE_BUILD_PARALLEL_LEVEL", "CARGO_BUILD_JOBS")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CARGO_BUILD_JOBS", "1")
    text = f"import os\nprint([os.environ[name] for name in {names}])\n"
    report = go(own(script(go, text)), "Task|$")
    assert report.lines[-1] == "['3', '1']", "what the user chose stays"
