"""The programs of the repositories that were started from here, and the crashes they had."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .buildmodel import RUN, Report
from .crash import Crash
from .jobs import Job
from .launcher import Launcher, Running
from .patch import PatchError
from .programs import launch_for, python_entry
from .storage import path_key
from .testcopy import back


class Programs(QObject):
    # a repository, by its path
    changed = Signal(str)
    printed = Signal(object, list)
    # the program and a report that is shown like the one of a failed build
    crashed = Signal(object, object)
    ended = Signal(object)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.launcher = Launcher(self, host.store.folder / "programs")
        self.launcher.printed.connect(self.printed)
        self.launcher.changed.connect(lambda running: self.changed.emit(running.root))
        self.launcher.crashed.connect(self._crashed)
        self.launcher.ended.connect(self.ended)
        self._starting: dict[tuple[str, bool], Job] = {}
        # whether a Python project has something to start, None while a job looks
        self._entries: dict[str, bool | None] = {}
        # the last crash of every repository
        self._crashes: dict[str, Report] = {}

    def watches(self, root) -> bool:
        """Whether crashes of this program are caught, which needs a debugger for some."""
        own = self.host.builds.plan(root).crashes
        return own == "on" if own else self.host.store.get("catch_crashes", True) is not False

    def has_program(self, root) -> bool:
        """Whether a setup names a program or the project has one. For projects that are built,
        their result tells."""
        plan, key = self.host.builds.plan(root), path_key(root)
        if plan.start.strip() or not plan.python:
            return bool(plan.start.strip()) or plan.kind != "own"
        if key not in self._entries:
            self._look_for_entry(root, key)
        return bool(self._entries[key])

    def _look_for_entry(self, root, key: str):
        self._entries[key] = None
        job = Job(lambda: python_entry(Path(root)) is not None, self.host)

        def finished():
            job.deleteLater()
            # the files may be others by now
            if key in self._entries:
                self._entries[key] = bool(job.value)
                if job.value:
                    self.changed.emit(str(root))

        job.finished.connect(finished)
        job.start()

    def written(self, root):
        """Files of a repository changed, so it may have a program now."""
        self._entries.pop(path_key(root), None)

    def of(self, root, tried: bool = False) -> Running | None:
        return self.launcher.of(root, tried)

    def active(self, root, tried: bool = False) -> bool:
        """It runs, or is about to."""
        key = (path_key(root), tried) if root else None
        return key in self._starting or self.of(root, tried) is not None

    def crash(self, root) -> Report | None:
        return self._crashes.get(path_key(root)) if root else None

    def start(
        self,
        root,
        outputs: list[str],
        *,
        tried: bool = False,
        copy: Path | None = None,
        owner=None,
        failed: Callable[[str], None] = lambda _: None,
    ):
        """Start the program of a repository, from its test copy when a patch is tried or from
        another `copy`. Only one of each kind runs at a time."""
        key = (path_key(root), tried)
        if self.active(root, tried):
            return
        builds = self.host.builds
        setup, options, watch = builds.plan(root), builds.options(), self.watches(root)
        if tried and copy is None:
            copy = builds.copy_of(root)
        folder = self.launcher.folder
        if copy is not None:
            # the build named its results as if they were in the repository
            outputs = [str(copy / path) for name in outputs if (path := _inside(name, root))]

        def work():
            return launch_for(Path(root), setup, outputs, options, folder, copy, watch)

        job = self._starting[key] = Job(work, self.host)

        def finished():
            job.deleteLater()
            if self._starting.get(key) is not job:
                return
            del self._starting[key]
            if job.error is not None:
                expected = isinstance(job.error, PatchError | OSError)
                if not expected:
                    logging.getLogger("flowcodr").error("Start: %s\n%s", job.error, job.trace)
                failed(str(job.error))
                self.changed.emit(str(root))
                return
            self._crashes.pop(key[0], None)
            self.launcher.start(job.value, owner)

        job.finished.connect(finished)
        job.start()
        self.changed.emit(str(root))

    def stop(self, root, tried: bool = False):
        key = (path_key(root), tried)
        if self._starting.pop(key, None) is not None:
            self.changed.emit(str(root))
        running = self.of(root, tried)
        if running is not None:
            running.stop()

    def free_copy(self, root) -> list[threading.Event]:
        self._starting.pop((path_key(root), True), None)
        return self.launcher.free_copy(root)

    def _crashed(self, running: Running, crash: Crash):
        report = report_of(running, crash)
        self._crashes[path_key(running.root)] = report
        self.crashed.emit(running, report)
        self.host.notifier.program_crashed(running, report)

    def close(self) -> list[Job]:
        """The window closes. The programs go on."""
        self.launcher.leave()
        jobs, self._starting = list(self._starting.values()), {}
        return jobs


def _inside(name: str, root) -> Path | None:
    try:
        return Path(name).relative_to(Path(root))
    except ValueError:
        return None


def report_of(running: Running, crash: Crash) -> Report:
    """A crash in the form of a failed build, so the same views can show it."""
    copy, root = running.launch.copy, Path(running.root)
    lines = list(running.lines)
    if copy is not None:
        lines = [back(line, copy, root) for line in lines]
    return Report(
        running.root,
        action=RUN,
        test=running.tried,
        title=crash.summary,
        started=running.started,
        seconds=running.seconds or max(0.0, time.time() - running.started),
        problems=[crash.problem(root)],
        lines=lines,
        log=crash.dump,
    )
