"""Projects for .NET: what their solutions can do, how the `dotnet` program is called for it, and
what its tests say. Only reads, and starts nothing."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from .buildlog import Problem, Reader
from .csproj import SharpProject, shared_by
from .patch import PatchError
from .solution import MANAGED, STEP, Mode, Project, Solution
from .toolchain import ToolError

TESTS, FORMAT, PUBLISH = "Tests", "Format", "Publish"
# what stands for the .NET SDK where a Visual Studio could be chosen
CHOSEN = "dotnet"
MAX_RESULTS = 64 * 1024 * 1024
MAX_DETAILS = 30
MAX_FAILURES = 500


@dataclass(frozen=True)
class Sdk:
    """The `dotnet` program and the versions of the SDK that it finds."""

    program: Path
    versions: tuple[str, ...]

    @property
    def name(self) -> str:
        return f".NET SDK {self.versions[-1]}" if self.versions else ".NET SDK"


def _numbers(version: str) -> tuple:
    head, _, more = version.partition("-")
    # a preview goes before the version it is for
    return tuple(int(part) if part.isdigit() else 0 for part in head.split(".")), not more, more


def _programs() -> Iterator[Path]:
    name = "dotnet.exe" if sys.platform == "win32" else "dotnet"
    for variable in ("DOTNET_ROOT", "ProgramW6432", "ProgramFiles"):
        if folder := os.environ.get(variable):
            yield (
                Path(folder) / name if variable == "DOTNET_ROOT" else Path(folder) / "dotnet" / name
            )
    if found := shutil.which("dotnet"):
        yield Path(found)


def find() -> Sdk | None:
    """The SDK of this computer. A `dotnet` that can only run programs does not count."""
    for program in dict.fromkeys(_programs()):
        if not program.is_file():
            continue
        folder = Path(os.path.realpath(program)).parent / "sdk"
        try:
            versions = [f.name for f in folder.iterdir() if (f / "dotnet.dll").is_file()]
        except OSError:
            continue
        if versions:
            return Sdk(program, tuple(sorted(versions, key=_numbers)))
    return None


# solutions


def _file(path: Path) -> SharpProject | None:
    try:
        return _read(path, tuple(file.stat().st_mtime_ns for file in (path, *shared_by(path))))
    except (PatchError, OSError):
        return None


@lru_cache(maxsize=512)
def _read(path: Path, _when: tuple[int, ...]) -> SharpProject:
    return SharpProject.read(path)


def facts_of(project: Project) -> SharpProject | None:
    """The project file, read again only after it changed."""
    return _file(project.path) if project.managed else None


def is_modern(solution: Solution) -> bool:
    """Whether the .NET SDK can build everything in it, without a Visual Studio."""
    files = [facts_of(project) for project in solution.projects]
    return bool(files) and all(file is not None and file.modern for file in files)


def configurations(solution: Solution) -> list[str]:
    return list(dict.fromkeys(mode.configuration for mode in solution.modes if mode.builds))


def with_steps(solution: Solution) -> Solution:
    """What else a solution with .NET projects can do: its tests, a check of the style, and a
    package. Each one appears only where there is something for it."""
    files = {p: file for p in solution.projects if (file := facts_of(p)) is not None}
    if not files:
        return solution
    names = configurations(solution)
    order = sorted(names, key=lambda name: (name.casefold() != "debug", name.casefold()))
    steps: list[tuple[Mode, list[Project]]] = []
    tests = [project for project, file in files.items() if file.is_test]
    if tests:
        steps += [(Mode(TESTS, f"{STEP}{name}"), tests) for name in order[:4]]
    modern = [project for project, file in files.items() if file.modern]
    if modern:
        steps.append((Mode(FORMAT, STEP), modern))
    programs = [p for p, file in files.items() if file.modern and file.is_program]
    release = next((name for name in names if name.casefold() == "release"), "")
    if programs and release:
        steps.append((Mode(PUBLISH, f"{STEP}{release}"), programs))
    known = set(solution.modes)
    steps = [(mode, chosen) for mode, chosen in steps if mode not in known]
    plan = dict(solution.plan)
    for mode, chosen in steps:
        plan[mode] = {project.guid or project.name: mode for project in chosen}
    return replace(solution, modes=(*solution.modes, *(mode for mode, _ in steps)), plan=plan)


def own_runner(folder: Path) -> bool:
    """Whether the tests of a folder run without VSTest, which changes the command for them."""
    for place in (folder, *folder.parents):
        file = place / "global.json"
        try:
            data = json.loads(re.sub(r"(?m)^\s*//.*$", "", file.read_text(encoding="utf-8-sig")))
        except OSError:
            continue
        except ValueError:
            return False
        test = data.get("test") if isinstance(data, dict) else None
        runner = test.get("runner") if isinstance(test, dict) else ""
        return runner == "Microsoft.Testing.Platform"
    return False


# commands

# nothing that goes on after the build
_QUIET = ("-nologo", "-v:minimal", "-nr:false")
_PLAIN = "-clp:NoSummary;ForceNoAlign;DisableConsoleColor"


def variables() -> dict[str, str]:
    """For every program of the SDK: no questions, no reports about its use, plain output."""
    return {
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false",
        "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH": "false",
        # a server of its own would go on after the build
        "DOTNET_CLI_USE_MSBUILD_SERVER": "0",
        "DOTNET_SYSTEM_CONSOLE_ALLOW_ANSI_COLOR_REDIRECTION": "0",
        "TESTINGPLATFORM_TELEMETRY_OPTOUT": "1",
    }


def compiler_server() -> str:
    """The compiler starts once for all projects of a build, which takes half of the time. It has
    a name of its own, so it belongs to this build and ends with its container."""
    if sys.platform == "win32":
        return f"-p:SharedCompilationId=flowcodr-{uuid.uuid4().hex[:12]}"
    # it would leave the container of other systems
    return "-p:UseSharedCompilation=false"


def _platform(mode: Mode) -> list[str]:
    name = mode.platform.replace(" ", "")
    return [] if name.casefold() == "anycpu" else [f"-p:Platform={mode.platform}"]


# what only the program for tests knows, and whether something follows
_FOR_TESTS = {
    "--filter": True,
    "--collect": True,
    "--settings": True,
    "-s": True,
    "--logger": True,
    "-l": True,
    "--blame": False,
    "--blame-crash": False,
    "--blame-hang": False,
    "--blame-hang-timeout": True,
    "--list-tests": False,
    "--test-adapter-path": True,
}


def for_builds(options: list[str]) -> list[str]:
    """The options that a build understands as well. The others are for the tests."""
    kept, skip = [], False
    for part in options:
        if skip:
            skip = False
            continue
        if part == "--":
            break
        name, equals, _ = part.partition("=")
        if name in _FOR_TESTS:
            skip = _FOR_TESTS[name] and not equals
            continue
        kept.append(part)
    return kept


def build_command(
    sdk: Sdk, solution: Solution, mode: Mode, action: str, jobs: int, log: Path | None
) -> list[str]:
    verb = "clean" if action == "Clean" else "build"
    command = [str(sdk.program), verb, str(solution.path), "-c", mode.configuration]
    command += [*_platform(mode), *_QUIET, compiler_server(), _PLAIN, f"-m:{jobs}"]
    if action == "Rebuild":
        command.append("--no-incremental")
    if log is not None:
        command.append(f"-flp:LogFile={log};Verbosity=normal;Encoding=UTF-8")
    return command


def step_command(
    sdk: Sdk, solution: Solution, mode: Mode, results: Path, jobs: int, more: list[str]
) -> list[str]:
    """The program for the tests, the style or a package. `more` goes to the tests."""
    place, name = str(solution.path), mode.platform.removeprefix(STEP)
    if mode.configuration == FORMAT:
        return [str(sdk.program), "format", place, "--verify-no-changes", "--verbosity", "minimal"]
    if mode.configuration == PUBLISH:
        projects = [project for project, _ in solution.built(mode)]
        if len(projects) == 1:
            place = str(projects[0].path)
        command = [str(sdk.program), "publish", place, "-c", name, *_QUIET, _PLAIN]
        return [*command, compiler_server(), f"-m:{jobs}"]
    if own_runner(solution.path.parent):
        kind = "--project" if solution.path.suffix.casefold() in MANAGED else "--solution"
        command = [str(sdk.program), "test", kind, place, "-c", name]
        return [*command, "--results-directory", str(results), "--no-ansi", *more]
    command = [str(sdk.program), "test", place, "-c", name, *_QUIET, compiler_server()]
    command.append(f"-m:{jobs}")
    command += ["--logger", "trx", "--logger", "console;verbosity=normal"]
    return [*command, "--results-directory", str(results), *more]


def vstest_in(folder: Path) -> Path:
    """The program of a Visual Studio that runs the tests of older projects."""
    for part in ("CommonExtensions/Microsoft/TestWindow", "Extensions/TestPlatform"):
        program = folder / "Common7/IDE" / part / "vstest.console.exe"
        if program.is_file():
            return program
    raise ToolError(
        "This Visual Studio cannot run tests. Add the testing tools with its installer."
    )


# what the programs say

# ` in C:\\place\\File.cs:line 12`, in every language of .NET, and `File.cs:12` of the newer runner
PLACE = re.compile(
    r"\s(?P<path>(?:[A-Za-z]:[\\/]|/|\\\\)[^:\n]+\.\w+):(?:\w+\s)?(?P<line>\d+)\.?\s*$"
)
_RESULT = re.compile(
    r"^\s{1,4}(?P<state>Passed|Failed|Skipped)\s+(?P<name>\S.*?)(?:\s+\[[^\]]+\])?\s*$"
)
_FAILED = re.compile(r"^failed\s+(?P<name>\S.*?)(?:\s+\([\d.,hms\s]+\))?\s*$")
_ENDS = re.compile(r"^(?:passed|failed|skipped|Test run summary|\S+ \(\S+\) (?:passed|failed))\b")
_MADE = re.compile(r"^(?P<project>[^\\/:*?\"<>|>]+?) -> (?P<path>.+)$")


class DotnetReader(Reader):
    """The output of `dotnet`. The messages of the compilers look as everywhere else."""

    mode: Mode | None = None

    def __init__(self, *arguments, **named):
        super().__init__(*arguments, **named)
        self.passed = self.failed = 0
        # a test that failed without a file for the results, with the lines about it
        self.told: list[tuple[str, list[str]]] = []
        self._telling = False

    def _understand(self, line: str, text: str):
        if self.mode is not None and self.mode.configuration == TESTS:
            result = _RESULT.match(line)
            if result:
                self._count(result["state"] == "Passed", result["state"] == "Failed")
                self.file, self.phase = f"{self.passed + self.failed:,} tests", "Running"
                return
            if self._listen(line, text):
                return
        made = _MADE.match(text)
        if made and not made["path"].startswith(">"):
            self._open = False
            self.outputs.append(made["path"].strip())
            self.file, self.phase = made["project"], "Building"
            return
        super()._understand(line, text)

    def _count(self, passed: bool, failed: bool):
        self.passed += passed
        self.failed += failed

    def _listen(self, line: str, text: str) -> bool:
        """The newer runner names a failed test and says below it what happened."""
        found = _FAILED.match(line)
        if found and len(self.told) < MAX_FAILURES:
            self._count(False, True)
            self.told.append((found["name"], []))
            self._telling = True
            return True
        if self._telling:
            if line[:2].isspace():
                lines = self.told[-1][1]
                if len(lines) < MAX_DETAILS:
                    lines.append(line.strip())
                return True
            if _ENDS.match(text) or text:
                self._telling = False
        return False


def failures(results: Path) -> list[Problem]:
    """The tests that failed, from the files that the runner wrote."""
    found: list[Problem] = []
    for file in sorted(results.rglob("*.trx")) if results.is_dir() else ():
        try:
            if file.stat().st_size <= MAX_RESULTS:
                found += _failures_in(ElementTree.parse(file).getroot())
        except (OSError, ElementTree.ParseError):
            continue
    return found[:MAX_FAILURES]


def _failures_in(root) -> list[Problem]:
    kind = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
    found = []
    for result in root.iter(f"{kind}UnitTestResult"):
        if result.get("outcome") not in ("Failed", "Error", "Timeout", "Aborted"):
            continue
        info = result.find(f"{kind}Output/{kind}ErrorInfo")
        message = (info.findtext(f"{kind}Message") or "" if info is not None else "").strip()
        trace = (info.findtext(f"{kind}StackTrace") or "" if info is not None else "").rstrip()
        rows = [*message.splitlines()[1:], *trace.splitlines()]
        name = result.get("testName") or "Test"
        found.append(_failure(name, (message.splitlines() or ["failed"])[0], rows))
    for note in root.iter(f"{kind}RunInfo"):
        # the run itself broke, so there is no test to name
        text = (note.findtext(f"{kind}Text") or "").strip()
        if note.get("outcome") == "Error" and text:
            rows = text.splitlines()
            found.append(
                Problem("error", rows[0][:500], source="Tests", details=tuple(rows[1:MAX_DETAILS]))
            )
    return found


def _failure(name: str, text: str, rows: list[str]) -> Problem:
    """A test that failed, at the last line of the project that took part in it."""
    places = [match for row in rows if (match := PLACE.search(f" {row}"))]
    first = next((m for m in places if not m["path"].startswith("/_/")), None)
    short = name.rsplit(".", 1)[-1] if "(" not in name else name.split("(")[0].rsplit(".", 1)[-1]
    return Problem(
        "error",
        f"{short}: {text}"[:500],
        path=first["path"].strip() if first else "",
        line=int(first["line"]) if first else 0,
        source=name,
        details=tuple(row.strip() for row in rows if row.strip())[:MAX_DETAILS],
    )


def told_failures(reader: DotnetReader) -> list[Problem]:
    """The same from the output, for runners that write no file."""
    return [_failure(name, (rows or ["failed"])[0], rows[1:]) for name, rows in reader.told]
