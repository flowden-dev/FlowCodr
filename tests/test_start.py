"""The start of the program, a second start that hands its patches over, and what other programs
are needed for."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from flowcodr import app as program
from flowcodr import desktop, helpers
from flowcodr.app import Instance, main
from flowcodr.desktop import open_in_editor, resolve_editor, split_command, terminal_command
from flowcodr.storage import Store
from flowcodr.window import MainWindow

linux = pytest.mark.skipif(sys.platform == "win32", reason="Windows has its own way")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The data of the program is in a folder of the test."""
    folder = tmp_path / "data"
    monkeypatch.setenv("FLOWCODR_DATA", str(folder))
    return folder


@pytest.fixture
def told(monkeypatch):
    shown = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda parent, title, text: shown.append((title, text))
    )
    return shown


@pytest.fixture
def first_look(monkeypatch):
    """Something looks at the window as soon as it is there, and then closes it."""
    seen = []

    def look(check):
        def once():
            window = next(
                (
                    w
                    for w in QApplication.topLevelWidgets()
                    if isinstance(w, MainWindow) and w.isVisible()
                ),
                None,
            )
            if window is None or not window.idle():
                QTimer.singleShot(50, once)
                return
            try:
                seen.append(check(window))
            finally:
                window.close()
                QTimer.singleShot(0, QApplication.instance().quit)

        QTimer.singleShot(50, once)
        return seen

    return look


# the start


def test_the_data_folder_can_be_moved(home):
    assert Store().folder == home


def test_a_patch_is_opened_and_everything_is_cleaned_up(qapp, home, tmp_path, first_look, told):
    place = tmp_path / "a.patch"
    place.write_bytes(
        b"diff --git a/a.txt b/a.txt\nnew file mode 100644\n--- /dev/null\n+++ b/a.txt\n@@ -0,0 +1 @@\n+x\n"
    )
    hook, handlers = sys.excepthook, list(logging.getLogger("flowcodr").handlers)
    seen = first_look(lambda window: (window.tab_count(), window.current_tab().patch.name))
    assert main([str(place)]) == 0
    assert seen == [(1, "a.patch")] and told == []
    assert sys.excepthook is hook and logging.getLogger("flowcodr").handlers == handlers
    assert not helpers.up()
    # the next start finds no lock in its way
    instance = Instance(Store())
    assert instance.acquire([])
    instance.server.close()
    instance.lock.unlock()


def test_an_error_nobody_expected_is_shown_and_logged(qapp, home, first_look, told):
    def check(window):
        try:
            raise RuntimeError("odd")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())

    first_look(check)
    assert main([]) == 0
    ((title, text),) = told
    assert title == "Unexpected error" and text.startswith("odd\n")
    assert "RuntimeError: odd" in (home / "application.log").read_text()


def test_a_start_that_fails_says_why(qapp, home, told, monkeypatch):
    home.write_text("a file where the folder should be")
    assert main([]) == 1
    assert told[0][0] == "FlowCodr could not start" and told[0][1]


def test_the_test_of_a_package(qapp, home, capsys, monkeypatch):
    """A package starts itself in a folder of its own, reads a patch and closes again."""
    assert main(["--smoke-test"]) == 0
    assert not home.exists(), "the data of the user is not touched"
    monkeypatch.setattr("flowcodr.smoke.check_pictures", lambda: 1 / 0)
    assert main(["--smoke-test"]) == 1
    assert "division" in capsys.readouterr().err


def test_the_menu_of_the_explorer(qapp, home, monkeypatch, capsys, told):
    from flowcodr.integration import Installed

    asked = []

    def install(folder, kinds):
        asked.append((folder, kinds))
        return Installed(folder, ("Start menu shortcuts could not be created",))

    monkeypatch.setattr(program, "install_menu", install)
    monkeypatch.setattr(program, "uninstall_menu", lambda: asked.append("removed"))
    Store().set("menu_kinds", ["folders", "odd"])
    assert main(["--install-menu"]) == 0 and main(["--uninstall-menu"]) == 0
    assert asked == [(home, ("folders",)), "removed"]
    assert "shortcuts" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["--install-menu", "--uninstall-menu"])


@linux
def test_there_is_no_explorer_on_other_systems(qapp, home, told):
    assert main(["--install-menu"]) == main(["--uninstall-menu"]) == 1
    assert all("Windows only" in text for _, text in told)


def test_old_copies_go_away_later(home, tmp_path, monkeypatch, caplog):
    asked = []

    def prune(folder):
        asked.append(folder)
        raise OSError("in use")

    monkeypatch.setattr(program, "prune_installations", prune)
    monkeypatch.setattr(program, "data_override", lambda: None)
    monkeypatch.setattr(program, "legacy_directories", lambda: (tmp_path / "old", home))

    class Now:
        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr(program.threading, "Thread", Now)
    program._prune_later(Store())
    assert asked == [home, tmp_path / "old"] and caplog.text.count("in use") == 2


# a second start


class Window:
    def __init__(self, room=True):
        self.room, self.opened, self.front = room, [], 0

    def can_accept(self):
        return self.room

    def open_paths(self, paths):
        self.opened += paths

    def bring_to_front(self):
        self.front += 1


@pytest.fixture
def first(qtbot, tmp_path):
    instance = Instance(Store(tmp_path / "first"))
    assert instance.acquire([])
    yield instance
    instance.server.close()
    instance.lock.unlock()


def say(qtbot, instance, data: bytes) -> bytes:
    """What the open window answers to another process."""
    socket = QLocalSocket()
    socket.connectToServer(instance.name)
    assert socket.waitForConnected(2000)
    socket.write(data)
    socket.flush()
    answer = bytearray()

    def finished():
        answer.extend(bytes(socket.readAll()))
        gone = socket.state() == QLocalSocket.LocalSocketState.UnconnectedState
        return bool(answer) or gone

    qtbot.waitUntil(finished, timeout=5000)
    return bytes(answer)


def test_an_open_window_takes_patches(qtbot, first, tmp_path):
    window = Window()
    first.attach(window)
    path = str(tmp_path / "a.patch")
    assert say(qtbot, first, json.dumps({"paths": [path]}).encode() + b"\n") == b"OK\n"
    # a start without a patch only brings the window to the front
    assert say(qtbot, first, b'{"paths": []}\n') == b"OK\n"
    assert window.opened == [path] and window.front == 2
    window.room = False
    assert say(qtbot, first, json.dumps({"paths": [path]}).encode() + b"\n") == b"FULL\n"
    assert window.front == 2


@pytest.mark.parametrize(
    "data",
    [
        b"nonsense\n",
        b"[]\n",
        b'{"paths": "a"}\n',
        b'{"paths": ["relative.patch"]}\n',
        b'{"paths": [7]}\n',
        json.dumps({"paths": ["/a"] * 65}).encode() + b"\n",
        b"x" * 70_000,
    ],
    # a long value would not fit into the environment of Windows, where pytest keeps the name
    ids=["no json", "no object", "no list", "relative", "no text", "too many", "too long"],
)
def test_other_programs_cannot_confuse_the_window(qtbot, first, data):
    window = Window()
    first.attach(window)
    assert say(qtbot, first, data) == b""
    assert window.opened == [] and window.front == 0


@pytest.mark.parametrize(
    ("answer", "message"),
    [(b"FULL\n", "30 patches"), (b"NO\n", "did not accept"), (b"x" * 40, "did not accept")],
)
def test_the_second_start_says_what_went_wrong(tmp_path, monkeypatch, answer, message):
    """The other window answers in another process, so a stand-in does it here."""

    class Socket:
        def __getattr__(self, name):
            return lambda *_: True

        def readAll(self):
            return answer

    second = Instance(Store(tmp_path / "second"))
    monkeypatch.setattr(second.lock, "tryLock", lambda _: False)
    monkeypatch.setattr(second, "_connect", Socket)
    with pytest.raises(OSError, match=message):
        second.acquire("a.patch")


def test_a_window_that_never_answers(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    holder, second = Instance(store), Instance(store)
    assert holder.lock.tryLock(0)
    monkeypatch.setattr(program, "HANDOFF_SECONDS", 0)
    with pytest.raises(OSError, match="not responding"):
        second.acquire([])
    # the first one ended meanwhile, so this one takes its place
    holder.lock.unlock()
    monkeypatch.setattr(program, "HANDOFF_SECONDS", 6)
    monkeypatch.setattr(second.lock, "tryLock", Answers(False, second.lock.tryLock))
    assert second.acquire([]) and second.server.isListening()
    second.server.close()
    second.lock.unlock()


class Answers:
    """The first call gets an answer, the next ones are real."""

    def __init__(self, first, then):
        self.answer, self.then, self.calls = first, then, 0

    def __call__(self, *args):
        self.calls += 1
        return self.answer if self.calls == 1 else self.then(*args)


def test_a_second_start_ends_after_handing_over(qapp, home, monkeypatch, told):
    monkeypatch.setattr(program.Instance, "acquire", lambda self, paths: False)
    monkeypatch.setattr("flowcodr.window.MainWindow", lambda *_: pytest.fail("no second window"))
    assert main([]) == 0 and told == []


# other programs


@linux
def test_functions_of_windows_do_nothing_elsewhere(qtbot):
    from PySide6.QtWidgets import QWidget

    widget = QWidget()
    qtbot.addWidget(widget)
    desktop.style_title_bar(widget, "#000000", "#000000", "#ffffff")
    desktop.set_app_id()
    assert desktop.shorten_waits() is desktop.screen_is_taken() is False
    assert desktop.video_is_playing() is False and desktop.wants_motion()
    assert desktop.front_program() == "" and desktop.programs_with_windows() == []
    assert desktop._registry(("Software",)) == [] == desktop._uninstall_entries("x")


@linux
def test_a_folder_is_shown(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    (tmp_path / "a.txt").write_text("x")
    assert desktop.reveal(tmp_path / "a.txt") and desktop.reveal(tmp_path)
    # a file that is gone shows the folder it was in
    assert desktop.reveal(tmp_path / "gone/b.txt")
    assert opened == [str(tmp_path)] * 3
    monkeypatch.setattr(desktop, "nearest_existing", lambda _: None)
    assert not desktop.reveal(tmp_path)


def executable(folder: Path, name: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


@linux
def test_editors_are_found_while_the_program_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "_found", {})
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    for name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert resolve_editor("auto") is None and resolve_editor("visualstudio") is None
    assert desktop.missing_editor_message("auto") == "No editor found"
    plain = executable(tmp_path / "bin", "gedit")
    assert resolve_editor("auto").executable == str(plain)
    code = executable(tmp_path / "bin", "code")
    found = resolve_editor("auto")
    assert found.command(Path("/a.py"), 7) == [str(code), "--goto", "/a.py:7"]
    assert desktop._found == {"vscode": str(code)}
    # it was removed again
    code.unlink()
    assert resolve_editor("vscode") is None
    # the one from the settings comes before one that was found
    chosen = executable(tmp_path, "own/code")
    assert resolve_editor("vscode", paths={"vscode": str(chosen)}).executable == str(chosen)


def test_an_own_command_for_the_editor():
    assert resolve_editor("custom", "") is None
    with pytest.raises(ValueError, match="batch"):
        resolve_editor("custom", "C:/a.cmd {file}")
    with pytest.raises(ValueError, match="quotes"):
        split_command('"open')
    assert split_command(' "C:/a b/x.exe"  -n "" ') == ["C:/a b/x.exe", "-n", ""]
    command = resolve_editor("custom", '"C:/Sublime Text/sublime_text.exe"').command
    assert command(Path("a.c"), 3) == ["C:/Sublime Text/sublime_text.exe", "a.c:3"]
    assert resolve_editor("custom", "odd.exe -w").arguments == ("-w", "{file}")


def test_visual_studio_is_asked_first(tmp_path, monkeypatch):
    """A running one goes to the line by itself, and a second process would open another."""
    started = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda command, **_: started.append(command))
    studio = desktop.Editor(
        "visualstudio", "VS", "C:/VS/devenv.exe", desktop.ARGUMENTS["visualstudio"]
    )
    answers = ["line", "file", None]
    monkeypatch.setattr("flowcodr.visualstudio.open_at", lambda *_: answers.pop(0))
    assert open_in_editor(studio, tmp_path / "a.cpp", 5) is True
    assert open_in_editor(studio, tmp_path / "a.cpp", 5) is False and started == []
    assert open_in_editor(studio, tmp_path / "a.cpp", 5) is True
    assert started[0][-1] == "Edit.GoTo 5"
    assert not open_in_editor(desktop.Editor("s", "s", "gedit", ("{file}",)), tmp_path / "a", 5)


@linux
def test_the_terminal(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert terminal_command(tmp_path) is None
    path = executable(tmp_path / "bin", "xterm")
    assert terminal_command(tmp_path)[0][0] == str(path)


def test_the_module_can_be_started(home):
    """`python -m flowcodr` is what the launcher and the docs use."""
    result = subprocess.run(
        [sys.executable, "-m", "flowcodr", "--version"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0 and result.stdout.strip() == program.__version__


def test_the_package_is_its_own_helper():
    """A package has no Python beside it, so it starts itself for everything in the background."""
    from flowcodr import debugger

    place = Path(__file__).resolve().parents[1] / "scripts/entrypoint.py"
    env = os.environ | {"PYTHONPATH": str(place.parents[1] / "src")}

    def answer(flag: str, order: bytes) -> bytes:
        command = [sys.executable, str(place), flag]
        return subprocess.run(
            command, input=order, capture_output=True, timeout=60, env=env, check=True
        ).stdout

    assert helpers.READY in answer(helpers.FLAG, b"")
    order = json.dumps({"module": "gone.dll", "offset": 1}).encode() + b"\n"
    assert isinstance(json.loads(answer(debugger.FLAG, order)), dict)
