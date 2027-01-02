"""Helper processes for work that is plain Python.

Python runs one thread at a time, so comparing and coloring a file in a thread makes the window
stutter. In a process of its own it does not. The helpers are optional: when none can be started,
the same work runs in the thread that asked for it."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import os
import pickle
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import cancel

FLAG = "--helper"
READY = b"flowcodr-helper-1"
START_LIMIT = 30.0
MAX_STARTS = 6
LENGTH = struct.Struct("<Q")
log = logging.getLogger("flowcodr")


class HelperGone(Exception):
    """The process ended or never answered."""


class HelperCrashed(HelperGone):
    """The process ended while it worked."""


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG]
    # the same copy of the package as this process, no matter how it was started
    home = str(Path(__file__).resolve().parents[1])
    code = f"import sys; sys.path.insert(0, {home!r}); from flowcodr.helpers import serve; serve()"
    return [sys.executable, "-P", "-c", code]


def _read(stream) -> bytes | None:
    size = stream.read(LENGTH.size)
    if len(size) < LENGTH.size:
        return None
    (length,) = LENGTH.unpack(size)
    data = stream.read(length)
    return data if len(data) == length else None


def _write(stream, data: bytes):
    stream.write(LENGTH.pack(len(data)))
    stream.write(data)
    stream.flush()


# inside the helper


def _tasks() -> dict:
    from .comparison import compared, pictures_of
    from .excerpt import built
    from .study import studied

    return {"compare": compared, "pictures": pictures_of, "excerpt": built, "study": studied}


def serve():
    """Answer requests until the window closes its end of the pipe."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == "nt":
        import msvcrt

        for descriptor in (0, 1):
            msvcrt.setmode(descriptor, os.O_BINARY)
    source = os.fdopen(os.dup(0), "rb")
    target = os.fdopen(os.dup(1), "wb")
    # nothing else may write into the answers
    with open(os.devnull, "w") as nothing:
        os.dup2(nothing.fileno(), 1)
    tasks = _tasks()
    try:
        _write(target, READY)
        while (request := _read(source)) is not None:
            try:
                name, arguments = pickle.loads(request)
                answer = (True, tasks[name](*arguments))
            except Exception as exc:
                answer = (False, f"{type(exc).__name__}: {exc}")
            _write(target, pickle.dumps(answer, pickle.HIGHEST_PROTOCOL))
    except (OSError, EOFError):
        pass


# inside the window


class Helper:
    def __init__(self):
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(
            command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **options,
        )

    def greet(self):
        """Wait until it can work. A helper that hangs is ended."""
        watchdog = threading.Timer(START_LIMIT, self.process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            if _read(self.process.stdout) != READY:
                raise HelperGone("The helper did not start.")
        except OSError as exc:
            raise HelperGone(str(exc)) from exc
        finally:
            watchdog.cancel()

    def ask(self, name: str, arguments: tuple):
        try:
            _write(self.process.stdin, pickle.dumps((name, arguments), pickle.HIGHEST_PROTOCOL))
            answer = _read(self.process.stdout)
        except (OSError, ValueError) as exc:
            raise HelperGone(str(exc)) from exc
        if answer is None:
            raise HelperCrashed("The helper ended.")
        return pickle.loads(answer)

    def end(self):
        with contextlib.suppress(OSError):
            self.process.kill()
        for stream in (self.process.stdin, self.process.stdout):
            with contextlib.suppress(OSError, ValueError):
                stream.close()
        with contextlib.suppress(subprocess.SubprocessError):
            self.process.wait(5)


class Turn:
    """A place in the queue. Work ahead of time gives way until somebody waits for it."""

    def __init__(self, urgent: bool = True):
        self.urgent = urgent


class Helpers:
    """A few helpers that are shared by all patch tabs."""

    def __init__(self, count: int = 0):
        self.count = count or (2 if (os.cpu_count() or 1) > 2 else 1)
        self._changed = threading.Condition()
        self._starting: set[Helper] = set()
        self._ready: set[Helper] = set()
        self._free: list[Helper] = []
        self._queue: list[Turn] = []
        self._starts = 0
        self._stopped = False

    def start(self):
        for _ in range(self.count):
            self._spawn()

    def _spawn(self):
        with self._changed:
            if self._stopped or self._starts >= MAX_STARTS + self.count:
                return
            self._starts += 1
        threading.Thread(target=self._prepare, name="helper-start", daemon=True).start()

    def _prepare(self):
        helper = None
        try:
            helper = Helper()
            with self._changed:
                self._starting.add(helper)
            helper.greet()
        except (HelperGone, OSError, ValueError) as exc:
            if not self._stopped:
                log.warning("Helper process: %s", exc)
            if helper is not None:
                self._drop(helper)
            return
        with self._changed:
            self._starting.discard(helper)
            if not self._stopped:
                self._ready.add(helper)
                self._free.append(helper)
                self._changed.notify_all()
                return
        helper.end()

    def _drop(self, helper: Helper):
        with self._changed:
            self._starting.discard(helper)
            self._ready.discard(helper)
            self._changed.notify_all()
        helper.end()

    @property
    def ready(self) -> int:
        with self._changed:
            return len(self._ready)

    def _take(self, turn: Turn) -> Helper | None:
        """A free helper, or None when none is up."""
        with self._changed:
            self._queue.append(turn)
            try:
                while self._ready and not self._stopped:
                    if self._free and (turn.urgent or self._spare()):
                        return self._free.pop()
                    self._changed.wait(0.05)
                    cancel.check()
                return None
            finally:
                self._queue.remove(turn)
                self._changed.notify_all()

    def _spare(self) -> bool:
        """Work ahead of time leaves one helper free, and never overtakes."""
        waiting = any(turn.urgent for turn in self._queue)
        return not waiting and (len(self._free) > 1 or len(self._ready) == 1)

    def run(self, name: str, *arguments, turn: Turn | None = None):
        """The answer of a helper. Raises HelperGone when the caller has to do it itself."""
        helper = self._take(turn or Turn())
        if helper is None:
            raise HelperGone("No helper is running.")
        try:
            good, value = helper.ask(name, arguments)
        except (HelperGone, pickle.PickleError, EOFError, AttributeError, ImportError) as exc:
            self._drop(helper)
            self._spawn()
            if isinstance(exc, HelperGone):
                raise
            raise HelperGone(str(exc)) from exc
        with self._changed:
            if helper in self._ready:
                self._free.append(helper)
            self._changed.notify_all()
        if not good:
            raise HelperGone(value)
        return value

    def stop(self):
        with self._changed:
            self._stopped = True
            helpers = self._starting | self._ready
            self._starting, self._ready = set(), set()
            self._free.clear()
            self._changed.notify_all()
        for helper in helpers:
            helper.end()


_shared: Helpers | None = None


def start(count: int = 0) -> Helpers:
    global _shared
    if _shared is None:
        _shared = Helpers(count)
        _shared.start()
    return _shared


def stop():
    global _shared
    if _shared is not None:
        _shared.stop()
        _shared = None


def up() -> bool:
    return _shared is not None and _shared.ready > 0


def wait_ready(seconds: float = START_LIMIT) -> bool:
    """For tests and measurements: whether every helper is up."""
    deadline = time.monotonic() + seconds
    while _shared is not None and time.monotonic() < deadline:
        if _shared.ready >= _shared.count:
            return True
        time.sleep(0.01)
    return False


def _careful(work, problem: HelperGone):
    """A picture that ended a helper would end the window too, so it is not opened again."""
    from .pictures import is_picture

    crashed = isinstance(problem, HelperCrashed) and is_picture(work.path)
    return dataclasses.replace(work, draws=False) if crashed else work


def pictures(work, turn: Turn | None = None):
    """Another page of a picture, from a helper if there is one."""
    from .comparison import pictures_of

    shared = _shared
    if shared is not None:
        try:
            return shared.run("pictures", work, turn=turn)
        except HelperGone as exc:
            cancel.check()
            work = _careful(work, exc)
    return pictures_of(work)


def excerpt(work):
    """The changed lines of a commit, from a helper if there is one."""
    from .excerpt import built

    shared = _shared
    if shared is not None:
        try:
            return shared.run("excerpt", work)
        except HelperGone as exc:
            log.info("Changed lines here: %s", exc)
            cancel.check()
    return built(work)


def study(work):
    """What the review finds out about a whole patch, from a helper if there is one."""
    from .study import studied

    shared = _shared
    if shared is not None:
        try:
            return shared.run("study", work, turn=Turn(urgent=False))
        except HelperGone as exc:
            log.info("Studying the patch here: %s", exc)
            cancel.check()
    return studied(work)


def compare(work, turn: Turn | None = None):
    """The comparison of one file, from a helper if there is one."""
    from .comparison import compared

    shared = _shared
    if shared is not None:
        try:
            return shared.run("compare", work, turn=turn)
        except HelperGone as exc:
            log.info("Comparing %s here: %s", work.path, exc)
            cancel.check()
            work = _careful(work, exc)
    return compared(work)
