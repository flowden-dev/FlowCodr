"""How the program of a repository is found and started."""

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from flowcodr import programs
from flowcodr.buildmodel import Options, Setup
from flowcodr.programs import (
    MANAGED,
    NATIVE,
    OTHER,
    PYTHON,
    RUNNER,
    NoProgram,
    launch_for,
    program_kind,
    python_entry,
)

EXE = ".exe" if sys.platform == "win32" else ""


def portable(subsystem=2, wide=True, managed=False) -> bytes:
    """The head of a program for Windows, as far as it is read."""
    head = bytearray(1024)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    optional = 0x80 + 24
    struct.pack_into("<H", head, optional, 0x20B if wide else 0x10B)
    struct.pack_into("<H", head, optional + 68, subsystem)
    if managed:
        struct.pack_into("<I", head, optional + (112 if wide else 96) + 14 * 8, 0x2000)
    return bytes(head)


@pytest.mark.parametrize("wide", [True, False])
@pytest.mark.parametrize("subsystem, console", [(2, False), (3, True)])
@pytest.mark.parametrize("managed", [True, False])
def test_the_head_of_a_program_says_what_it_is(tmp_path, wide, subsystem, console, managed):
    file = tmp_path / "hub.exe"
    file.write_bytes(portable(subsystem, wide, managed))
    assert program_kind(file) == (MANAGED if managed else NATIVE, console)


def test_a_small_program_that_loads_the_runtime_is_for_dotnet(tmp_path):
    file = tmp_path / "Hub.App.exe"
    file.write_bytes(portable(3))
    assert program_kind(file) == (NATIVE, True)
    for name in ("Hub.App.dll", "Hub.App.runtimeconfig.json"):
        (tmp_path / name).write_bytes(b"")
    assert program_kind(file) == (MANAGED, True)


@pytest.mark.parametrize("data", [b"", b"#!/bin/sh\n", b"MZ", portable()[:200], b"MZ" + bytes(500)])
def test_files_that_are_no_programs_for_windows(tmp_path, data):
    file = tmp_path / "hub.exe"
    file.write_bytes(data)
    assert program_kind(file)[0] == OTHER
    assert program_kind(tmp_path / "gone.exe") == (OTHER, False)


def project(root: Path, **files):
    for name, text in files.items():
        path = root / name.replace("__in__", "/").replace("_dot_", ".")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


@pytest.mark.parametrize(
    "toml, entry",
    [
        ('[project.scripts]\nhub = "hub.cli:main"', ("call", "hub.cli:main", False)),
        (
            '[project.scripts]\na = "hub.cli:main"\n[project.gui-scripts]\nb = "hub.app:App.run"',
            ("call", "hub.app:App.run", True),
        ),
        ('[project.scripts]\nhub = "hub.cli:main [extra]"', ("call", "hub.cli:main", False)),
        ('[project.scripts]\nhub = "nonsense here"', None),
        ("[project]\nscripts = 3", None),
        ("not toml", None),
    ],
)
def test_entry_points_of_a_python_project(tmp_path, toml, entry):
    (tmp_path / "pyproject.toml").write_text(toml)
    assert python_entry(tmp_path) == entry


def test_python_projects_without_entry_points(tmp_path):
    assert python_entry(tmp_path) is None
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("")
    assert python_entry(tmp_path) == ("file", str(tmp_path / "src/app.py"), False)
    (tmp_path / "main.pyw").write_text("")
    assert python_entry(tmp_path) == ("file", str(tmp_path / "main.pyw"), True)
    for name in ("alpha", "my_hub"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__main__.py").write_text("")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "My-Hub"')
    assert python_entry(tmp_path) == ("module", "my_hub", False), "the one of the project"


@pytest.fixture
def made(tmp_path):
    """A program that a build made."""
    root = tmp_path / "hub"
    (root / "bin").mkdir(parents=True)
    file = root / "bin/Hub.exe"
    file.write_bytes(portable())
    return root, [str(root / "bin/Hub.exe")]


def test_the_result_of_the_build_is_started(made, tmp_path):
    root, outputs = made
    launch = launch_for(root, Setup("hub.sln"), outputs, Options(), tmp_path)
    assert launch.command == (outputs[0],) and launch.folder == root / "bin"
    assert (launch.name, launch.kind, launch.console) == ("Hub", NATIVE, False)
    # it sees nothing of the builds
    of_builds = {"VSLANG", "MSBUILDTERMINALLOGGER", "_MSPDBSRV_ENDPOINT_", "DOTNET_CLI_UI_LANGUAGE"}
    assert not of_builds & (launch.env.keys() - os.environ.keys())
    assert launch.env["PATH"] == os.environ["PATH"]
    with pytest.raises(NoProgram, match="Build one"):
        launch_for(root, Setup("hub.sln"), [], Options(), tmp_path)


def test_the_setup_decides(made, tmp_path):
    root, outputs = made
    (root / "data").mkdir()
    setup = Setup("hub.sln", start='"{output}" --port 8 --root "{repository}"', start_in="data")
    launch = launch_for(root, setup, outputs, Options(), tmp_path, watch=False)
    assert launch.command == (outputs[0], "--port", "8", "--root", str(root))
    assert launch.folder == root / "data" and not launch.watch
    with pytest.raises(NoProgram, match="Folder not found: gone"):
        launch_for(root, Setup("hub.sln", start_in="gone"), outputs, Options(), tmp_path)


def test_a_command_of_python_is_known_as_one(made, tmp_path):
    root, _ = made
    (root / "tool.py").write_text("")
    launch = launch_for(root, Setup("hub.sln", start="tool.py --all"), [], Options(), tmp_path)
    assert launch.kind == PYTHON and launch.console
    assert launch.command[1:] == (str(root / "tool.py"), "--all")


def test_a_copy_has_data_of_its_own(made, tmp_path):
    """Otherwise a tool that is tried could write into the settings of the one in use."""
    root, _ = made
    copy = tmp_path / "copies/ab/hub"
    (copy / "bin").mkdir(parents=True)
    (copy / "bin/Hub.exe").write_bytes(portable())
    outputs = [str(copy / "bin/Hub.exe")]
    launch = launch_for(root, Setup("hub.sln"), outputs, Options(), tmp_path, copy)
    assert launch.env["FLOWCODR_DATA"] == str(copy.parent / "data")
    assert launch.root == str(root) and launch.copy == copy


def test_python_starts_from_the_copy_with_the_real_environment(tmp_path):
    root, copy = tmp_path / "hub", tmp_path / "copy/hub"
    for place in (root, copy):
        project(place, pyproject_dot_toml='[project.gui-scripts]\nhub = "hub.app:main"')
        (place / "src/hub").mkdir(parents=True)
    launch = launch_for(root, Setup("pyproject.toml"), [], Options(), tmp_path / "t", copy)
    assert launch.kind == PYTHON and not launch.console and launch.folder == copy
    assert str(copy / "src") in launch.env["PYTHONPATH"] and launch.name == "hub"
    assert launch.command[-2:] == ("call", "hub.app:main") and launch.trace is not None
    with pytest.raises(NoProgram, match="Name it in the build setup"):
        launch_for(tmp_path, Setup("pyproject.toml"), [], Options(), tmp_path)


def started(folder, kind, name, trace, *rest):
    command = [sys.executable, "-c", RUNNER, str(trace), kind, name, *rest]
    env = os.environ | {"PYTHONPATH": str(folder)}
    return subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=60)


def test_what_runs_a_program_leaves_its_errors_in_a_file(tmp_path):
    """Its console is gone when somebody wants to read them."""
    (tmp_path / "hub").mkdir()
    (tmp_path / "hub/__main__.py").write_text("import sys; print(__name__, sys.argv[1:])")
    (tmp_path / "hub/cli.py").write_text("class A:\n    def run():\n        return 4\n")
    bad = tmp_path / "bad.py"
    bad.write_text(
        "import threading, near\n"
        "side = threading.Thread(target=lambda: 1 / 0); side.start(); side.join()\n"
        "raise ValueError('no device')\n"
    )
    (tmp_path / "near.py").write_text("")
    trace = tmp_path / "trace.txt"
    done = started(tmp_path, "module", "hub", trace, "--all")
    assert done.stdout.strip() == "__main__ ['--all']" and not trace.exists()
    assert started(tmp_path, "call", "hub.cli:A.run", trace).returncode == 4
    done = started(tmp_path, "file", str(bad), trace)
    text = trace.read_text()
    assert done.returncode == 1 and "ZeroDivisionError" in text and "near" not in text
    assert text.rstrip().endswith("ValueError: no device") and "no device" in done.stderr
    assert f'File "{bad}", line 3' in text


def test_every_name_of_a_kind_is_different():
    assert len({NATIVE, MANAGED, PYTHON, OTHER}) == 4 and programs.CONSOLE != programs.WINDOW
