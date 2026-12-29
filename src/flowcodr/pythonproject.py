"""Python projects as something that can be built: their steps, and how each one is called."""

from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from .buildlog import Problem, Reader
from .patch import PatchError
from .solution import Mode, Project, Solution

MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "requirements.txt")
ENVIRONMENTS = (".venv", "venv", "env")
TESTS, SYNTAX, LINT, PACKAGE = (Mode(name, "") for name in ("Tests", "Syntax", "Lint", "Package"))
SCRIPTS = ("scripts/build.py", "tools/build.py", "build.py")
MAX_DETAILS = 30
MAX_RESULTS = 64 * 1024 * 1024

# compiles every file in memory with the Python of the project, and writes nothing
_CHECK = """
import os, sys, tokenize, warnings
bad = 0
for folder, folders, files in os.walk("."):
    folders[:] = sorted(f for f in folders if not f.startswith(".") and f not in
        ("node_modules", "__pycache__", "build", "dist")
        and not os.path.isfile(os.path.join(folder, f, "pyvenv.cfg")))
    for name in sorted(files):
        if not name.endswith((".py", ".pyw")):
            continue
        path = os.path.normpath(os.path.join(folder, name))
        try:
            with tokenize.open(path) as stream:
                text = stream.read()
            with warnings.catch_warnings(record=True) as heard:
                warnings.simplefilter("always")
                compile(text, path, "exec", dont_inherit=True)
            for w in heard:
                print(f"{path}:{w.lineno}: warning: {w.message}")
        except (SyntaxError, ValueError) as e:
            bad = 1
            print(f"{path}:{getattr(e, 'lineno', 0) or 1}: error: {getattr(e, 'msg', '') or e}")
sys.exit(bad)
"""


class PythonError(PatchError):
    pass


def is_python(name: str) -> bool:
    return PurePosixPath(name.replace("\\", "/")).name.casefold() in MARKERS


def find(root: Path) -> Path | None:
    """The file that makes a folder a Python project."""
    return next((root / name for name in MARKERS if (root / name).is_file()), None)


def _settings(folder: Path) -> dict:
    try:
        with (folder / "pyproject.toml").open("rb") as stream:
            return tomllib.load(stream)
    except (OSError, ValueError):
        # a damaged file is what the steps are there to report
        return {}


def _has_tests(folder: Path) -> bool:
    if (folder / "pytest.ini").is_file():
        return True
    tool = _settings(folder).get("tool")
    if isinstance(tool, dict) and "pytest" in tool:
        return True
    for place in (folder / "tests", folder / "test", folder):
        try:
            if any(re.fullmatch(r"test_.+\.py|.+_test\.py", f.name) for f in place.iterdir()):
                return True
        except OSError:
            continue
    return False


def read(path: Path) -> Solution:
    folder = path.parent
    if not path.is_file():
        raise PythonError(f"{path.name} does not exist.")
    tool = _settings(folder).get("tool")
    linted = isinstance(tool, dict) and "ruff" in tool
    linted = linted or any((folder / name).is_file() for name in ("ruff.toml", ".ruff.toml"))
    modes = [TESTS] if _has_tests(folder) else []
    modes.append(SYNTAX)
    if linted:
        modes.append(LINT)
    if package_script(folder) is not None:
        modes.append(PACKAGE)
    project = Project(folder.name, path)
    plan = {mode: {project.name: mode} for mode in modes}
    return Solution(path, tuple(modes), (project,), 0, plan)


def package_script(folder: Path) -> Path | None:
    script = next((folder / name for name in SCRIPTS if (folder / name).is_file()), None)
    return script or next(iter(sorted(folder.glob("*.spec"))), None)


# the interpreter


def _program(environment: Path) -> Path | None:
    for name in ("Scripts/python.exe", "bin/python", "python.exe"):
        if (environment / name).is_file():
            return environment / name
    return None


def interpreters(root: Path) -> tuple[Path, ...]:
    """The environments of a repository. Its own tools and packages are only in there."""
    # an environment only for tests often has a longer name, such as .venv-test
    more = sorted(folder for folder in root.glob(".venv?*") if folder.is_dir())
    folders = (*(root / name for name in ENVIRONMENTS), *more)
    return tuple(p for folder in folders if (p := _program(folder)) is not None)


def interpreter(root: Path, chosen: str = "") -> Path:
    if chosen:
        path = Path(chosen)
        path = path if path.is_absolute() else root / path
        program = path if path.is_file() else _program(path)
        if program is None:
            raise PythonError(f"Python not found: {chosen}")
        return program
    found = interpreters(root)
    if found:
        return found[0]
    return own_python()


def own_python() -> Path:
    """The Python this program runs with, for projects without an environment."""
    if getattr(sys, "frozen", False):
        raise PythonError(
            "This repository has no .venv. Create it first, for example with uv sync."
        )
    base = Path(getattr(sys, "_base_executable", "") or sys.executable)
    # without a console the output would be lost
    console = base.with_name(re.sub(r"(?i)^pythonw", "python", base.name))
    return console if console.is_file() else base


def has_module(python: Path, name: str) -> bool | None:
    """Whether a package is in an environment. None for a Python that is none."""
    folder = python.parent.parent
    if not (folder / "pyvenv.cfg").is_file():
        return None
    places = [folder / "Lib/site-packages", *folder.glob("lib/python*/site-packages")]
    return any((place / name).is_dir() or (place / f"{name}.py").is_file() for place in places)


def variables(folder: Path, python: Path) -> dict[str, str]:
    """The files in `folder` go before an installed version of the same project."""
    sources = [p for p in (folder / "src", folder) if p.is_dir()]
    paths = [str(python.parent), os.environ.get("PATH", "")]
    return {
        "PYTHONPATH": os.pathsep.join(map(str, sources)),
        "PATH": os.pathsep.join(p for p in paths if p),
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def command(mode: Mode, folder: Path, python: Path, results: Path, more: list[str]) -> list[str]:
    """The program for a step. `more` goes to the tests."""
    start = [str(python)]
    if mode == SYNTAX:
        return [*start, "-I", "-c", _CHECK]
    if mode == LINT:
        _need(python, "ruff")
        return [*start, "-m", "ruff", "check", "--no-cache", "--output-format=concise", "."]
    if mode == PACKAGE:
        script = package_script(folder)
        if script is None:
            raise PythonError("The build script is gone.")
        if script.suffix == ".py":
            return [*start, str(script)]
        _need(python, "PyInstaller")
        return [*start, "-m", "PyInstaller", "--noconfirm", str(script)]
    if mode != TESTS:
        raise PythonError(f"{mode} is no step of a Python project.")
    _need(python, "pytest")
    return [*start, "-m", "pytest", f"--junitxml={results}", *more]


def _need(python: Path, name: str):
    if has_module(python, name) is False:
        raise PythonError(
            f"{name} is not installed in {python.parent.parent.name}. Update the environment of "
            "the project first, for example with uv sync."
        )


# the output

_PLACE = re.compile(r"^(?P<path>(?:[A-Za-z]:)?[^:\n]+?\.pyw?):(?P<line>\d+)(?::(?P<column>\d+))?:")
_FOUND = re.compile(_PLACE.pattern + r"\s*(?P<text>.+)$")
_PERCENT = re.compile(r"\[\s*(\d+)%\]\s*$")


class PythonReader(Reader):
    """The output of pytest, ruff and the check of the syntax."""

    mode: Mode = TESTS

    def _understand(self, line: str, text: str):
        if self.mode == TESTS:
            percent = _PERCENT.search(text)
            if percent:
                name = re.match(r"\S+\.py", text)
                self.file = f"{name[0]}  {percent[1]}%" if name else f"{percent[1]}%"
            return
        found = _FOUND.match(text) if self.mode in (SYNTAX, LINT) and len(text) < 8000 else None
        if not found:
            return
        kind, body = "error", found["text"]
        for name in ("error", "warning"):
            if body.startswith(f"{name}: "):
                kind, body = name, body[len(name) + 2 :]
        rule = re.match(r"([A-Z]+\d+)\s+(?:\[\*\]\s+)?(.+)", body)
        code, body = (rule[1], rule[2]) if rule else ("", body)
        if len(self.problems) < 1000:
            line_number, column = int(found["line"]), int(found["column"] or 0)
            self.problems.append(Problem(kind, body, code, found["path"], line_number, column))


def failures(results: Path) -> list[Problem]:
    """The tests that failed, from the report pytest writes."""
    try:
        if results.stat().st_size > MAX_RESULTS:
            return []
        root = ElementTree.parse(results).getroot()
    except (OSError, ElementTree.ParseError):
        return []
    found = []
    for case in root.iter("testcase"):
        for part in case:
            if part.tag not in ("failure", "error"):
                continue
            lines = [row.rstrip() for row in (part.text or "").splitlines()]
            places = [match for row in lines if (match := _PLACE.match(row))]
            # the last line of the project itself, and not one of a library
            own = [m for m in places if "site-packages" not in m["path"]]
            places = own or places
            message = (part.get("message") or "").strip().splitlines()
            text = message[0] if message else part.tag
            if text == "collection failure":
                # the file could not even be loaded, and the last line says why
                reasons = [row[1:].strip() for row in lines if row.startswith("E ")]
                text = reasons[-1] if reasons else "could not be loaded"
            found.append(
                Problem(
                    "error",
                    f"{case.get('name') or 'pytest'}: {text}"[:500],
                    path=places[-1]["path"] if places else "",
                    line=int(places[-1]["line"]) if places else 0,
                    source=case.get("classname") or "pytest",
                    details=tuple(row for row in lines if row.strip())[-MAX_DETAILS:],
                )
            )
    return found
