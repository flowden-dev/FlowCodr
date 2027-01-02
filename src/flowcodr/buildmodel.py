"""What the build modules hand to each other: the setup of a repository, an order, the state of
a running build and its report."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path, PurePosixPath

from . import guard, pythonproject
from .buildlog import Frame, Problem
from .patch import Patch
from .solution import COMMAND, MANAGED, Mode

SHOWN_LINES = 5000
# stands for the repository itself, where there is no solution and only commands of the user
NO_PROJECT = "."
# builds what starts, and a program that ran
TRY, RUN = "Try", "Run"
# the steps a setup knows
BUILD, TEST, LATER = "build", "test", "later"


@dataclass(frozen=True)
class Setup:
    """How a repository is built, and what happens around its patches.

    A step with "" follows what is above it: for one patch the settings of the program, for a
    quick apply the choice for one patch. No modes means the modes of the build button."""

    # relative to the repository
    solution: str = ""
    # what one click builds, in this order
    modes: tuple[str, ...] = ()
    # before a patch is applied, and after it. "", "on" or "off"
    test: str = ""
    test_modes: tuple[str, ...] = ()
    later: str = ""
    later_modes: tuple[str, ...] = ()
    # the same for Apply, commit, push in one click and for Patch all
    quick_test: str = ""
    quick_test_modes: tuple[str, ...] = ()
    quick_later: str = ""
    quick_later_modes: tuple[str, ...] = ()
    # the folder of an installation or a Python, or nothing for the one that fits
    studio: str = ""
    toolset: str = ""
    # any program after a finished build, for these modes or for all
    after: str = ""
    after_modes: tuple[str, ...] = ()
    arguments: str = ""
    # the program that is started, where it starts, and whether crashes are caught: on or off,
    # or nothing for what holds everywhere
    start: str = ""
    start_in: str = ""
    crashes: str = ""
    # commands of the user, each as `Name = program with its arguments`
    commands: tuple[str, ...] = ()
    # new commits come first, so a build is never one of an old state
    pull: bool = False
    # not in the list of builds
    hidden: bool = False

    @classmethod
    def load(cls, data) -> Setup:
        """From the saved settings. A wrong value falls back to its default."""
        if not isinstance(data, dict):
            return cls()
        data = dict(data)
        # until 2.0 these could only be switched off
        for old, name in (("test_first", "test"), ("build_after", "later")):
            if data.get(old) is False:
                data.setdefault(name, "off")
        if "test_first" in data:
            # the steps around a patch had the modes of the button and stay with them
            data["later_modes"] = data.get("modes", ())
            data["test_modes"] = data.get("test_modes") or data["later_modes"]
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
        return bool(self.solution and self.modes and not self.hidden)

    @property
    def python(self) -> bool:
        return pythonproject.is_python(self.solution)

    @property
    def kind(self) -> str:
        """What is built, as far as the setup tells: native, sharp, python or own."""
        if self.python:
            return "python"
        if self.solution == NO_PROJECT:
            return "own"
        modes = [Mode.parse(key) for key in (*self.modes, *self.test_modes, *self.later_modes)]
        names = {mode.platform.casefold().replace(" ", "") for mode in modes}
        managed = "anycpu" in names or any(mode.step for mode in modes)
        sharp = managed or PurePosixPath(self.solution).suffix.casefold() in MANAGED
        return "sharp" if sharp else "native"

    @property
    def only_steps(self) -> bool:
        """Nothing that the button starts is a build."""
        return bool(self.modes) and not any(Mode.parse(key).builds for key in self.modes)

    def own_modes(self) -> tuple[Mode, ...]:
        """The commands of the user, as something that can be started like a configuration."""
        return tuple(Mode(name, COMMAND) for name, _ in self.own_commands())

    def own_commands(self) -> list[tuple[str, str]]:
        rows = [row.partition("=") for row in self.commands]
        found = {name.strip(): line.strip() for name, _, line in rows}
        return [(name, line) for name, line in found.items() if name and line]

    def choice(self, step: str, quick: bool = False) -> str:
        """What was chosen for TEST or LATER, "" when nothing was."""
        own = getattr(self, step)
        return (getattr(self, f"quick_{step}") or own) if quick else own

    def wanted(self, step: str = BUILD, quick: bool = False) -> tuple[str, ...]:
        if step == BUILD:
            return self.modes
        own = getattr(self, f"{step}_modes")
        if quick:
            own = getattr(self, f"quick_{step}_modes") or own
        return own or self.modes


@dataclass(frozen=True)
class Options:
    """What holds for every repository on this computer."""

    share: int = guard.USUAL_SHARE
    jobs: int = 0
    msbuild: str = ""
    # NAME=value, for every program of a build
    variables: tuple[str, ...] = ()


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
    # the patch that new warnings are compared with
    cause: Patch | None = None
    # a test of an older state instead of the files that are there now
    commit: str = ""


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
    # the commit that was built
    head: str = ""

    @property
    def ended(self) -> float:
        return self.started + self.seconds

    @property
    def errors(self) -> int:
        return sum(p.kind == "error" for p in self.problems)

    @property
    def warnings(self) -> int:
        return sum(p.kind == "warning" for p in self.problems)

    @property
    def fresh(self) -> int:
        """How many warnings were not there before the last patch."""
        return sum(p.kind == "warning" and p.fresh for p in self.problems)

    def _warned(self) -> str:
        """The warnings for the end of a summary."""
        words = f", {_count(self.warnings, 'warning')}" if self.warnings else ""
        return f"{words}, {self.fresh} new" if self.fresh else words

    @property
    def python(self) -> bool:
        return pythonproject.is_python(self.solution)

    @property
    def only_steps(self) -> bool:
        """Tests, a check or a command, but nothing that was built."""
        modes = [Mode.parse(key) for key in self.modes]
        return self.python or (bool(modes) and not any(mode.builds for mode in modes))

    @property
    def summary(self) -> str:
        """A few words for a status bar."""
        if self.action == RUN:
            return self.title
        if self.only_steps or (self.failed_mode and not self._failed_build()):
            return self._steps_summary()
        what = {"Rebuild": "Rebuild", "Clean": "Clean"}.get(self.action, "Build")
        what = "Test build" if self.test else what
        if self.stopped == "cancelled":
            return f"{what} cancelled"
        if self.ok:
            if self.action == "Clean":
                return "Build files deleted"
            return f"{what} succeeded{self._warned()}"
        if self.stopped == "memory":
            return f"{what} stopped: memory limit reached"
        if self.errors:
            return f"{what} failed: {_count(self.errors, 'error')}"
        return f"{what} failed"

    def _failed_build(self) -> bool:
        modes = {str(mode): mode for mode in map(Mode.parse, self.modes)}
        mode = modes.get(self.failed_mode)
        return mode is None or mode.builds

    def _steps_summary(self) -> str:
        names = [str(Mode.parse(key)) for key in self.modes]
        what = ", ".join(names) or "Tests"
        if self.stopped == "cancelled":
            return f"{what} cancelled"
        if self.ok:
            return f"{what} passed{self._warned()}"
        what = self.failed_mode or what
        if self.stopped == "memory":
            return f"{what} stopped: memory limit reached"
        return f"{what} failed: {_count(self.errors, 'error')}" if self.errors else f"{what} failed"

    def dump(self) -> dict:
        return asdict(self) | {"lines": self.lines[-SHOWN_LINES:]}

    @classmethod
    def load(cls, data: dict) -> Report:
        names = {item.name for item in fields(cls)}
        values = {key: value for key, value in data.items() if key in names}
        problems = []
        for saved in values["problems"]:
            details, calls = saved.get("details", ()), saved.get("calls", ())
            lists = {"details": tuple(details), "calls": tuple(Frame(**call) for call in calls)}
            problems.append(Problem(**{**saved, **lists}))
        return cls(**{**values, "problems": problems})


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"
