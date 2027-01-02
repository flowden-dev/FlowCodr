"""Starts the programs of the repositories, keeps what they write, and finds out how they end.

A program writes into a file and not into a pipe. So it goes on when this window closes, and never
waits for somebody to read. Native programs for Windows run under debugger.py, which sees the calls
of a crash. Everything about a program happens in a thread of its own."""

from __future__ import annotations

import contextlib
import json
import locale
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import debugger, windowslog
from .buildlog import decoder
from .crash import CPP, Crash, Frame, looks_crashed, reason_of, told_crash
from .programs import MANAGED, NATIVE, PYTHON, Launch
from .storage import path_key

# how often the file of a program is looked at
PACE = 0.15
# an error of Python is complete when nothing more comes for this long
QUIET = 0.4
MAX_LINES = 5000
MAX_READ = 1024 * 1024
KEPT = 12
NEEDS_ADMIN = 740
log = logging.getLogger("flowcodr")


class Running:
    """One program, from the click that started it to its end."""

    def __init__(self, launch: Launch, owner=None):
        self.launch = launch
        # who wants to know about it, such as the patch that is tried
        self.owner = owner
        self.started = time.time()
        self.seconds = 0.0
        self.pid = 0
        self.lines: deque[str] = deque(maxlen=MAX_LINES)
        self.crash: Crash | None = None
        self.code: int | None = None
        # why it did not start, or what is different from usual
        self.note = ""
        self.failed = False
        self.stopped = False
        # set when its files are free again
        self.over = threading.Event()
        self._stop = threading.Event()

    @property
    def root(self) -> str:
        return self.launch.root

    @property
    def name(self) -> str:
        return self.launch.name

    @property
    def tried(self) -> bool:
        return self.launch.copy is not None

    def stop(self):
        self.stopped = True
        self._stop.set()

    @property
    def summary(self) -> str:
        if self.failed:
            return f"{self.name} did not start: {self.note}"
        if self.crash is not None and not self.crash.alive:
            return self.crash.summary
        if not self.over.is_set():
            return f"{self.name} is running"
        if self.stopped or not self.code:
            return f"{self.name} ended"
        return f"{self.name} ended with code {self.code}"


class Launcher(QObject):
    # a program was started or is over
    changed = Signal(object)
    printed = Signal(object, list)
    # the crash also is in `Running.crash`
    crashed = Signal(object, object)
    ended = Signal(object)

    def __init__(self, parent, folder: Path):
        super().__init__(parent)
        self.folder = folder
        self.running: list[Running] = []
        self._closed = False
        # the signals come from threads, so these run in the window
        self.ended.connect(self._forget)

    def start(self, launch: Launch, owner=None) -> Running:
        running = Running(launch, owner)
        self.running.append(running)
        thread = threading.Thread(target=self._run, args=(running,), daemon=True)
        thread.name = f"program-{launch.name}"
        thread.start()
        self.changed.emit(running)
        return running

    def of(self, root, tried: bool = False) -> Running | None:
        """The program of a repository that runs, from its folder or from its test copy."""
        key = path_key(root) if root else ""
        found = (r for r in reversed(self.running) if path_key(r.root) == key and r.tried == tried)
        return next(found, None)

    def free_copy(self, root) -> list[threading.Event]:
        """End what runs from the test copy of a repository, because its files are written soon.
        Returns what to wait for."""
        running = [r for r in self.running if r.tried and path_key(r.root) == path_key(root)]
        for one in running:
            one.stop()
        return [one.over for one in running]

    def leave(self):
        """The window closes. Programs go on, and nobody listens to them any more."""
        self._closed = True

    def _forget(self, running: Running):
        if running in self.running:
            self.running.remove(running)
        self.changed.emit(running)

    # in the thread of a program

    def _tell(self, signal_, *values):
        if self._closed:
            return
        # the window may be gone at any moment
        with contextlib.suppress(RuntimeError):
            signal_.emit(*values)

    def _run(self, running: Running):
        launch, place = running.launch, None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._clean()
            stem = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{id(running) % 10**6:06}"
            place = self.folder / f"{stem}.txt"
            if launch.trace is not None:
                launch.trace.parent.mkdir(parents=True, exist_ok=True)
                launch.trace.unlink(missing_ok=True)
            # a console shows the text itself, and only the errors are kept
            quiet = launch.console and launch.trace is not None and sys.platform == "win32"
            reader = _Tail(launch.trace if quiet else place)
            with place.open("wb") as output:
                work = self._watched if watches(launch) else self._alone
                work(running, output, reader, place.with_suffix(".dmp"))
            self._read(running, reader, last=True)
            self._judge(running)
        except OSError as exc:
            running.failed, running.note = True, str(exc.strerror or exc)
        except Exception as exc:
            log.exception("Program %s", launch.name)
            running.failed, running.note = True, str(exc)
        finally:
            running.seconds = time.time() - running.started
            running.over.set()
            self._tell(self.ended, running)

    def _clean(self):
        """Keep what the last programs wrote."""
        files = sorted(self.folder.glob("*.txt"), key=lambda path: path.name, reverse=True)
        for old in files[KEPT:]:
            for file in (old, old.with_suffix(".dmp")):
                with contextlib.suppress(OSError):
                    file.unlink(missing_ok=True)

    def _read(self, running: Running, reader: _Tail, last: bool = False) -> bool:
        lines = reader.last() if last else reader.lines()
        if lines:
            running.lines.extend(lines)
            self._tell(self.printed, running, lines)
        return bool(lines)

    def _alone(self, running: Running, output, reader: _Tail, _dump: Path):
        """A program that nobody watches, except for what it writes."""
        launch = running.launch
        options = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": subprocess.STDOUT}
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_CONSOLE if launch.console else subprocess.CREATE_NO_WINDOW
            # a console shows the text itself
            options = {"creationflags": flags, **({} if launch.console else options)}
        else:
            options["start_new_session"] = True
        try:
            process = subprocess.Popen(
                list(launch.command), cwd=str(launch.folder), env=launch.env, **options
            )
        except OSError as exc:
            if getattr(exc, "winerror", 0) != NEEDS_ADMIN:
                raise
            self._as_administrator(running)
            return
        running.pid = process.pid
        heard, parsed = time.monotonic(), 0
        while process.poll() is None:
            if running._stop.wait(PACE):
                self._end(process)
                break
            if self._read(running, reader):
                heard = time.monotonic()
            elif launch.kind == PYTHON and len(running.lines) != parsed:
                # a slot that fails is no end, and nobody would see it
                if time.monotonic() - heard > QUIET:
                    self._look_for_error(running, parsed)
                    parsed = len(running.lines)
            if self._closed:
                return
        running.code = process.wait()

    @staticmethod
    def _end(process: subprocess.Popen):
        if sys.platform == "win32":
            process.kill()
            return
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)

    def _as_administrator(self, running: Running):
        """Windows asks for permission, and then the program is out of reach."""
        command = running.launch.command
        os.startfile(
            command[0],
            "open",
            subprocess.list2cmdline(command[1:]),
            str(running.launch.folder),
        )
        running.note = "Started as administrator, so crashes are not caught"

    def _watched(self, running: Running, output, reader: _Tail, dump: Path):
        launch = running.launch
        helper = subprocess.Popen(
            debugger.command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=output,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        order = {
            "command": list(launch.command),
            "folder": str(launch.folder),
            "env": launch.env,
            "console": launch.console,
            "dump": str(dump),
        }
        helper.stdin.write(json.dumps(order).encode("utf-8") + b"\n")
        helper.stdin.flush()
        answers: deque[dict] = deque()
        done = threading.Event()

        def listen():
            for line in helper.stdout:
                with contextlib.suppress(ValueError):
                    answers.append(json.loads(line))
            done.set()

        threading.Thread(target=listen, daemon=True).start()
        while True:
            last = done.is_set()
            self._read(running, reader)
            while answers:
                self._heard(running, answers.popleft())
            if last or self._closed:
                break
            if running._stop.wait(PACE):
                running._stop.clear()
                with contextlib.suppress(OSError):
                    helper.stdin.write(b"stop\n")
                    helper.stdin.flush()
        for stream in (helper.stdin, helper.stdout):
            with contextlib.suppress(OSError):
                stream.close()
        if self._closed:
            return
        helper.wait()
        if running.code is None and not running.failed and not running.note:
            raise OSError("the watching process ended")

    def _heard(self, running: Running, answer: dict):
        if "line" in answer:
            running.lines.append(answer["line"])
            self._tell(self.printed, running, [answer["line"]])
        elif "started" in answer:
            running.pid = answer["started"]
        elif "ended" in answer:
            running.code = answer["ended"]
        elif "crash" in answer:
            running.crash = _native_crash(running, answer["crash"])
        elif answer.get("failed") == NEEDS_ADMIN:
            self._as_administrator(running)
        elif "failed" in answer:
            running.failed, running.note = True, answer["text"]

    # crashes

    def _judge(self, running: Running):
        """How it ended, from everything that says something about it."""
        if running.failed or running.stopped or running.note or self._closed:
            return
        lines = list(running.lines)
        if running.crash is None or running.crash.alive:
            running.crash = self._find(running, lines)
        if running.crash is not None:
            self._report(running, running.crash, lines)

    def _find(self, running: Running, lines: list[str]) -> Crash | None:
        launch, code = running.launch, running.code or 0
        if not code:
            return None
        found = told_crash(launch.name, lines)
        if found is not None and (found.frames or not looks_crashed(code)):
            return found
        if not looks_crashed(code):
            return None
        if launch.kind in (NATIVE, MANAGED):
            program, seconds = Path(launch.command[0]), time.time() - running.started
            noted = windowslog.crash_of(program, running.pid, seconds, debugger.place_of)
            if noted is not None:
                return noted
        if code < 0 and sys.platform != "win32":
            with contextlib.suppress(ValueError):
                return Crash(launch.name, signal.strsignal(-code) or f"Signal {-code}")
        code &= 0xFFFFFFFF
        return found or Crash(launch.name, reason_of(code), f"0x{code:08X}")

    def _look_for_error(self, running: Running, after: int):
        found = told_crash(running.name, list(running.lines)[after:])
        if found is not None:
            running.crash = replace(found, alive=True)
            self._report(running, running.crash, list(running.lines))

    def _report(self, running: Running, crash: Crash, lines: list[str]):
        crash = replace(crash, lines=tuple(lines[-40:]))
        root = Path(running.root) if running.root else running.launch.folder
        running.crash = crash.in_real_folder(running.launch.copy, root)
        self._tell(self.crashed, running, running.crash)


def watches(launch: Launch) -> bool:
    """Whether a debugger looks for crashes. Other programs tell them by themselves."""
    return sys.platform == "win32" and launch.watch and launch.kind == NATIVE


def _native_crash(running: Running, found: dict) -> Crash:
    code, details = found["code"], tuple(found["details"])
    reason = reason_of(code, tuple(found["parameters"]))
    if code == CPP and details:
        # the type of the exception and its text say more than its number
        reason, details = details[0], details[1:]
    frames = tuple(Frame(**frame) for frame in found["frames"])
    return Crash(running.name, reason, f"0x{code:08X}", frames, dump=found["dump"], details=details)


class _Tail:
    """The new lines of a file that somebody else writes."""

    def __init__(self, path: Path):
        self.path = path
        self._at = 0
        self._rest = b""
        self._decode = decoder(locale.getpreferredencoding(False))

    def lines(self) -> list[str]:
        try:
            if self.path.stat().st_size <= self._at:
                return []
            with self.path.open("rb") as file:
                file.seek(self._at)
                data = file.read(MAX_READ)
        except OSError:
            return []
        self._at += len(data)
        if not data:
            return []
        *rows, self._rest = (self._rest + data).split(b"\n")
        if len(self._rest) > MAX_READ:
            rows, self._rest = [*rows, self._rest], b""
        return [self._decode(row.rstrip(b"\r")) for row in rows]

    def last(self) -> list[str]:
        """Everything that is left, also a line without an end."""
        rows = self.lines()
        rest, self._rest = self._rest, b""
        return [*rows, *([self._decode(rest)] if rest else [])]
