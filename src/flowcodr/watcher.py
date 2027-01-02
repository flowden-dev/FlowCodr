"""Knows in which repositories a file was written, so the others need not be read again.

`git status` looks at every file of a repository. With many repositories that is most of the
work, and nearly always nothing changed. Windows tells about changes below a folder, one thread
listens for all of them, and every change moves the number of its repository on.

Without an answer from Windows, such as for a network drive, there is no number, and then the
repository is read like before."""

from __future__ import annotations

import logging
import queue
import struct
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Iterable
from pathlib import Path

from .storage import path_key

# every folder needs some memory of the system
MOST = 400
BUFFER = 16 * 1024
# the objects of Git come with a fetch and say nothing about files or branches
QUIET = (".git\\objects\\", ".git\\lfs\\", ".git\\fsmonitor")
log = logging.getLogger("flowcodr")


def changed_names(data: bytes) -> list[str]:
    """The names in an answer of ReadDirectoryChangesW."""
    names, at = [], 0
    while at + 12 <= len(data):
        step, _, size = struct.unpack_from("<III", data, at)
        names.append(data[at + 12 : at + 12 + size].decode("utf-16-le", "replace"))
        if not step:
            break
        at += step
    return names


def matters(names: list[str]) -> bool:
    """Whether one of the changes can be seen in a repository. None at all means that there were
    too many to name them."""
    return not names or any(not name.casefold().startswith(QUIET) for name in names)


class Watcher:
    """The numbers of the repositories. Without a `source` nothing is ever known."""

    def __init__(self, source=None):
        self._numbers: dict[str, int] = {}
        # a number from an earlier time must never look like a later one
        self._next = 0
        self._lock = threading.Lock()
        self._source = source if source is not None else _for_this_system()
        if self._source is not None:
            self._source.start(self)

    def watch(self, roots: Iterable[str]):
        """Listen to exactly these repositories. Returns at once."""
        if self._source is None:
            return
        wanted = {path_key(root): str(root) for root in list(roots)[:MOST]}
        with self._lock:
            for key in self._numbers.keys() - wanted.keys():
                del self._numbers[key]
        self._source.watch(wanted)

    def number(self, root) -> int | None:
        """Another number than before means that something was written. None: nobody knows."""
        with self._lock:
            return self._numbers.get(path_key(root))

    def close(self):
        if self._source is not None:
            self._source.close()
            self._source = None
        with self._lock:
            self._numbers.clear()

    # called by the source, in its own thread

    def began(self, key: str):
        with self._lock:
            self._next += 1_000_000
            self._numbers[key] = self._next

    def moved(self, key: str):
        with self._lock:
            if key in self._numbers:
                self._numbers[key] += 1

    def lost(self, key: str):
        with self._lock:
            self._numbers.pop(key, None)


def _for_this_system():
    return _Windows() if sys.platform == "win32" else None


class _Windows:
    """One completion port for all folders."""

    def start(self, watcher: Watcher):
        import ctypes
        from ctypes import wintypes

        self.watcher = watcher
        self.ctypes = ctypes

        class Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_void_p),
                ("InternalHigh", ctypes.c_void_p),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        self.Overlapped = Overlapped
        self.size_type = wintypes.DWORD
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CreateFileW.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        kernel.CreateIoCompletionPort.restype = wintypes.HANDLE
        kernel.CreateIoCompletionPort.argtypes = (
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.c_size_t,
            wintypes.DWORD,
        )
        kernel.ReadDirectoryChangesW.argtypes = (
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        kernel.GetQueuedCompletionStatus.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.DWORD,
        )
        kernel.PostQueuedCompletionStatus.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_size_t,
            ctypes.c_void_p,
        )
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CancelIoEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        kernel.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
        self.nothing = wintypes.HANDLE(-1).value
        self.port = kernel.CreateIoCompletionPort(self.nothing, None, 0, 1)
        self.orders: queue.SimpleQueue = queue.SimpleQueue()
        # by a number that Windows gives back: the key of a repository, its handle, the buffer
        self.open: dict[int, tuple] = {}
        self.count = 0
        # Windows may write into the buffer of a closed handle for a moment
        self.gone: deque = deque(maxlen=50)
        self.ended = False
        self.thread = threading.Thread(target=self._work, name="watcher", daemon=True)
        self.thread.start()

    def watch(self, wanted: dict[str, str]):
        self.orders.put(wanted)
        self._wake()

    def close(self):
        self.ended = True
        self._wake()
        self.thread.join(3)

    def _wake(self):
        self.kernel.PostQueuedCompletionStatus(self.port, 0, 0, None)

    def _work(self):
        ctypes, kernel = self.ctypes, self.kernel
        size, number, place = self.size_type(), ctypes.c_size_t(), ctypes.c_void_p()
        try:
            if not self._hears_deep():
                log.info("This system does not tell about changes in subfolders")
                return
            while not self.ended:
                done = kernel.GetQueuedCompletionStatus(
                    self.port,
                    ctypes.byref(size),
                    ctypes.byref(number),
                    ctypes.byref(place),
                    0xFFFFFFFF,
                )
                if not number.value:
                    if not done and place.value is None:
                        return
                    self._take_orders()
                elif number.value in self.open:
                    self._heard(number.value, bool(done), size.value)
        except Exception:
            log.exception("Watching the repositories")
        finally:
            for at in list(self.open):
                self._end(at)
            kernel.CloseHandle(self.port)

    def _hears_deep(self) -> bool:
        """Writes a file two folders down and waits for the answer. Some systems that stand in
        for Windows only tell about the first level, and then nothing may be trusted."""
        ctypes, kernel = self.ctypes, self.kernel
        size, number, place = self.size_type(), ctypes.c_size_t(), ctypes.c_void_p()
        with tempfile.TemporaryDirectory(
            prefix="flowcodr-watch-", ignore_cleanup_errors=True
        ) as folder:
            deep = Path(folder).resolve() / "one" / "two"
            deep.mkdir(parents=True)
            at = self._open(str(deep.parent.parent))
            if not at:
                return False
            (deep / "file").write_bytes(b"1")
            heard, until = False, time.monotonic() + 2
            while not heard and time.monotonic() < until and not self.ended:
                done = kernel.GetQueuedCompletionStatus(
                    self.port,
                    ctypes.byref(size),
                    ctypes.byref(number),
                    ctypes.byref(place),
                    250,
                )
                if done and number.value == at:
                    names = changed_names(self.open[at][2].raw[: size.value])
                    heard = any(name.casefold().startswith("one\\two\\") for name in names)
                    self._listen(at)
            self._end(at)
        # what was ordered meanwhile
        self._wake()
        return heard

    def _take_orders(self):
        wanted = None
        while True:
            try:
                wanted = self.orders.get_nowait()
            except queue.Empty:
                break
        if wanted is None:
            return
        have = {entry[0]: at for at, entry in self.open.items()}
        for key in have.keys() - wanted.keys():
            self._end(have[key])
        for key in wanted.keys() - have.keys():
            self._begin(key, wanted[key])

    def _begin(self, key: str, root: str):
        if self._open(root, key):
            self.watcher.began(key)

    def _open(self, root: str, key: str = "") -> int:
        """Start to listen. Returns the number of the folder, or 0."""
        kernel, ctypes = self.kernel, self.ctypes
        drive = root[:3] if root[1:3] == ":\\" else ""
        # others do not tell reliably, and a handle would keep a stick from being removed
        if not drive or kernel.GetDriveTypeW(drive) != 3:
            return 0
        # list folders, shared with everybody, also for deleting
        handle = kernel.CreateFileW(root, 1, 7, None, 3, 0x42000000, None)
        if handle in (None, self.nothing):
            return 0
        self.count = at = self.count + 1
        buffer, overlapped = ctypes.create_string_buffer(BUFFER), self.Overlapped()
        self.open[at] = key, handle, buffer, overlapped
        if not kernel.CreateIoCompletionPort(handle, self.port, at, 0) or not self._listen(at):
            self._end(at)
            return 0
        return at

    def _listen(self, at: int) -> bool:
        _, handle, buffer, overlapped = self.open[at]
        # names of files and folders, sizes and times of writing
        return bool(
            self.kernel.ReadDirectoryChangesW(
                handle, buffer, BUFFER, True, 0x1B, None, self.ctypes.byref(overlapped), None
            )
        )

    def _heard(self, at: int, done: bool, size: int):
        key, _, buffer, _ = self.open[at]
        if not done:
            self._end(at)
            return
        if matters(changed_names(buffer.raw[:size]) if size else []):
            self.watcher.moved(key)
        if not self._listen(at):
            self._end(at)

    def _end(self, at: int):
        key, handle, buffer, overlapped = self.open.pop(at)
        self.watcher.lost(key)
        self.kernel.CancelIoEx(handle, None)
        self.kernel.CloseHandle(handle)
        self.gone.append((buffer, overlapped))
