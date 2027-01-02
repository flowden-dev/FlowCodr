"""Programs that were started from here: what they write, how they end, and that they never
depend on the window."""

import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import dotnet_project
import pytest

from flowcodr import debugger, dotnet, launcher
from flowcodr.crash import Crash
from flowcodr.launcher import KEPT, Launcher
from flowcodr.programs import MANAGED, NATIVE, OTHER, PYTHON, Launch

WAIT = 20_000


@pytest.fixture
def start(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    made = Launcher(host, tmp_path / "programs")
    heard = {"lines": [], "crashes": [], "ended": []}
    made.printed.connect(lambda _, lines: heard["lines"].extend(lines))
    made.crashed.connect(lambda _, crash: heard["crashes"].append(crash))
    made.ended.connect(lambda running: heard["ended"].append(running))

    def go(code: str, **more):
        root = tmp_path / "hub"
        root.mkdir(exist_ok=True)
        command = more.pop("command", None) or (sys.executable, "-u", "-c", code)
        usual = {"kind": PYTHON, "root": str(root)}
        launch = Launch(tuple(command), root, dict(os.environ), "hub", **usual | more)
        return made.start(launch)

    def over(running):
        qtbot.waitUntil(lambda: running in heard["ended"], timeout=WAIT)
        return running

    go.launcher, go.heard, go.over, go.root = made, heard, over, tmp_path / "hub"
    yield go
    for running in list(made.running):
        running.stop()
        running.over.wait(10)


def test_what_it_writes_arrives(start):
    running = start("print('one'); print('zwei äöü'); print('no end', end='')")
    assert running.summary == "hub is running" and start.launcher.of(start.root) is running
    start.over(running)
    assert start.heard["lines"] == ["one", "zwei äöü", "no end"] == list(running.lines)
    assert running.code == 0 and running.summary == "hub ended" and running.seconds > 0
    assert start.launcher.running == [] and start.launcher.of(start.root) is None


def test_another_code_is_no_crash(start):
    running = start.over(start("raise SystemExit(3)"))
    assert running.summary == "hub ended with code 3" and not start.heard["crashes"]


def test_an_error_at_the_end(start):
    running = start.over(start("def f():\n    raise ValueError('bad')\nf()"))
    (crash,) = start.heard["crashes"]
    assert crash.reason == "ValueError: bad" and crash.frames[0].function == "f"
    assert running.crash == crash and running.summary == "hub crashed" and not crash.alive
    assert crash.lines[-1] == "ValueError: bad"


def test_an_error_that_the_program_survives(start, qtbot):
    """Such as a slot of a window. The program goes on and nobody would see it."""
    code = (
        "import traceback, sys\n"
        "try:\n    1 / 0\nexcept ZeroDivisionError:\n    traceback.print_exc()\n"
        "sys.stdin.read() if False else __import__('time').sleep(60)"
    )
    running = start(code)
    qtbot.waitUntil(lambda: bool(start.heard["crashes"]), timeout=WAIT)
    (crash,) = start.heard["crashes"]
    assert crash.alive and crash.summary == "hub had an error" and not running.over.is_set()
    running.stop()
    start.over(running)
    assert len(start.heard["crashes"]) == 1 and running.summary == "hub ended"


def test_stop_ends_it_at_once(start, qtbot):
    running = start("import time\nprint('up')\ntime.sleep(60)")
    qtbot.waitUntil(lambda: start.heard["lines"] == ["up"], timeout=WAIT)
    begin = time.monotonic()
    running.stop()
    start.over(running)
    assert time.monotonic() - begin < 5 and running.summary == "hub ended"
    assert not start.heard["crashes"], "somebody wanted it"


def test_a_program_that_is_missing(start):
    running = start.over(
        start("", command=(str(start.root / "gone.exe"),), kind=NATIVE, watch=False)
    )
    assert running.failed and running.summary.startswith("hub did not start: ")
    assert not start.heard["crashes"]


def test_a_copy_is_free_after_its_program_ended(start, tmp_path, qtbot):
    code = "print('up'); import time; time.sleep(60)"
    tried, real = start(code, copy=tmp_path / "copy"), start(code)
    other = start(code, copy=tmp_path / "copy", root=str(tmp_path / "other"))
    qtbot.waitUntil(lambda: len(start.heard["lines"]) == 3, timeout=WAIT)
    assert start.launcher.of(start.root, tried=True) is tried
    assert start.launcher.of(start.root) is real
    ends = start.launcher.free_copy(start.root)
    assert len(ends) == 1 and ends[0].wait(10), "the writer waits in its own thread for this"
    assert not real.over.is_set() and not other.over.is_set()


def test_programs_go_on_without_the_window(start, tmp_path, qtbot):
    """They write into a file, so there is no pipe that breaks."""
    done = tmp_path / "done.txt"
    code = (
        "import time, sys\nprint('up')\ntime.sleep(1)\n"
        "for _ in range(2000): print('still here, and nobody reads it')\n"
        f"open({str(done)!r}, 'w').write('fine')"
    )
    running = start(code)
    qtbot.waitUntil(lambda: bool(start.heard["lines"]), timeout=WAIT)
    start.launcher.leave()
    assert running.over.wait(5)
    qtbot.waitUntil(done.exists, timeout=WAIT)
    assert start.heard["lines"] == ["up"] and not start.heard["ended"]


def test_the_files_of_old_programs_are_deleted(start):
    folder = start.launcher.folder
    folder.mkdir(parents=True)
    for number in range(KEPT + 5):
        (folder / f"2020010{number:02}.txt").write_text("")
        (folder / f"2020010{number:02}.dmp").write_text("")
    start.over(start("print('x')"))
    assert len(list(folder.glob("*.txt"))) == KEPT + 1
    assert len(list(folder.glob("*.dmp"))) == KEPT


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_signal_is_a_crash(start):
    code = "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"
    start.over(start(code, kind=OTHER))
    assert start.heard["crashes"][0].reason == "Segmentation fault"


def test_a_code_of_windows_is_a_crash(start, monkeypatch):
    """Nothing else says anything about it, so the code is all there is."""
    monkeypatch.setattr(launcher.windowslog, "crash_of", lambda *_: None)
    made = start.launcher
    running = launcher.Running(Launch(("hub.exe",), start.root, {}, "hub", NATIVE))
    running.code = 0xC00000FD
    assert made._find(running, []) == Crash("hub", "Stack overflow", "0xC00000FD")
    noted = Crash("hub", "noted", "0xC0000005")
    monkeypatch.setattr(launcher.windowslog, "crash_of", lambda *_: noted)
    assert made._find(running, []) is noted
    running.code = 1
    assert made._find(running, []) is None


@pytest.mark.skipif(dotnet_project.sdk() is None, reason="needs the .NET SDK")
def test_an_exception_of_a_real_program_for_dotnet(start, tmp_path):
    import subprocess

    from flowcodr.builder import program_in

    place = tmp_path / "net"
    place.mkdir()
    dotnet_project.fill(place, tests=False)
    subprocess.run(
        [str(dotnet.find().program), "build", "App/App.csproj", "-v:q", "-nologo"],
        cwd=place,
        check=True,
        capture_output=True,
        env=os.environ | {"DOTNET_CLI_TELEMETRY_OPTOUT": "1"},
    )
    program = program_in([str(path) for path in place.glob("App/bin/Debug/*/App.dll")])
    start.over(start("", command=(str(program), "crash"), kind=MANAGED, root=str(place)))
    (crash,) = start.heard["crashes"]
    assert crash.reason == "System.InvalidOperationException: no crash"
    frame = crash.first_of(place)
    assert frame.function.startswith("Hub.Limits.Fail") and frame.line == 12


# the debugger, played by a script


@pytest.fixture
def helper(start, monkeypatch, tmp_path):
    """What the watching process says, and what it is told."""
    script, told = tmp_path / "helper.py", tmp_path / "told.txt"

    def says(*answers, listens=False):
        rows = "\n".join(f"print({json.dumps(json.dumps(a))}, flush=True)" for a in answers)
        wait = f"open({str(told)!r}, 'a').write(sys.stdin.readline())\n" if listens else ""
        end = "print('{\"ended\": 1}', flush=True)\n" if listens else ""
        first = f"open({str(told)!r}, 'w').write(sys.stdin.readline())\n"
        script.write_text(f"import sys\n{first}print('text', file=sys.stderr)\n{rows}\n{wait}{end}")
        monkeypatch.setattr(debugger, "command", lambda: [sys.executable, str(script)])
        monkeypatch.setattr(launcher, "watches", lambda _: True)
        return told

    return says


FRAME = {"function": "Hub::record", "path": "hub.cpp", "line": 7, "module": "hub.exe", "offset": 3}
CRASH = {"code": 0xC0000005, "parameters": [0, 16], "frames": [FRAME], "details": [], "dump": "d"}


def test_a_crash_that_the_debugger_saw(start, helper):
    told = helper({"started": 77}, {"line": "debug text"}, {"crash": CRASH}, {"ended": 0xC0000005})
    running = start.over(start("", kind=NATIVE, console=True))
    order = json.loads(told.read_text())
    assert order["console"] is True and order["dump"].endswith(".dmp")
    (crash,) = start.heard["crashes"]
    assert crash.reason == "Access violation reading 0x10" and crash.dump == "d"
    assert crash.frames[0].function == "Hub::record" and running.pid == 77
    assert set(start.heard["lines"]) == {"text", "debug text"}


def test_a_cpp_exception_has_a_name_and_a_text(start, helper):
    thrown = {"code": 0xE06D7363, "details": ["std::runtime_error: no device"]}
    helper({"started": 1}, {"crash": CRASH | thrown}, {"ended": 0xE06D7363})
    start.over(start("", kind=NATIVE))
    assert start.heard["crashes"][0].reason == "std::runtime_error: no device"


def test_stop_goes_to_the_debugger(start, helper, qtbot):
    told = helper({"started": 1}, listens=True)
    running = start("", kind=NATIVE)
    qtbot.waitUntil(lambda: running.pid == 1, timeout=WAIT)
    running.stop()
    start.over(running)
    assert told.read_text().endswith("stop\n") and running.summary == "hub ended"


def test_a_program_that_windows_refuses(start, helper):
    helper({"failed": 2, "text": "The system cannot find the file specified."})
    running = start.over(start("", kind=NATIVE))
    assert running.failed and running.note == "The system cannot find the file specified."


def test_a_program_for_administrators_is_started_another_way(start, helper, monkeypatch):
    helper({"failed": 740, "text": "elevation"})
    opened = []
    monkeypatch.setattr(os, "startfile", lambda *a: opened.append(a), raising=False)
    running = start.over(start("", kind=NATIVE, command=("C:/hub.exe", "--all", "a b")))
    assert opened == [("C:/hub.exe", "open", '--all "a b"', str(start.root))]
    assert not running.failed and "administrator" in running.note


def test_a_debugger_that_dies_is_no_success(start, helper):
    helper({"started": 5})
    running = start.over(start("", kind=NATIVE))
    assert running.failed and "watching process" in running.note


def test_paths_of_the_copy_are_those_of_the_repository(start, helper, tmp_path):
    copy = tmp_path / "copies/ab/hub"
    frame = FRAME | {"path": str(copy / "src/hub.cpp")}
    helper({"started": 1}, {"crash": CRASH | {"frames": [frame]}}, {"ended": 0xC0000005})
    start.over(start("", kind=NATIVE, copy=copy))
    assert Path(start.heard["crashes"][0].frames[0].path) == start.root / "src/hub.cpp"


def test_which_programs_get_a_debugger(monkeypatch):
    launch = Launch(("a",), Path(), {}, "a")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    assert launcher.watches(launch)
    for other in (replace(launch, kind=MANAGED), replace(launch, watch=False)):
        assert not launcher.watches(other)
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    assert not launcher.watches(launch)
