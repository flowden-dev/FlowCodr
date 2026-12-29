"""Keeps a build from taking the whole computer down.

Every build runs in a container of its own. On Windows this is a job object with a memory limit
that the system itself enforces: a compiler that asks for more gets an error instead of the
memory. The builder also watches how much memory is left for everything else, and ends all
programs of the build at once when it gets tight."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MB = 1024 * 1024
GB = 1024 * MB
# what a C++ compiler may need, to decide how many run at the same time
PER_COMPILER = 1.5 * GB
SMALLEST = 1.5 * GB
SHARES = (30, 90)
USUAL_SHARE = 70
MAX_JOBS = 64


@dataclass(frozen=True)
class Memory:
    total: int
    free: int
    # what programs may still reserve before Windows itself runs out
    promise: int


@dataclass(frozen=True)
class Allowance:
    """What a build may use."""

    memory: int
    jobs: int
    # less than this for everything else ends the build
    floor: int

    @property
    def text(self) -> str:
        return f"{self.memory / GB:.0f} GB"


def amount(size: float) -> str:
    return f"{size / GB:.1f} GB" if size >= GB else f"{size / MB:.0f} MB"


def allowance(
    memory: Memory, share: int = USUAL_SHARE, jobs: int = 0, cores: int | None = None
) -> Allowance:
    """The limit for a build that starts now. Memory other programs already use is not counted
    on, and some of the rest always stays free."""
    share = min(max(share, SHARES[0]), SHARES[1])
    floor = min(max(memory.total // 25, GB // 2), 2 * GB)
    limit = min(memory.total * share // 100, memory.free - floor)
    cores = cores or os.cpu_count() or 4
    # one core stays for the window and everything else
    most = max(1, cores - 1) if cores > 2 else cores
    found = min(jobs, MAX_JOBS) if jobs > 0 else min(most, int(max(limit, 0) // PER_COMPILER))
    return Allowance(max(int(limit), 0), max(1, found), int(floor))


def is_enough(allowed: Allowance) -> bool:
    return allowed.memory >= SMALLEST


if sys.platform == "win32":
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _native = ctypes.WinDLL("ntdll")

    CREATE_SUSPENDED = 0x4
    BELOW_NORMAL = 0x4000
    EXTENDED_LIMITS, PROCESS_LIST = 9, 3
    # priority class, no crash dialogs, memory of all programs together, end them with the job
    LIMIT_FLAGS = 0x20 | 0x400 | 0x200 | 0x2000

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("Basic", _BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.DWORD),
            ("MemoryLoad", wintypes.DWORD),
            ("TotalPhys", ctypes.c_uint64),
            ("AvailPhys", ctypes.c_uint64),
            ("TotalPageFile", ctypes.c_uint64),
            ("AvailPageFile", ctypes.c_uint64),
            ("TotalVirtual", ctypes.c_uint64),
            ("AvailVirtual", ctypes.c_uint64),
            ("AvailExtendedVirtual", ctypes.c_uint64),
        ]

    class _ProcessMemory(ctypes.Structure):
        _fields_ = [
            ("Size", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    def _declare(function, result, *arguments):
        function.restype, function.argtypes = result, arguments
        return function

    _create_job = _declare(
        _kernel.CreateJobObjectW, wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR
    )
    _set_job = _declare(
        _kernel.SetInformationJobObject,
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    _ask_job = _declare(
        _kernel.QueryInformationJobObject,
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _assign = _declare(
        _kernel.AssignProcessToJobObject, wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE
    )
    _end_job = _declare(_kernel.TerminateJobObject, wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
    _close = _declare(_kernel.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    _open = _declare(
        _kernel.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
    )
    _status = _declare(_kernel.GlobalMemoryStatusEx, wintypes.BOOL, ctypes.c_void_p)
    _used = _declare(
        _kernel.K32GetProcessMemoryInfo,
        wintypes.BOOL,
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    _resume = _declare(_native.NtResumeProcess, ctypes.c_long, wintypes.HANDLE)

    def memory() -> Memory:
        status = _MemoryStatus(Length=ctypes.sizeof(_MemoryStatus))
        if not _status(ctypes.byref(status)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Memory(status.TotalPhys, status.AvailPhys, status.AvailPageFile)

    class Container:
        """The programs of one build. They end together, whatever happens to this one."""

        def __init__(self, limit: int):
            self.limit = limit
            self.process: subprocess.Popen | None = None
            self._job = _create_job(None, None)
            if not self._job:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = _ExtendedLimits()
            limits.Basic.LimitFlags = LIMIT_FLAGS
            limits.Basic.PriorityClass = BELOW_NORMAL
            # a little more than the builder allows, so it notices first and can say why
            limits.JobMemoryLimit = limit + min(limit // 10, GB // 2)
            size = ctypes.sizeof(limits)
            if not _set_job(self._job, EXTENDED_LIMITS, ctypes.byref(limits), size):
                error = ctypes.WinError(ctypes.get_last_error())
                self.close()
                raise error

        def start(self, command: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
            """The program waits until it is inside, so nothing it starts can slip out."""
            flags = CREATE_SUSPENDED | BELOW_NORMAL | subprocess.CREATE_NO_WINDOW
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=flags,
            )
            handle = wintypes.HANDLE(int(process._handle))
            if not _assign(self._job, handle) or _resume(handle):
                error = ctypes.WinError(ctypes.get_last_error())
                process.kill()
                raise error
            self.process = process
            return process

        def _members(self) -> list[int]:
            class Members(ctypes.Structure):
                _fields_ = [
                    ("Assigned", wintypes.DWORD),
                    ("Listed", wintypes.DWORD),
                    ("Ids", ctypes.c_size_t * 1024),
                ]

            found = Members()
            size = ctypes.sizeof(found)
            if not _ask_job(self._job, PROCESS_LIST, ctypes.byref(found), size, None):
                return []
            return list(found.Ids[: found.Listed])

        def usage(self) -> int:
            """The memory all programs of the build have reserved right now."""
            total = 0
            for number in self._members():
                handle = _open(0x1000, False, number)
                if not handle:
                    continue
                info = _ProcessMemory(Size=ctypes.sizeof(_ProcessMemory))
                if _used(handle, ctypes.byref(info), info.Size):
                    total += max(info.PrivateUsage, info.PagefileUsage)
                _close(handle)
            return total

        def peak(self) -> int:
            limits = _ExtendedLimits()
            size = ctypes.sizeof(limits)
            if not _ask_job(self._job, EXTENDED_LIMITS, ctypes.byref(limits), size, None):
                return 0
            return limits.PeakJobMemoryUsed

        def kill(self):
            if self._job:
                _end_job(self._job, 1)

        def close(self):
            job, self._job = self._job, None
            if job:
                _close(job)

else:

    def memory() -> Memory:
        found = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            name, _, rest = line.partition(":")
            found[name] = int(rest.split()[0]) * 1024
        free = found.get("MemAvailable", found.get("MemFree", 0))
        return Memory(found["MemTotal"], free, free + found.get("SwapFree", 0))

    class Container:
        """The same for development on other systems, where only watching limits the memory."""

        def __init__(self, limit: int):
            self.limit = limit
            self.process: subprocess.Popen | None = None
            self._peak = 0

        def start(self, command: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
            self.process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            return self.process

        def usage(self) -> int:
            total = 0
            for folder in Path("/proc").glob("[0-9]*"):
                try:
                    fields = (folder / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
                except (OSError, IndexError):
                    continue
                if self.process is not None and int(fields[3]) == self.process.pid:
                    total += int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
            self._peak = max(self._peak, total)
            return total

        def peak(self) -> int:
            return self._peak

        def kill(self):
            if self.process is not None:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass

        def close(self):
            self.kill()
