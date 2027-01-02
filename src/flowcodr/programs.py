"""Which program a repository has, and how it is started: as a window or with a console, from the
real folder or from a test copy. Reads files and starts nothing."""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from . import pythonproject
from .builder import after_command, own_command, program_environment, program_in
from .buildmodel import Setup
from .patch import PatchError
from .pythonproject import settings as python_settings
from .solution import Mode

NATIVE, MANAGED, PYTHON, OTHER = "native", "managed", "python", "other"
WINDOW, CONSOLE = 2, 3
_NAME = re.compile(r"^(?P<module>[\w.]+)(?::(?P<call>[\w.]+))?(?:\s*\[.*\])?$")
_FILES = ("main.py", "app.py", "run.py", "main.pyw", "app.pyw")
# runs a file, a module or a function of a project, and leaves what went wrong in a file. The
# console of a program is gone as soon as it ends
RUNNER = """
import importlib, runpy, sys, threading, traceback
place, kind, name, *rest = sys.argv[1:]
def told(kind, error, trace, *_):
    text = "".join(traceback.format_exception(kind, error, trace))
    with open(place, "a", encoding="utf-8", errors="replace") as file:
        file.write(text)
    sys.stderr and print(text, end="", file=sys.stderr)
sys.excepthook = told
threading.excepthook = lambda found: told(found.exc_type, found.exc_value, found.exc_traceback)
sys.argv = [name, *rest]
if kind == "call":
    module, _, call = name.partition(":")
    found = importlib.import_module(module)
    for part in call.split("."):
        found = getattr(found, part)
    sys.exit(found())
elif kind == "module":
    runpy.run_module(name, run_name="__main__", alter_sys=True)
else:
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(name)))
    runpy.run_path(name, run_name="__main__")
"""


class NoProgram(PatchError):
    pass


@dataclass(frozen=True)
class Launch:
    """A program that is ready to be started."""

    command: tuple[str, ...]
    folder: Path
    env: dict[str, str]
    name: str
    kind: str = NATIVE
    # it needs a window for its text
    console: bool = False
    root: str = ""
    copy: Path | None = None
    # find out where it crashes, which needs a debugger for native programs
    watch: bool = True
    # where Python leaves its errors
    trace: Path | None = None


def program_kind(path: Path) -> tuple[str, bool]:
    """(what it was made with, whether it has a console) of a program for Windows."""
    try:
        with path.open("rb") as file:
            head = file.read(4096)
    except OSError:
        return OTHER, False
    if head[:2] != b"MZ" or len(head) < 0x40:
        return (MANAGED if _has_runtime(path) else OTHER), True
    start = struct.unpack_from("<I", head, 0x3C)[0]
    if head[start : start + 4] != b"PE\0\0" or len(head) < start + 256:
        return OTHER, False
    wide = struct.unpack_from("<H", head, start + 24)[0] == 0x20B
    subsystem = struct.unpack_from("<H", head, start + 24 + 68)[0]
    # the last but one of the tables is about the code for .NET
    tables = start + 24 + (112 if wide else 96)
    managed = struct.unpack_from("<I", head, tables + 14 * 8)[0] != 0
    kind = MANAGED if managed or _has_runtime(path) else NATIVE
    return kind, subsystem == CONSOLE


def _has_runtime(path: Path) -> bool:
    """The small program beside a library for .NET only loads the runtime."""
    stem = path.with_suffix("") if path.suffix.casefold() == ".exe" else path
    return Path(f"{stem}.runtimeconfig.json").is_file() and Path(f"{stem}.dll").is_file()


def python_entry(root: Path) -> tuple[str, str, bool] | None:
    """(kind, name, whether it has a window) of what starts a Python project."""
    project = python_settings(root).get("project", {})
    project = project if isinstance(project, dict) else {}
    for table, window in (("gui-scripts", True), ("scripts", False)):
        entries = project.get(table)
        for text in entries.values() if isinstance(entries, dict) else ():
            match = _NAME.match(str(text).strip())
            if match and match["call"]:
                return "call", f"{match['module']}:{match['call']}", window
    name = re.sub(r"[-.]+", "_", str(project.get("name", ""))).casefold()
    for base in (root / "src", root):
        packages = sorted(path.parent for path in base.glob("*/__main__.py"))
        packages.sort(key=lambda path: path.name.casefold() != name)
        if packages and packages[0].name.isidentifier():
            return "module", packages[0].name, False
    for base in (root, root / "src"):
        for file in _FILES:
            if (base / file).is_file():
                return "file", str(base / file), file.endswith(".pyw")
    return None


def _python_launch(root: Path, place: Path, setup: Setup, env, trace: Path) -> Launch:
    entry = python_entry(place)
    if entry is None:
        raise NoProgram("No program found. Name it in the build setup.")
    kind, name, window = entry
    python = pythonproject.interpreter(root, setup.studio)
    for key, value in pythonproject.variables(place, python).items():
        for old in [k for k in env if k.casefold() == key.casefold()]:
            del env[old]
        env[key] = value
    command = (str(python), "-c", RUNNER, str(trace), kind, name)
    title = Path(name).stem if kind == "file" else name.partition(":")[0].partition(".")[0]
    # programs with a window have a Python without a console
    return Launch(command, place, env, title, PYTHON, not window, trace=trace)


def launch_for(
    root: Path,
    setup: Setup,
    outputs: list[str],
    options,
    traces: Path,
    copy: Path | None = None,
    watch: bool = True,
) -> Launch:
    """How the program of a repository is started. `outputs` is what the last build made, and
    `copy` the folder to start it from instead of the repository."""
    place = copy or root
    env = program_environment(options)
    if copy is not None:
        # a tool that keeps its settings there must not meet the one that is in use
        env["FLOWCODR_DATA"] = str(copy.parent / "data")
    program = program_in(outputs)
    folder = _folder(setup, place, program)
    if setup.start.strip():
        command = after_command(setup.start, place, Mode("", ""), str(program or ""))
        command = own_command(command, place, env)
        path = Path(command[0])
        kind, console = program_kind(path) if path.is_absolute() else (OTHER, True)
        if re.match(r"(?i)^pythonw?[\d.]*(?:\.exe)?$", path.name):
            kind, console = PYTHON, not path.name.casefold().startswith("pythonw")
        return Launch(tuple(command), folder, env, path.stem, kind, console, str(root), copy, watch)
    if setup.python:
        trace = traces / f"{os.getpid()}-{abs(hash((str(place), setup.studio))) % 10**8}.txt"
        found = _python_launch(root, place, setup, env, trace)
        return _with(found, root, copy, watch, folder)
    if program is None:
        raise NoProgram("No program found. Build one, or name it in the build setup.")
    kind, console = program_kind(program)
    return Launch((str(program),), folder, env, program.stem, kind, console, str(root), copy, watch)


def _with(found: Launch, root: Path, copy: Path | None, watch: bool, folder: Path) -> Launch:
    from dataclasses import replace

    return replace(found, root=str(root), copy=copy, watch=watch, folder=folder)


def _folder(setup: Setup, place: Path, program: Path | None) -> Path:
    """Where it starts: the chosen folder, or the one with the program."""
    if setup.start_in.strip():
        folder = Path(setup.start_in.strip())
        folder = folder if folder.is_absolute() else place / folder
        if not folder.is_dir():
            raise NoProgram(f"Folder not found: {setup.start_in}")
        return folder
    return program.parent if program is not None else place
