"""Compiles Visual Studio projects: what to build, how to call MSBuild, and what came out."""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from . import buildlog, cancel, guard, hazards, testcopy
from .buildlog import Problem, Reader
from .patch import PatchError
from .solution import Mode, Solution, find, read, suggested
from .toolchain import Studio, ToolError, choose, installed
from .util import atomic_write
from .vcxproj import ProjectFile

KEPT_REPORTS = 15
MAX_LOG = 64 * guard.MB
LEAST_SPACE = guard.GB
WATCH = 0.25
# this many looks in a row with too little memory end a build
PATIENCE = 3
SHOWN_LINES = 5000


class BuildError(PatchError):
    pass


@dataclass(frozen=True)
class Setup:
    """How a repository is built. Everything has a sensible value from the start."""

    # relative to the repository
    solution: str = ""
    # what one click builds, in this order
    modes: tuple[str, ...] = ()
    # what a test builds. Nothing means the same
    test_modes: tuple[str, ...] = ()
    test_first: bool = True
    build_after: bool = True
    # the folder of an installation, or nothing for the one that fits
    studio: str = ""
    toolset: str = ""
    # after each finished build: a VMProtect project, or any program
    protect: str = ""
    after: str = ""
    arguments: str = ""

    @classmethod
    def load(cls, data) -> Setup:
        """From the saved settings. A wrong value falls back to its default."""
        if not isinstance(data, dict):
            return cls()
        values = {}
        for item in fields(cls):
            value = data.get(item.name, item.default)
            if isinstance(item.default, tuple):
                fits = isinstance(value, list | tuple) and all(isinstance(v, str) for v in value)
                value = tuple(value) if fits else item.default
            elif type(value) is not type(item.default):
                value = item.default
            values[item.name] = value
        return cls(**values)

    def dump(self) -> dict:
        return {name: list(v) if isinstance(v, tuple) else v for name, v in asdict(self).items()}

    @property
    def ready(self) -> bool:
        return bool(self.solution and self.modes)

    def wanted(self, test: bool) -> tuple[str, ...]:
        return (self.test_modes or self.modes) if test else self.modes


@dataclass(frozen=True)
class Options:
    """What holds for every repository on this computer."""

    share: int = guard.USUAL_SHARE
    jobs: int = 0
    vmprotect: str = ""
    msbuild: str = ""


@dataclass(frozen=True)
class Order:
    root: Path
    solution: Path
    modes: tuple[str, ...]
    setup: Setup
    options: Options = Options()
    action: str = "Build"
    # a test runs in a copy with these files on top
    test: bool = False
    patched: tuple = ()
    # where the copies and the logs go
    copies: Path | None = None
    logs: Path | None = None
    title: str = ""


@dataclass(frozen=True)
class State:
    """What the window shows while a build runs."""

    phase: str = "Preparing"
    mode: str = ""
    step: int = 0
    steps: int = 0
    file: str = ""
    compiled: int = 0
    errors: int = 0
    warnings: int = 0
    used: int = 0
    limit: int = 0
    jobs: int = 0
    # seconds without any output
    quiet: int = 0


@dataclass
class Report:
    root: str
    solution: str = ""
    modes: list[str] = field(default_factory=list)
    action: str = "Build"
    test: bool = False
    title: str = ""
    started: float = 0.0
    seconds: float = 0.0
    ok: bool = False
    # "cancelled", "memory" or nothing
    stopped: str = ""
    problems: list[Problem] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    compiled: int = 0
    peak: int = 0
    limit: int = 0
    jobs: int = 0
    # the build went on with one compiler because the memory got tight
    slowed: bool = False
    studio: str = ""
    log: str = ""
    failed_mode: str = ""

    @property
    def errors(self) -> int:
        return sum(p.kind == "error" for p in self.problems)

    @property
    def warnings(self) -> int:
        return sum(p.kind == "warning" for p in self.problems)

    @property
    def summary(self) -> str:
        """A few words for a status bar."""
        what = {"Rebuild": "Rebuild", "Clean": "Clean"}.get(self.action, "Build")
        what = "Test build" if self.test else what
        if self.stopped == "cancelled":
            return f"{what} cancelled"
        if self.ok:
            if self.action == "Clean":
                return "Build files deleted"
            extra = f", {_count(self.warnings, 'warning')}" if self.warnings else ""
            return f"{what} succeeded{extra}"
        if self.stopped == "memory":
            return f"{what} stopped: memory limit reached"
        if self.errors:
            return f"{what} failed: {_count(self.errors, 'error')}"
        return f"{what} failed"

    def dump(self) -> dict:
        return asdict(self) | {"lines": self.lines[-SHOWN_LINES:]}

    @classmethod
    def load(cls, data: dict) -> Report:
        names = {item.name for item in fields(cls)}
        values = {key: value for key, value in data.items() if key in names}
        problems = [
            Problem(**{**p, "details": tuple(p.get("details", ()))}) for p in values["problems"]
        ]
        return cls(**{**values, "problems": problems})


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


# choosing


def proposed(root: Path) -> Setup:
    """The setup for a repository that was not configured yet. Empty without a solution."""
    for path in find(root):
        try:
            solution = read(path)
        except PatchError:
            continue
        if any(project.native for project in solution.projects):
            return Setup(path.relative_to(root).as_posix(), (suggested(solution).key,))
    return Setup()


def studio_for(solution: Solution, modes, setup: Setup, options: Options) -> tuple[Studio, str]:
    """The Visual Studio for a build, and a remark about something it lacks."""
    studios = installed()
    if options.msbuild:
        from .toolchain import from_program

        studios = (*studios, from_program(options.msbuild))
    needed = {setup.toolset} if setup.toolset else needed_toolsets(solution, modes)
    return choose(studios, needed, solution.major, setup.studio)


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


def protects_itself(solution: Solution) -> bool:
    """Whether the projects already call VMProtect in their own build."""
    for project in solution.projects:
        folder = project.path.parent
        try:
            texts = [project.path.read_text(encoding="utf-8", errors="replace")]
            for name in re.findall(r'<Import\s+Project="([^"]+)"', texts[0]):
                name = re.sub(r"(?i)\$\((?:MSBuildThisFileDirectory|ProjectDir)\)", "", name)
                name = re.sub(r"(?i)\$\(SolutionDir\)", lambda _: f"{solution.path.parent}/", name)
                file = folder.joinpath(*name.replace("\\", "/").split("/"))
                if "$(" not in name and file.is_file() and file.stat().st_size < guard.MB:
                    texts.append(file.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if any("vmprotect_con" in text.casefold() for text in texts):
            return True
    return False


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


def environment(options: Options) -> dict[str, str]:
    env = dict(os.environ)
    have = {name.casefold() for name in env}
    for name, value in _registry_variables().items():
        if name.casefold() not in have:
            env[name] = value
    # some computers define these, and MSBuild would take them for its own
    for name in list(env):
        if name.casefold() in ("platform", "configuration", "qt_plugin_path", "qt_qpa_platform"):
            del env[name]
    env.update(
        # messages in English when the language is installed, because Claude reads them
        VSLANG="1033",
        DOTNET_CLI_UI_LANGUAGE="en",
        MSBUILDTERMINALLOGGER="off",
        MSBUILDDISABLENODEREUSE="1",
        # its own server for debug files, so ending the build never disturbs Visual Studio
        _MSPDBSRV_ENDPOINT_=uuid.uuid4().hex,
        GIT_OPTIONAL_LOCKS="0",
    )
    if options.vmprotect and "vmprotect_home" not in have:
        env.setdefault("VMPROTECT_HOME", options.vmprotect)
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
        f"-t:{order.action}",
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
    if order.setup.toolset:
        command.append(f"-p:PlatformToolset={_escaped(order.setup.toolset)}")
    if order.test:
        # a test must not copy its result anywhere
        command.append("-p:PostBuildEventUseInBuild=false")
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
        self.peak = 0
        self.copy: Path | None = None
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
        )
        try:
            self._build(report)
        except cancel.Cancelled:
            report.ok, report.stopped = False, "cancelled"
        except (ValueError, OSError) as exc:
            report.ok = False
            self.reader.problems.append(Problem("error", str(exc), source="FlowCodr"))
        report.seconds = time.monotonic() - clock
        report.problems = [self._real(p) for p in self.reader.problems]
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

    def _build(self, report: Report):
        order = self.order
        solution = read(order.solution)
        modes = []
        for key in order.modes:
            mode = solution.find_mode(key)
            if mode is None:
                raise BuildError(f"{Mode.parse(key)} is not in {order.solution.name} any more.")
            modes.append(mode)
        if not modes:
            raise BuildError("No configuration chosen.")
        studio, lacking = studio_for(solution, modes, order.setup, order.options)
        if lacking:
            raise ToolError(
                f"{lacking}. Add it with the Visual Studio Installer, or choose another toolset "
                "in the build setup."
            )
        report.studio = f"{studio.name} ({studio.version})"
        memory = guard.memory()
        self.allowed = guard.allowance(memory, order.options.share, order.options.jobs)
        if not guard.is_enough(self.allowed):
            raise BuildError(
                f"Only {guard.amount(memory.free)} of memory is free. Close some programs first."
            )
        if order.test:
            self._update(phase="Copying")
            mirror = testcopy.Mirror(self.git, order.copies, order.root)
            mirror.refresh(order.patched)
            self.copy = mirror.folder
            solution = read(self.copy / order.solution.relative_to(order.root))
            modes = [solution.find_mode(mode.key) or mode for mode in modes]
        free = shutil.disk_usage(solution.path.parent).free
        if free < LEAST_SPACE and order.action != "Clean":
            raise BuildError(f"Only {guard.amount(free)} left on the drive.")
        self._learn_names(solution)
        env = environment(order.options)
        for step, mode in enumerate(modes, 1):
            self._update(phase="Building", mode=str(mode), step=step, limit=self.allowed.memory)
            if not self._mode(report, solution, mode, studio, env):
                report.failed_mode = str(mode)
                return
        report.ok = True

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
            command = command_for(order, solution, mode, studio, jobs, log)
            self._line(f"> {order.action} {mode} in {solution.path.name} with {studio.name}")
            self._update(jobs=jobs, phase="Building")
            run = self._start(command, solution.path.parent, env)
            self._collect_log(log)
            # a program that got no more memory may fail with any message
            full = run.peak >= self.allowed.memory * 0.97 or self.reader.ran_out_of_memory()
            tight = run.reason == "memory" or (run.code and full)
            if not tight:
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
                self.reader.problems.append(
                    Problem("error", f"MSBuild ended with code {run.code}.", source="MSBuild")
                )
            return False
        if order.action == "Clean" or order.test:
            return True
        return self._afterwards(solution, mode, env, self.reader.outputs[before:])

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
        setup, options = self.order.setup, self.order.options
        output = outputs[-1] if outputs else self._last_output(solution, mode)
        if setup.protect:
            self._update(phase="Protecting")
            project = self.order.root / setup.protect
            program = vmprotect_program(options, env)
            if program is None:
                raise BuildError(
                    "VMProtect_Con.exe not found. Choose its folder in Settings, Build."
                )
            if not project.is_file():
                raise BuildError(f"VMProtect project not found: {setup.protect}")
            self._line(f"> VMProtect {project.name}")
            command = [str(program), *([output] if output else []), "-pf", str(project)]
            if not output:
                command = [str(program), str(project)]
            if not self._tool(command, project.parent, env, "VMProtect"):
                return False
        if setup.after.strip():
            self._update(phase="Finishing")
            command = after_command(setup.after, self.order.root, mode, output)
            self._line(f"> {subprocess.list2cmdline(command)}")
            return self._tool(command, self.order.root, env, Path(command[0]).name)
        return True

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
        container = guard.Container(self.allowed.memory)
        token = cancel.current.get()
        lines: queue.Queue[bytes | None] = queue.Queue()
        try:
            cancel.check()
            process = container.start(command, folder, env)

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
            peak = container.peak()
            self.peak = max(self.peak, peak)
            cancel.check()
            return _Run(process.returncode, reason, peak)
        except OSError as exc:
            raise BuildError(f"{Path(command[0]).name} could not start: {exc}") from exc
        finally:
            container.kill()
            container.close()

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


def vmprotect_program(options: Options, env=None) -> Path | None:
    """The console version, from the settings, its variable or the usual folders."""
    env = os.environ if env is None else env
    folders = [options.vmprotect, env.get("VMPROTECT_HOME", "")]
    for base in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        if env.get(base):
            folders += sorted(map(str, Path(env[base]).glob("VMProtect*")), reverse=True)
    for folder in folders:
        if not folder:
            continue
        path = Path(folder)
        for program in (path, path / "VMProtect_Con.exe", path / "VMProtect_Con"):
            if program.is_file() and program.stem.casefold() == "vmprotect_con":
                return program
    return None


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


# earlier builds


def reports_folder(logs: Path, root: Path | str) -> Path:
    return logs / testcopy.folder_for(Path(), Path(root)).parent.name


def reports(logs: Path, root: Path | str, limit: int = KEPT_REPORTS) -> list[Report]:
    """The last builds of a repository, the newest first."""
    found = []
    folder = reports_folder(logs, root)
    for file in sorted(folder.glob("*.json"), reverse=True)[:limit]:
        try:
            found.append(Report.load(json.loads(file.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logging.getLogger("flowcodr").info("Build report %s: %s", file.name, exc)
    return found
