"""Compiles Visual Studio projects: what to build, how to call MSBuild, and what came out."""

from __future__ import annotations

import json
import locale
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path

from . import buildlog, cancel, dotnet, guard, hazards, pythonproject, testcopy
from .baseline import Baseline, Cause, Seen
from .buildlog import Problem, Reader
from .buildmodel import NO_PROJECT, TRY, Options, Order, Report, Setup, State
from .commits import head_of
from .dotnet import DotnetReader, Sdk
from .pastcopy import PastCopy
from .patch import PatchError
from .solution import STEP, Mode, Solution, find, is_own, read, suggested
from .toolchain import Studio, ToolError, choose, installed
from .util import atomic_write
from .vcxproj import ProjectFile

KEPT_REPORTS = 15
MAX_LOG = 64 * guard.MB
# the commands after a build of projects for .NET
NO_EVENT = ("-p:PostBuildEvent=",)
LEAST_SPACE = guard.GB
WATCH = 0.25
# this many looks in a row with too little memory end a build
PATIENCE = 3
# what pytest ends with when it found none
NO_TESTS = 5
# these belong to the Python this program runs with
_OWN_PYTHON = {"PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"}


# what tells CMake with its generators, Cargo and NumPy how many compilers may run at once
PARALLEL = ("CMAKE_BUILD_PARALLEL_LEVEL", "CARGO_BUILD_JOBS", "NPY_NUM_BUILD_JOBS")


class BuildError(PatchError):
    pass


# choosing


def proposed(root: Path) -> Setup:
    """The setup for a repository that was not configured yet. Empty without anything to build.

    Solutions of examples and libraries do not count. They can still be chosen."""
    marker = pythonproject.find(root)
    own = [path for path in find(root) if is_own(root, path)]
    for path in (*own, *([marker] if marker else ())):
        try:
            solution = open_solution(path)
        except PatchError as exc:
            logging.getLogger("flowcodr").info("Solution: %s", exc)
            continue
        if path == marker or solution.native or solution.managed:
            return _first_setup(root, path, solution)
    return Setup()


def _first_setup(root: Path, path: Path, solution: Solution) -> Setup:
    name = path.relative_to(root).as_posix()
    if pythonproject.is_python(name):
        return Setup(name, (solution.modes[0].key,))
    release = (suggested(solution).key,)
    if not solution.native:
        # the tests of a patch say more than a build, and build everything as well
        tests = next(
            (m.key for m in solution.modes if m.configuration == dotnet.TESTS and m.step), ""
        )
        return Setup(name, release, test_modes=(tests,) if tests else release, later_modes=release)
    # the steps around a patch keep the release build when the button gets another one
    return Setup(name, release, test_modes=release, later_modes=release)


def setup_for(root: Path, name: str, before: Setup) -> Setup:
    """The setup after another solution was chosen. What is about the old one starts again."""
    path = root / name
    if name == NO_PROJECT:
        keys = tuple(mode.key for mode in before.own_modes())
        return replace(Setup(name, keys[:1]), commands=before.commands)
    try:
        fresh = _first_setup(root, path, open_solution(path))
    except PatchError as exc:
        logging.getLogger("flowcodr").info("Solution: %s", exc)
        fresh = Setup(name)
    return replace(
        fresh,
        test=before.test,
        later=before.later,
        quick_test=before.quick_test,
        quick_later=before.quick_later,
        commands=before.commands,
        crashes=before.crashes,
    )


def solutions(root: Path) -> list[str]:
    """Everything that can be built in a repository, the most likely first."""
    names = [path.relative_to(root).as_posix() for path in find(root)]
    marker = pythonproject.find(root)
    return [*names, *([marker.name] if marker else [])]


def open_solution(path: Path, setup: Setup | None = None) -> Solution:
    """What can be built and started, with the commands of the user at the end."""
    if path.is_dir():
        solution = Solution(path, (), ())
    elif pythonproject.is_python(path.name):
        solution = pythonproject.read(path)
    else:
        solution = dotnet.with_steps(read(path))
    own = setup.own_modes() if setup is not None else ()
    if not own:
        return solution
    plan = solution.plan | {mode: {NO_PROJECT: mode} for mode in own}
    return replace(solution, modes=(*solution.modes, *own), plan=plan)


def folder_of(solution: Solution) -> Path:
    return solution.path if solution.path.is_dir() else solution.path.parent


def uses_dotnet(setup: Setup, solution: Solution) -> bool:
    """Whether the .NET SDK builds a solution, and not a Visual Studio."""
    if setup.studio == dotnet.CHOSEN:
        return True
    if setup.studio or not dotnet.is_modern(solution):
        return False
    # with neither of the two, the smaller one is what is missing
    return dotnet.find() is not None or not installed()


def studio_for(solution: Solution, modes, setup: Setup, options: Options) -> tuple[Studio, str]:
    """The Visual Studio for a build, and a remark about something it lacks."""
    studios = installed()
    if options.msbuild:
        from .toolchain import from_program

        studios = (*studios, from_program(options.msbuild))
    needed = {setup.toolset} if setup.toolset else needed_toolsets(solution, modes)
    return choose(studios, needed, solution.major, setup.studio)


def for_action(solution: Solution, modes: list[Mode], action: str) -> list[Mode]:
    """Tests have nothing to clean and nothing to build again, but what they test has."""
    if action == "Build":
        return modes
    if action == TRY:
        # one build is enough to start a program, and nobody waits for its tests
        built = [] if pythonproject.is_python(solution.path.name) else modes
        return for_action(solution, built, "Clean")[:1]
    found: list[Mode] = []
    for mode in modes:
        name = mode.platform.removeprefix(STEP) if mode.step else ""
        built = (m for m in solution.modes if m.builds and m.configuration == name)
        found += [mode] if mode.builds else [m for m in (next(built, None),) if m]
        if action != "Clean" and not mode.builds:
            found.append(mode)
    return list(dict.fromkeys(found))


def can_build(root: Path, setup: Setup) -> bool:
    """Whether this computer has what a setup needs. Reads the solution, so for a job."""
    if setup.python or setup.solution in ("", NO_PROJECT):
        return bool(setup.solution)
    try:
        solution = open_solution(root / setup.solution)
    except PatchError:
        return False
    if solution.managed and uses_dotnet(setup, solution):
        return dotnet.find() is not None
    return bool(installed())


def needed_toolsets(solution: Solution, modes) -> set[str]:
    needed: set[str] = set()
    for mode in modes:
        for project, chosen in solution.built(mode):
            if project.native:
                try:
                    needed |= ProjectFile.read(project.path).toolsets([chosen])
                except PatchError as exc:
                    logging.getLogger("flowcodr").info("Toolset: %s", exc)
    return needed


# running


def _registry_variables() -> dict[str, str]:
    """Variables that were set after this program or Explorer started."""
    if sys.platform != "win32":
        return {}
    import winreg

    found: dict[str, str] = {}
    for root, name in (
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(root, name) as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    title, value, kind = winreg.EnumValue(key, index)
                    if isinstance(value, str) and title:
                        expand = kind == winreg.REG_EXPAND_SZ
                        found[title] = winreg.ExpandEnvironmentStrings(value) if expand else value
        except OSError:
            continue
    return found


def environment(options: Options, more: dict[str, str] | None = None) -> dict[str, str]:
    """For everything that builds."""
    env = _usual_environment()
    env.update(
        # messages in English when the language is installed, because Claude reads them
        VSLANG="1033",
        DOTNET_CLI_UI_LANGUAGE="en",
        MSBUILDTERMINALLOGGER="off",
        MSBUILDDISABLENODEREUSE="1",
        # its own server for debug files, so ending the build never disturbs Visual Studio
        _MSPDBSRV_ENDPOINT_=uuid.uuid4().hex,
        GIT_OPTIONAL_LOCKS="0",
        **(more or {}),
    )
    return _with_variables(env, options)


def program_environment(options: Options) -> dict[str, str]:
    """For a program of the user, which sees nothing of the builds."""
    return _with_variables(_usual_environment(), options)


def _usual_environment() -> dict[str, str]:
    env = dict(os.environ)
    have = {name.casefold() for name in env}
    for name, value in _registry_variables().items():
        if name.casefold() not in have:
            env[name] = value
    # some computers define these, and MSBuild would take them for its own
    for name in list(env):
        if name.casefold() in ("platform", "configuration", "qt_plugin_path", "qt_qpa_platform"):
            del env[name]
    return env


def _with_variables(env: dict[str, str], options: Options) -> dict[str, str]:
    for name, sign, value in (entry.partition("=") for entry in options.variables):
        if sign and name.strip():
            for old in [key for key in env if key.casefold() == name.strip().casefold()]:
                del env[old]
            env[name.strip()] = value.strip()
    return env


def _escaped(text: str) -> str:
    """MSBuild splits and expands these characters in values."""
    for sign in "%;$@'*?":
        text = text.replace(sign, f"%{ord(sign):02X}")
    return text


def command_for(
    order: Order, solution: Solution, mode: Mode, studio: Studio, jobs: int, log: Path | None
) -> list[str]:
    projects = max(1, len(solution.built(mode)))
    side_by_side = min(projects, jobs, 4)
    # more than two projects at once would multiply the compilers
    each = jobs if projects <= 2 else max(1, min(jobs, jobs // side_by_side + 1))
    command = [
        str(studio.msbuild),
        str(solution.path),
        f"-t:{'Build' if order.action == TRY else order.action}",
        f"-p:Configuration={_escaped(mode.configuration)}",
        f"-p:Platform={_escaped(mode.platform)}",
        f"-m:{side_by_side}",
        f"-p:CL_MPCount={each}",
        "-p:PreferredUILang=en-US",
        "-nr:false",
        "-nologo",
        "-v:minimal",
        "-clp:NoSummary;ForceNoAlign;DisableConsoleColor",
    ]
    if solution.managed and order.action != "Clean":
        # the packages of NuGet, in the newer and in the older form
        command += ["-restore", "-p:RestorePackagesConfig=true", dotnet.compiler_server()]
    if order.setup.toolset:
        command.append(f"-p:PlatformToolset={_escaped(order.setup.toolset)}")
    if order.test:
        # a test must not copy its result anywhere
        command += ["-p:PostBuildEventUseInBuild=false", *(NO_EVENT if solution.managed else ())]
    if not solution.path.suffix.casefold().startswith(".sln"):
        command.append(f"-p:SolutionDir={_escaped(str(solution.path.parent))}{os.sep}")
    if log is not None:
        command.append(f"-flp:LogFile={_escaped(str(log))};Verbosity=normal;Encoding=UTF-8")
    if order.setup.arguments.strip():
        from .desktop import split_command

        command += split_command(order.setup.arguments)
    return command


@dataclass
class _Run:
    code: int
    reason: str = ""
    peak: int = 0


def _console_encoding() -> str:
    if sys.platform != "win32":
        return "utf-8"
    import ctypes

    return f"cp{ctypes.windll.kernel32.GetOEMCP()}"


class Builder:
    """One order from start to end. Tells what happens with `say` and `show`, both of which
    are called in the thread of the build."""

    def __init__(
        self,
        order: Order,
        git=None,
        say: Callable[[str], None] = lambda line: None,
        show: Callable[[State], None] = lambda state: None,
    ):
        self.order, self.git = order, git
        self.say, self.show = say, show
        self.state = State(steps=len(order.modes))
        self.reader = Reader()
        self.allowed = guard.Allowance(0, 1, 0)
        self.peak = self._most = 0
        self.copy: Path | None = None
        # the configurations that were built, also the one that failed
        self.done: list[str] = []
        self._full = b""
        self._decode = buildlog.decoder(_console_encoding())

    def _update(self, **changes):
        self.state = replace(self.state, **changes)
        self.show(self.state)

    def run(self) -> Report:
        order = self.order
        started = time.time()
        clock = time.monotonic()
        report = Report(
            str(order.root),
            order.solution.relative_to(order.root).as_posix(),
            list(order.modes),
            order.action,
            order.test,
            order.title,
            started,
            head=head_of(order.root),
        )
        try:
            self._build(report)
        except cancel.Cancelled:
            report.ok, report.stopped = False, "cancelled"
        except (ValueError, OSError) as exc:
            report.ok = False
            self.reader.problems.append(Problem("error", str(exc), source="FlowCodr"))
        report.seconds = time.monotonic() - clock
        report.problems = self._compared(report, [self._real(p) for p in self.reader.problems])
        report.lines = [self._back(line) for line in self.reader.lines]
        report.outputs = [self._back(path) for path in self.reader.outputs]
        report.compiled = self.reader.compiled
        report.peak, report.limit = self.peak, self.allowed.memory
        report.jobs = self.allowed.jobs
        self._keep(report)
        return report

    def _back(self, text: str) -> str:
        return testcopy.back(text, self.copy, self.order.root) if self.copy else text

    def _real(self, problem: Problem) -> Problem:
        if self.copy is None:
            return problem
        return replace(
            problem,
            path=self._back(problem.path),
            text=self._back(problem.text),
            project=self._back(problem.project),
            details=tuple(self._back(line) for line in problem.details),
        )

    def _compared(self, report: Report, problems: list[Problem]) -> list[Problem]:
        """Which warnings are new. A problem with that never costs the result of a build."""
        order = self.order
        if order.logs is None or order.action == "Clean" or report.stopped == "cancelled":
            return problems
        folder = reports_folder(order.logs, order.root)
        try:
            known = Baseline.load(folder)
            head, modes = report.head if not order.test else "", self.done
            seen = self._seen(report)
            cause = Cause.of(order.cause) if order.cause is not None else None
            result = known.compare(problems, order.root, modes, seen, cause, head, order.test)
            known.save(folder)
            return result
        except (OSError, ValueError) as exc:
            logging.getLogger("flowcodr").warning("Known warnings: %s", exc)
            return problems

    def _seen(self, report: Report) -> Seen:
        """What was compiled, which is less than what was built."""
        reader = self.reader
        parts = {name.casefold() for name in reader.sources}
        for output in map(Path, reader.outputs):
            try:
                if output.suffix.casefold() in (".dll", ".exe"):
                    if output.stat().st_mtime >= report.started - 2:
                        parts.add(f"project:{output.stem.casefold()}")
            except OSError:
                continue
        whole = len(reader.known) > 0 and len(reader.sources) >= 0.95 * len(reader.known)
        # these always look at everything again
        again = report.python or all(Mode.parse(key).command for key in self.done)
        full = report.ok and (self.order.action == "Rebuild" or whole or again)
        return Seen(frozenset(parts), full)

    def _build(self, report: Report):
        order = self.order
        solution = open_solution(order.solution, order.setup)
        modes = []
        for key in order.modes:
            mode = solution.find_mode(key)
            if mode is None:
                raise BuildError(f"{Mode.parse(key)} is not in {order.solution.name} any more.")
            modes.append(mode)
        modes = for_action(solution, modes, order.action)
        # a program in Python, or one that only a command makes, needs no build before it starts
        if not modes and order.action != TRY:
            raise BuildError("No configuration chosen.")
        # a command of the user needs no compiler
        works = any(not mode.command for mode in modes)
        studio = self._program(report, solution, modes) if works else None
        memory = guard.memory()
        self.allowed = guard.allowance(memory, order.options.share, order.options.jobs)
        if not guard.is_enough(self.allowed):
            raise BuildError(
                f"Only {guard.amount(memory.free)} of memory is free. Close some programs first."
            )
        if order.test:
            self._update(phase="Copying")
            self.copy = self._make_copy()
            solution = open_solution(
                self.copy / order.solution.relative_to(order.root), order.setup
            )
            modes = [solution.find_mode(mode.key) or mode for mode in modes]
        free = shutil.disk_usage(folder_of(solution)).free
        if free < LEAST_SPACE and order.action != "Clean":
            raise BuildError(f"Only {guard.amount(free)} left on the drive.")
        env = self._prepare(solution, studio)
        for step, mode in enumerate(modes, 1):
            self._update(phase="Building", mode=str(mode), step=step, limit=self.allowed.memory)
            if mode.command:
                fine = self._own(mode, env)
            elif mode.step:
                fine = self._step(report, solution, mode, studio, env)
            else:
                fine = self._mode(report, solution, mode, studio, env)
            self.done.append(mode.key)
            if not fine:
                report.failed_mode = str(mode)
                return
        report.ok = True

    def _make_copy(self) -> Path:
        order = self.order
        if order.commit:
            return PastCopy(self.git, order.copies, order.root).checkout(order.commit)
        mirror = testcopy.Mirror(self.git, order.copies, order.root)
        mirror.refresh(order.patched)
        return mirror.folder

    def _program(self, report: Report, solution: Solution, modes) -> Studio:
        """What builds the solution."""
        studio, lacking = studio_for(solution, modes, self.order.setup, self.order.options)
        if lacking:
            raise ToolError(
                f"{lacking}. Add it with the Visual Studio Installer, or choose another toolset "
                "in the build setup."
            )
        report.studio = f"{studio.name} ({studio.version})"
        return studio

    def _prepare(self, solution: Solution, studio) -> dict[str, str]:
        """The variables for every program of the build."""
        self._learn_names(solution)
        more = dotnet.variables() if solution.managed else {}
        return environment(self.order.options, more)

    def _learn_names(self, solution: Solution):
        """The names of all source files, to tell them from other lines."""
        names: set[str] = set()
        for project in solution.projects:
            if not project.native:
                return
            try:
                sources = ProjectFile.read(project.path).sources()
            except PatchError:
                return
            if any("*" in s or "$(" in s for s in sources):
                return
            names |= {re.split(r"[\\/]", s)[-1].casefold() for s in sources}
        self.reader.known = frozenset(names)

    def _mode(self, report: Report, solution, mode: Mode, studio: Studio, env) -> bool:
        order = self.order
        jobs = self.allowed.jobs
        before, known = len(self.reader.outputs), len(self.reader.problems)
        while True:
            log = self._log_part()
            command = self._command(order, solution, mode, studio, jobs, log)
            self._line(f"> {order.action} {mode} in {solution.path.name} with {studio.name}")
            self._update(jobs=jobs, phase="Building")
            run = self._start(command, folder_of(solution), env)
            self._collect_log(log)
            if not self._was_too_much(run):
                break
            if jobs == 1:
                report.stopped = "memory"
                self._blame()
                return False
            # with one compiler at a time the file named last is the one that needs too much.
            # what is done already stays done, also for a rebuild
            self._line("> Memory limit reached, going on with one file at a time")
            report.slowed, jobs = True, 1
            order = replace(order, action="Build")
            self.reader.forget_errors(known)
        if run.code:
            if not self.reader.errors:
                self._say_end(self.NAME, run.code)
            return False
        if order.action == "Clean" or order.test:
            return True
        if len(self.reader.outputs) == before and (last := self._last_output(solution, mode)):
            # nothing was compiled, so nothing was named
            self.reader.outputs.append(last)
        return self._afterwards(solution, mode, env, self.reader.outputs[before:])

    def _was_too_much(self, run: _Run) -> bool:
        """Whether a program ended because of the memory. One that got no more of it may fail with
        any message, and its own words alone only count when it really had a lot."""
        if run.reason == "memory":
            return True
        limit = self.allowed.memory
        return bool(run.code) and (
            run.peak >= limit * 0.97
            or self.reader.ran_out_of_memory()
            or (run.peak >= limit * 0.5 and buildlog.says_memory(self.reader.lines[-60:]))
        )

    NAME = "MSBuild"

    def _command(self, order: Order, solution, mode: Mode, studio, jobs: int, log) -> list[str]:
        return command_for(order, solution, mode, studio, jobs, log)

    def _say_end(self, name: str, code: int):
        """A program that failed without a word about the reason. Its last lines may have it."""
        last = [line for line in self.reader.lines if line.strip()][-20:]
        text = f"{name} ended with code {code}."
        self.reader.problems.append(Problem("error", text, source=name, details=tuple(last)))

    def _step(self, report: Report, solution, mode: Mode, studio, env) -> bool:
        """The tests and other steps of .NET projects."""
        projects = [dotnet.facts_of(project) for project, _ in solution.built(mode)]
        sdk = studio if isinstance(studio, Sdk) else dotnet.find()
        if sdk is not None and all(file is not None and file.modern for file in projects):
            return self._dotnet_step(report, solution, mode, sdk, env)
        if mode.configuration != dotnet.TESTS:
            raise ToolError(f"{mode} needs the .NET SDK.")
        return self._older_tests(report, solution, mode, studio, env)

    def _dotnet_step(self, report: Report, solution, mode: Mode, sdk: Sdk, env) -> bool:
        from .desktop import split_command

        reader = self.reader
        before, known = reader.errors, len(reader.problems)
        testing = mode.configuration == dotnet.TESTS
        more = split_command(self.order.setup.arguments) if self.order.setup.arguments else []
        more = [*(NO_EVENT if self.order.test else ()), *more]
        with tempfile.TemporaryDirectory(prefix="flowcodr-", ignore_cleanup_errors=True) as place:
            results = Path(place)
            jobs = self.allowed.jobs
            command = dotnet.step_command(
                sdk, solution, mode, results, jobs, more if testing else []
            )
            self._line(f"> {mode} in {solution.path.name} with {sdk.name}")
            self._update(jobs=jobs, phase="Running")
            reader.mode = mode
            run = self._start(command, folder_of(solution), env)
            reader.mode = None
            if testing:
                reader.problems += dotnet.failures(results) or dotnet.told_failures(reader)
                reader.told = []
        if self._was_too_much(run):
            report.stopped = "memory"
            text = f"{mode} need more than {self.allowed.text} of memory"
            reader.problems.append(Problem("error", text, source="Build guard"))
            return False
        if run.code:
            if reader.errors == before:
                self._say_end(str(mode), run.code)
            return False
        if reader.errors > before:
            return False
        if testing and not (reader.passed + reader.failed or len(reader.problems) > known):
            # it ends without an error when it finds none
            reader.problems.append(Problem("warning", "No tests found.", source=str(mode)))
        return self.order.test or self._run_program(mode, env, "")

    def _older_tests(self, report: Report, solution, mode: Mode, studio, env) -> bool:
        """Tests of the .NET Framework: built first, then run by the program of Visual Studio."""
        name = mode.platform.removeprefix("@")
        chosen = [m for m in solution.modes if m.builds and m.configuration == name]
        if not chosen or not isinstance(studio, Studio):
            raise ToolError("These tests need a Visual Studio.")
        runner = dotnet.vstest_in(studio.folder)
        before = len(self.reader.outputs)
        quiet = self.order
        self.order = replace(self.order, test=True)
        try:
            if not self._mode(report, solution, chosen[0], studio, env):
                return False
        finally:
            self.order = quiet
        names = {project.name.casefold() for project, _ in solution.built(mode)}
        made = [Path(path) for path in self.reader.outputs[before:]]
        made = [path for path in made if path.stem.casefold() in names] or made
        with tempfile.TemporaryDirectory(prefix="flowcodr-", ignore_cleanup_errors=True) as place:
            command = [str(runner), *map(str, made), "/logger:trx", f"/ResultsDirectory:{place}"]
            self._line(f"> {mode} with {studio.name}")
            self._update(phase="Running")
            known, self.reader.mode = self.reader.errors, mode
            run = self._start(command, folder_of(solution), env)
            self.reader.mode = None
            self.reader.problems += dotnet.failures(Path(place))
        if run.code and self.reader.errors == known:
            self._say_end(str(mode), run.code)
        return self.reader.errors == known

    def _own(self, mode: Mode, env) -> bool:
        """A command of the user, in the folder of the repository or in its test copy."""
        root = self.copy or self.order.root
        line = dict(self.order.setup.own_commands()).get(mode.configuration, "")
        outputs = self.reader.outputs
        command = own_command(
            after_command(line, root, mode, outputs[-1] if outputs else ""), root, env
        )
        self._line(f"> {subprocess.list2cmdline(command)}")
        self._update(phase="Running")
        before = self.reader.errors
        run = self._start(command, root, env)
        if self._was_too_much(run):
            text = f"{mode} needs more than {self.allowed.text} of memory"
            self.reader.problems.append(Problem("error", text, source="Build guard"))
            return False
        if run.code and self.reader.errors == before:
            self._say_end(str(mode), run.code)
        return run.code == 0

    def _blame(self):
        """Name the file that filled the memory, and the code that is likely behind it."""
        file = self.reader.file
        path = ""
        root = self.copy or self.order.root
        if file:
            found = [p for p in root.rglob(file) if p.is_file()][:2]
            path = str(found[0]) if len(found) == 1 else ""
        text = f"The compiler needs more than {self.allowed.text} for this file"
        if not file:
            text = f"The build needs more than {self.allowed.text} of memory"
        self.reader.problems.append(Problem("error", text, path=path or file, source="Build guard"))
        self._update(phase="Searching the cause")
        for hazard in self._hazards(root):
            self.reader.problems.append(
                Problem("warning", hazard.text, path=str(root / hazard.path), line=hazard.line)
            )

    def _hazards(self, root: Path) -> list[hazards.Hazard]:
        files = {}
        for path in root.rglob("*"):
            cancel.check()
            if path.suffix.casefold() in hazards.SUFFIXES and path.is_file():
                try:
                    if path.stat().st_size <= hazards.MAX_TEXT:
                        name = path.relative_to(root).as_posix()
                        files[name] = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
        return hazards.find_all(files)[:10]

    # after the build

    def _afterwards(self, solution: Solution, mode: Mode, env, outputs: list[str]) -> bool:
        output = outputs[-1] if outputs else self._last_output(solution, mode)
        return self._run_program(mode, env, output)

    def _run_program(self, mode: Mode, env, output: str) -> bool:
        setup = self.order.setup
        if not setup.after.strip() or (setup.after_modes and mode.key not in setup.after_modes):
            return True
        self._update(phase="Finishing")
        command = after_command(setup.after, self.order.root, mode, output)
        self._line(f"> {subprocess.list2cmdline(command)}")
        return self._tool(command, self.order.root, env, Path(command[0]).name)

    def _last_output(self, solution: Solution, mode: Mode) -> str:
        """A build with nothing to do names no result, so an earlier report has to."""
        for report in reports(self.order.logs, self.order.root) if self.order.logs else ():
            if report.ok and report.outputs and report.modes and report.modes[-1] == mode.key:
                return report.outputs[-1]
        return ""

    def _tool(self, command: list[str], folder: Path, env, name: str) -> bool:
        run = self._start(command, folder, env)
        if run.code == 0 and not run.reason:
            return True
        reason = "needs too much memory" if run.reason else f"ended with code {run.code}"
        self.reader.problems.append(Problem("error", f"{name} {reason}.", source=name))
        return False

    # one program

    def _line(self, text: str):
        self.reader.lines.append(text)
        self.say(text)

    def _start(self, command: list[str], folder: Path, env: dict[str, str]) -> _Run:
        self._most = 0
        container = guard.Container(self.allowed.memory)
        token = cancel.current.get()
        lines: queue.Queue[bytes | None] = queue.Queue()
        try:
            cancel.check()
            process = container.start(command, folder, self._moderate(env))

            def pump():
                for line in process.stdout:
                    lines.put(line)
                lines.put(None)

            thread = threading.Thread(target=pump, name="build-output", daemon=True)
            thread.start()
            watched = token.watch(container) if token is not None else None
            if watched is not None:
                watched.__enter__()
            try:
                reason = self._watch(container, process, lines)
            finally:
                if watched is not None:
                    watched.__exit__(None, None, None)
            # programs that outlive the build would keep the pipe open for ever
            container.kill()
            thread.join(5)
            self._drain(lines)
            # what the system says, or what was seen here when it does not say anything
            peak = max(container.peak(), self._most)
            self.peak = max(self.peak, peak)
            cancel.check()
            return _Run(process.returncode, reason, peak)
        except OSError as exc:
            raise BuildError(f"{Path(command[0]).name} could not start: {exc}") from exc
        finally:
            container.kill()
            container.close()

    def _moderate(self, env: dict[str, str]) -> dict[str, str]:
        """Other build tools, such as one that a Python package or an own command starts, run as
        many compilers as the computer has cores. They get the same limit in their own words,
        unless the user chose one."""
        known = {name.casefold() for name in env}
        usual = {name: str(self.allowed.jobs) for name in PARALLEL if name.casefold() not in known}
        return env | usual

    def _watch(self, container, process, lines) -> str:
        """Read the output and look at the memory until the program ends."""
        low = 0
        looked = heard = time.monotonic()
        while True:
            now = time.monotonic()
            try:
                line = lines.get(timeout=max(0.01, WATCH - (now - looked)))
                if line is not None:
                    heard = now
                    self._heard(line)
                    if now - looked < WATCH:
                        continue
            except queue.Empty:
                pass
            if process.poll() is not None:
                return ""
            looked = time.monotonic()
            used, memory = container.usage(), guard.memory()
            self._most = max(self._most, used)
            self.peak = max(self.peak, used)
            self._update(used=used, quiet=int(looked - heard))
            tight = min(memory.free, memory.promise) < self.allowed.floor
            low = low + 1 if tight else 0
            over = used > self.allowed.memory
            if over or low >= PATIENCE or memory.free < self.allowed.floor // 2:
                container.kill()
                process.wait(10)
                return "memory"

    def _drain(self, lines):
        while True:
            try:
                line = lines.get_nowait()
            except queue.Empty:
                return
            if line is not None:
                self._heard(line)

    def _heard(self, raw: bytes):
        # progress in percent overwrites its own line
        text = self._decode(raw).rstrip("\r\n").rsplit("\r", 1)[-1]
        shown = self.reader.feed(text)
        self.say(self._back(shown))
        reader = self.reader
        self.state = replace(
            self.state,
            phase=reader.phase,
            file=reader.file,
            compiled=reader.compiled,
            errors=reader.errors,
            warnings=reader.warnings,
        )

    # logs

    def _log_part(self) -> Path | None:
        if self.order.logs is None:
            return None
        self.order.logs.mkdir(parents=True, exist_ok=True)
        return self.order.logs / f"part-{uuid.uuid4().hex}.tmp"

    def _collect_log(self, part: Path | None):
        if part is None:
            return
        try:
            size = part.stat().st_size
            with part.open("rb") as stream:
                self._full += stream.read(min(size, MAX_LOG))
        except OSError:
            pass
        finally:
            part.unlink(missing_ok=True)

    def _keep(self, report: Report):
        """Save the report and the whole log of MSBuild, and drop the oldest ones."""
        if self.order.logs is None:
            return
        folder = reports_folder(self.order.logs, self.order.root)
        when = time.strftime("%Y%m%d-%H%M%S", time.localtime(report.started))
        stem = f"{when}-{int(report.started * 1000) % 1000:03}-{uuid.uuid4().hex[:4]}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            text = self._full.decode("utf-8-sig", "replace")
            text = self._back(text) if text.strip() else "\n".join(report.lines)
            log = folder / f"{stem}.log"
            log.write_text(text, encoding="utf-8")
            report.log = str(log)
            data = json.dumps(report.dump(), ensure_ascii=False)
            atomic_write(folder / f"{stem}.json", data.encode("utf-8", "replace"))
            for old in sorted(folder.glob("*.json"), reverse=True)[KEPT_REPORTS:]:
                old.with_suffix(".log").unlink(missing_ok=True)
                old.unlink(missing_ok=True)
        except OSError as exc:
            logging.getLogger("flowcodr").warning("Build log: %s", exc)


class DotnetBuilder(Builder):
    """Solutions that need nothing but the .NET SDK."""

    NAME = "dotnet"

    def __init__(self, *arguments, **named):
        super().__init__(*arguments, **named)
        # the SDK always writes UTF-8
        self._decode = buildlog.decoder("utf-8")
        self.reader = DotnetReader()

    def _program(self, report: Report, solution: Solution, modes) -> Sdk:
        sdk = dotnet.find()
        if sdk is None:
            raise ToolError(
                "No .NET SDK found. Install it from dot.net, or choose a Visual Studio."
            )
        report.studio = sdk.name
        return sdk

    def _command(self, order: Order, solution, mode: Mode, studio, jobs: int, log) -> list[str]:
        command = dotnet.build_command(studio, solution, mode, order.action, jobs, log)
        if order.test:
            command += NO_EVENT
        if order.setup.arguments.strip():
            from .desktop import split_command

            command += dotnet.for_builds(split_command(order.setup.arguments))
        return command

    def _afterwards(self, solution: Solution, mode: Mode, env, outputs: list[str]) -> bool:
        """A program goes before the libraries it was built with."""
        programs = {
            project.name.casefold()
            for project, _ in solution.built(mode)
            if (file := dotnet.facts_of(project)) is not None and file.is_program
        }
        outputs = sorted(outputs, key=lambda path: Path(path).stem.casefold() in programs)
        kept = len(self.reader.outputs) - len(outputs)
        self.reader.outputs[kept:] = outputs
        return super()._afterwards(solution, mode, env, outputs)


class PythonBuilder(Builder):
    """The steps of a Python project, with the environment of the repository."""

    def __init__(self, *arguments, **named):
        super().__init__(*arguments, **named)
        self.reader = pythonproject.PythonReader()
        self._decode = buildlog.decoder(locale.getpreferredencoding(False))

    def _program(self, report: Report, solution: Solution, modes) -> Path:
        python = pythonproject.interpreter(self.order.root, self.order.setup.studio)
        report.studio = str(python)
        return python

    def _prepare(self, solution: Solution, studio) -> dict[str, str]:
        env = {k: v for k, v in environment(self.order.options).items() if k not in _OWN_PYTHON}
        if studio is None:
            # only commands of the user, which also work without a Python
            return env
        folder = solution.path.parent
        for name, value in pythonproject.variables(folder, studio).items():
            # Windows does not tell Path and PATH apart, so there must be only one
            for old in [k for k in env if k.casefold() == name.casefold()]:
                del env[old]
            env[name] = value
        return env

    def _mode(self, report: Report, solution, mode: Mode, studio: Path, env) -> bool:
        from .desktop import split_command

        folder, reader = folder_of(solution), self.reader
        reader.mode, reader.phase, reader.file = mode, "Running", ""
        before = reader.errors
        with tempfile.TemporaryDirectory(prefix="flowcodr-") as place:
            results = Path(place) / "tests.xml"
            more = split_command(self.order.setup.arguments) if self.order.setup.arguments else []
            command = pythonproject.command(mode, folder, studio, results, more)
            self._line(f"> {mode} in {self.order.root.name} with {studio}")
            self._update(jobs=1, phase="Running")
            run = self._start(command, folder, env)
            if mode == pythonproject.TESTS:
                reader.problems += pythonproject.failures(results)
        reader.problems = [self._absolute(p, folder) for p in reader.problems]
        if self._was_too_much(run):
            report.stopped = "memory"
            text = f"{mode} need more than {self.allowed.text} of memory"
            reader.problems.append(Problem("error", text, source="Build guard"))
            return False
        if run.code:
            if reader.errors == before:
                none = mode == pythonproject.TESTS and run.code == NO_TESTS
                text = "No tests found." if none else f"{mode} ended with code {run.code}."
                last = [line for line in reader.lines if line.strip()][-20:]
                problem = Problem("error", text, source="Python", details=tuple(last))
                reader.problems.append(problem)
            return False
        return self.order.test or self._run_program(mode, env, "")

    @staticmethod
    def _absolute(problem: Problem, folder: Path) -> Problem:
        if not problem.path or Path(problem.path).is_absolute():
            return problem
        return replace(problem, path=str(folder.joinpath(*re.split(r"[\\/]", problem.path))))


def builder_for(order: Order, *arguments) -> Builder:
    """What builds an order. Reads its solution, so for a job."""
    if pythonproject.is_python(order.solution.name):
        return PythonBuilder(order, *arguments)
    try:
        solution = open_solution(order.solution)
    except PatchError:
        # the build itself says what is wrong
        return Builder(order, *arguments)
    if solution.managed and uses_dotnet(order.setup, solution):
        return DotnetBuilder(order, *arguments)
    builder = Builder(order, *arguments)
    if solution.managed:
        builder.reader = DotnetReader()
    return builder


def own_command(command: list[str], root: Path, env: dict[str, str]) -> list[str]:
    """The program behind a command: a file of the repository, or one that is installed. Scripts
    get the program that runs them, because no command line interpreter is asked."""
    name, *more = command
    own = root / name
    path = next((value for key, value in env.items() if key.casefold() == "path"), None)
    program = str(own) if own.is_file() else shutil.which(name, path=path) or name
    kind = Path(program).suffix.casefold()
    if kind == ".ps1":
        shell = shutil.which("pwsh", path=path) or "powershell.exe"
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", program, *more]
    if kind in (".py", ".pyw"):
        return [str(pythonproject.interpreter(root)), program, *more]
    return [program, *more]


def after_command(text: str, root: Path, mode: Mode, output: str) -> list[str]:
    """A program with its arguments. Nothing goes through a command line interpreter."""
    from .desktop import split_command

    values = {
        "output": output,
        "folder": str(Path(output).parent) if output else "",
        "repository": str(root),
        "configuration": mode.configuration,
        "platform": mode.platform,
    }
    parts = split_command(text)
    if not parts:
        raise BuildError("The command after the build is empty.")
    if not output and re.search(r"\{(?:output|folder)\}", text):
        raise BuildError("The build did not say where its result is.")
    return [re.sub(r"\{(\w+)\}", lambda m: values.get(m[1], m[0]), part) for part in parts]


def program_in(outputs: list[str]) -> Path | None:
    """The program among the results of a build. One for .NET lies beside its library."""
    for path in map(Path, reversed(outputs)):
        places = [path] if path.suffix.casefold() == ".exe" else []
        if path.suffix.casefold() == ".dll":
            places = [path.with_suffix(".exe")]
            if sys.platform != "win32":
                places.append(path.with_suffix(""))
        for place in places:
            if place.is_file():
                return place
    return None


# earlier builds


def reports_folder(logs: Path, root: Path | str) -> Path:
    return logs / testcopy.folder_for(Path(), Path(root)).parent.name


def last_report(logs: Path, root: Path | str) -> Report | None:
    """The last build of the real folder. Reads no more than it has to."""
    return next((report for report in _reports(logs, root) if not report.test), None)


def reports(logs: Path, root: Path | str, limit: int = KEPT_REPORTS) -> list[Report]:
    """The last builds of a repository, the newest first."""
    return list(islice(_reports(logs, root), limit))


def _reports(logs: Path, root: Path | str) -> Iterator[Report]:
    folder = reports_folder(logs, root)
    for file in sorted(folder.glob("*.json"), reverse=True):
        try:
            report = Report.load(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logging.getLogger("flowcodr").info("Build report %s: %s", file.name, exc)
            continue
        yield report
