"""FlowCodr and its own repository: when it updates, when it does not, and that the setup waits
for it. The setup itself is only played here, except for the tests that run on Windows."""

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import run
from test_build_flow import GOOD, SESSION, WAIT, opened, place  # noqa: F401

from flowcodr import __version__, selfupdate
from flowcodr.buildmodel import Report, Setup
from flowcodr.selfupdate import WAIT_FOR, differs, is_source, version_in

ROOT = Path(__file__).resolve().parents[1]
CORE = "src/flowcodr/core.py"


@pytest.fixture
def source(place):  # noqa: F811
    """A small repository that looks like the one of this program."""
    repo = place.folder / "flow"
    for name, text in {
        "pyproject.toml": '[project]\nname = "flowcodr"\n',
        "Setup-Windows.cmd": "@echo off\n",
        "src/flowcodr/__init__.py": '"""x"""\n\n__version__ = "9.9.9"\n',
        CORE: "VALUE = 1\n",
    }.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    run(repo, "init", "-q", "-b", "main")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "base")
    place.store.remember(repo)
    place.store.set("auto_test", "off")
    place.store.set("auto_later", "off")
    return repo


@pytest.fixture
def setups(monkeypatch):
    """Every setup that would be started."""
    found = []
    monkeypatch.setattr(selfupdate, "start_setup", found.append)
    monkeypatch.setattr(selfupdate, "is_installed", lambda: True)
    monkeypatch.setattr(selfupdate.UpdateDialog, "exec", None)
    return found


def test_which_folder_is_the_source(source, tmp_path):
    assert is_source(source) and is_source(ROOT) and not is_source(tmp_path)
    assert version_in(source) == "9.9.9" and version_in(tmp_path) == ""
    (source / "Setup-Windows.cmd").unlink()
    assert not is_source(source)


def test_a_project_that_only_uses_it_is_not_the_source(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "other"\ndependencies = ["flowcodr"]'
    )
    (tmp_path / "Setup-Windows.cmd").write_text("")
    assert not is_source(tmp_path)


def test_this_process_was_not_installed():
    """Tests and a start from the source never update anything."""
    assert not selfupdate.is_installed()


def test_the_same_program_needs_no_update(tmp_path):
    here, there = tmp_path / "installed", tmp_path / "repo/src/flowcodr"
    for folder, end in ((here, b"\n"), (there, b"\r\n")):
        folder.mkdir(parents=True)
        (folder / "a.py").write_bytes(b"x = 1" + end)
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__/a.pyc").write_bytes(os.urandom(4))
    assert not differs(tmp_path / "repo", here), "line endings are no difference"
    (there / "b.py").write_text("")
    assert differs(tmp_path / "repo", here)


def applied(qtbot, place, source, **options):  # noqa: F811
    window = opened(qtbot, place, place.patch(source, {"README.md": "x", CORE: "VALUE = 2\n"}))
    for name, on in options.items():
        window.set_option(name, on)
    tab = window.current_tab()
    tab.commit_panel.set_message("Change the core")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    return window, tab


def test_after_the_last_step_it_restarts(qtbot, place, source, setups):  # noqa: F811
    window, tab = applied(qtbot, place, source, commit_after_apply=True, push_after_commit=False)
    qtbot.waitUntil(lambda: window.updater.dialog is not None, timeout=WAIT)
    dialog = window.updater.dialog
    assert dialog.text.text() == f"{__version__}  →  9.9.9" and dialog.now.text() == "Restart (5)"
    assert not setups
    dialog._tick()
    assert dialog.now.text() == "Restart (4)"
    for _ in range(4):
        dialog._tick()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=WAIT)
    assert setups == [source], "only after the window was closed"
    again = place.store.get("updating")
    assert again["from"] == __version__


def test_not_now(qtbot, place, source, setups):  # noqa: F811
    window, _ = applied(qtbot, place, source, commit_after_apply=True, push_after_commit=False)
    qtbot.waitUntil(lambda: window.updater.dialog is not None, timeout=WAIT)
    window.updater.dialog.later.click()
    assert not window.updater.pending and window.isVisible()
    window.close()
    assert not setups, "no means no, also when the window closes later"


def test_it_waits_for_the_commit(qtbot, place, source, setups):  # noqa: F811
    window, tab = applied(qtbot, place, source, commit_after_apply=False, push_after_commit=False)
    assert window.updater.pending and tab.can_commit() and not window.updater.ready()
    window.updater.look()
    assert window.updater.dialog is None
    tab.commit()
    qtbot.waitUntil(lambda: window.updater.dialog is not None, timeout=WAIT)
    window.updater.dialog.reject()


def test_closing_the_window_is_soon_enough(qtbot, place, source, setups):  # noqa: F811
    window, _ = applied(qtbot, place, source, commit_after_apply=False, push_after_commit=False)
    window.close()
    assert setups == [source]


def test_another_patch_is_not_interrupted(qtbot, place, source, setups):  # noqa: F811
    other = place.repository("alpha")
    window = opened(
        qtbot,
        place,
        place.patch(source, {CORE: "VALUE = 2\n"}),
        place.patch(other, {SESSION: GOOD}),
    )
    window.set_option("commit_after_apply", True)
    tab = window.tabs()[0]
    window.select_tab(tab)
    tab.commit_panel.set_message("Change the core")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    window.updater.look()
    assert window.updater.pending and window.updater.dialog is None
    window.close_tab(window.tabs()[-1], done=True)
    qtbot.waitUntil(lambda: window.updater.dialog is not None, timeout=WAIT)
    window.updater.dialog.reject()


def test_a_failed_build_is_not_installed(qtbot, place, source, setups):  # noqa: F811
    window, _ = applied(qtbot, place, source, commit_after_apply=False, push_after_commit=False)
    updater = window.updater
    window.builds.save_setup(source, Setup("pyproject.toml", ("Tests|",)))
    bad = Report(str(source), started=time.time() + 1, ok=False)
    from flowcodr.storage import path_key

    window.builds._reports[path_key(source)] = bad
    updater.ready = lambda: True
    updater.look()
    assert not updater.pending and updater.dialog is None


@pytest.mark.parametrize("reason", ["switched off", "not installed", "another repository", "same"])
def test_when_nothing_happens(qtbot, place, source, setups, monkeypatch, reason):  # noqa: F811
    if reason == "switched off":
        place.store.set("self_update", False)
    elif reason == "not installed":
        monkeypatch.setattr(selfupdate, "is_installed", lambda: False)
    elif reason == "another repository":
        (source / "Setup-Windows.cmd").unlink()
        run(source, "commit", "-qam", "gone")
    else:
        monkeypatch.setattr(selfupdate, "differs", lambda *_: False)
    window, _ = applied(qtbot, place, source, commit_after_apply=True, push_after_commit=False)
    window.updater.look()
    assert not window.updater.pending and window.updater.dialog is None
    window.close()
    assert not setups


@pytest.mark.parametrize(
    "saved, text",
    [
        ({"from": "1.0", "at": "now"}, f"Updated to {__version__}"),
        ({"from": __version__, "at": "now"}, "FlowCodr updated"),
        ({"from": "1.0", "at": 5.0}, ""),
        ({"from": "1.0"}, ""),
        ("nonsense", ""),
        (None, ""),
    ],
)
def test_after_the_restart(qtbot, place, saved, text):  # noqa: F811
    if isinstance(saved, dict) and saved.get("at") == "now":
        saved = saved | {"at": time.time()}
    window = opened(qtbot, place)
    place.store.set("updating", saved)
    assert window.updater.came_back() == text
    assert window.updater.came_back() == "", "said once"


def test_how_the_setup_is_started(source, monkeypatch):
    started = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **more: started.append((command, more))
    )
    monkeypatch.setenv("PYTHONPATH", "x")
    monkeypatch.setenv("__PYVENV_LAUNCHER__", "x")
    selfupdate.start_setup(source)
    (command, more), *_ = started
    assert command[:3] == ["cmd.exe", "/d", "/c"] and more["cwd"] == str(source)
    assert more["env"][WAIT_FOR] == str(os.getpid())
    assert not {"PYTHONPATH", "__PYVENV_LAUNCHER__"} & set(more["env"])


# the setup


@pytest.fixture
def setup(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location(
        "setup_windows", ROOT / "scripts/setup_windows.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return module


class Played:
    """The programs that the setup starts."""

    def __init__(self, setup, monkeypatch, pip=0):
        self.commands, self.opened = [], []
        monkeypatch.setattr(setup.subprocess, "run", self.run)
        monkeypatch.setattr(setup.subprocess, "Popen", self.opened.append)
        monkeypatch.setattr(setup, "runtime_works", lambda _: True)
        self.pip = pip

    def run(self, command, **_):
        self.commands.append(command)
        code = self.pip if "pip" in command else 0
        return subprocess.CompletedProcess(command, code)


def test_setup_installs_and_starts(setup, monkeypatch, capsys):
    played = Played(setup, monkeypatch)
    assert setup.install() == 0
    assert [c[2] for c in played.commands] == ["pip", "flowcodr"]
    assert played.commands[0][-1] == str(ROOT) and played.commands[1][-1] == "--install-menu"
    assert played.opened[0][-2:] == ["-m", "flowcodr"] and "Installed" in capsys.readouterr().out


def test_setup_waits_for_the_program_that_started_it(setup, monkeypatch):
    waited = []
    monkeypatch.setattr(setup, "wait_for", waited.append)
    monkeypatch.setenv(WAIT_FOR, "4711")
    Played(setup, monkeypatch)
    setup.install()
    assert waited == ["4711"] and WAIT_FOR not in os.environ, "the new program does not wait"


def test_an_update_that_fails_opens_the_earlier_version(setup, monkeypatch):
    monkeypatch.setattr(setup, "wait_for", lambda _: None)
    played = Played(setup, monkeypatch, pip=1)
    with pytest.raises(SystemExit, match="Installation failed"):
        setup.install()
    assert not played.opened, "the first setup has nothing to go back to"
    monkeypatch.setenv(WAIT_FOR, "4711")
    with pytest.raises(SystemExit, match="Installation failed"):
        setup.install()
    assert len(played.opened) == 1


def test_a_number_that_is_none(setup):
    for text in (None, "", "12; calc", "-4"):
        assert setup.wait_for(text) is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_the_setup_really_waits(setup):
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"]) as process:
        begin = time.monotonic()
        setup.wait_for(str(process.pid))
        assert time.monotonic() - begin > 1 and process.poll() is not None
    assert setup.wait_for(str(process.pid)) is None


def test_a_folder_in_use_stays(setup, tmp_path, monkeypatch):
    folder = tmp_path / "runtime"
    folder.mkdir()
    assert setup.remove_tree(folder) and not folder.exists() and setup.remove_tree(folder)
    folder.mkdir()

    def locked(*_):
        raise PermissionError

    monkeypatch.setattr(Path, "rename", locked)
    assert not setup.remove_tree(folder) and folder.exists()


def test_old_names_of_the_program_are_removed(setup, tmp_path):
    for name in ("Patch2Repo", "PatchToRepo"):
        (tmp_path / name / "runtime").mkdir(parents=True)
        (tmp_path / name / "preferences.sqlite3").write_text("")
    setup.retire_legacy()
    assert not list(tmp_path.glob("*/runtime"))
    assert len(list(tmp_path.glob("*/preferences.sqlite3"))) == 2, "the settings move later"
