"""What is known about a program that crashed: why, where, and who called it. Reads what programs
for .NET and Python write when they end that way. No Qt here, and nothing is started."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .buildlog import Frame, Problem
from .dotnet import PLACE
from .testcopy import back

MAX_FRAMES = 60
MAX_LINES = 40
ACCESS, CPP, MANAGED = 0xC0000005, 0xE06D7363, 0xE0434352
# the reasons that a system names with a number
NAMES = {
    0x80000003: "Breakpoint",
    0xC0000005: "Access violation",
    0xC0000006: "A file could not be read into memory",
    0xC000001D: "Illegal instruction",
    0xC0000025: "An exception that cannot be continued",
    0xC000008C: "Array index out of range",
    0xC000008E: "Division by zero",
    0xC0000090: "Invalid floating-point operation",
    0xC0000091: "Floating-point overflow",
    0xC0000094: "Division by zero",
    0xC0000095: "Integer overflow",
    0xC0000096: "Privileged instruction",
    0xC00000FD: "Stack overflow",
    0xC0000135: "A DLL was not found",
    0xC0000138: "A DLL lacks a function by number",
    0xC0000139: "A DLL lacks a function",
    0xC0000142: "A DLL did not start",
    0xC0000374: "The heap is damaged",
    0xC0000409: "Stopped by a safety check",
    0xC0000417: "Invalid parameter for a function of the runtime",
    0xC0000420: "Assertion failed",
    0xC06D007E: "A delay loaded DLL was not found",
    0xC06D007F: "A delay loaded DLL lacks a function",
    CPP: "Unhandled C++ exception",
    MANAGED: "Unhandled .NET exception",
}
# what the safety check was about, from the first parameter of the exception
CHECKS = {
    2: "Damaged stack",
    3: "Damaged list",
    5: "Invalid argument",
    7: "The program called abort",
    10: "Call to an invalid address",
    17: "Pure virtual function called",
}


@dataclass(frozen=True)
class Crash:
    program: str
    reason: str
    code: str = ""
    frames: tuple[Frame, ...] = ()
    # the last lines that the program wrote
    lines: tuple[str, ...] = ()
    # a file for a debugger
    dump: str = ""
    # an error that the program survived
    alive: bool = False
    details: tuple[str, ...] = field(default=())

    def first_of(self, root: Path) -> Frame | None:
        """The innermost call in the code of a repository, which is where to look."""
        base = _plain(str(root)).rstrip("/") + "/"
        known = [frame for frame in self.frames if frame.path and frame.line]
        own = [frame for frame in known if _plain(frame.path).startswith(base)]
        return next(iter(own or known), None)

    def in_real_folder(self, copy: Path | None, root: Path) -> Crash:
        """With the paths of the repository instead of those of its test copy."""
        if copy is None:
            return self
        return replace(
            self,
            reason=back(self.reason, copy, root),
            frames=tuple(replace(f, path=back(f.path, copy, root)) for f in self.frames),
            lines=tuple(back(line, copy, root) for line in self.lines),
            details=tuple(back(line, copy, root) for line in self.details),
        )

    def problem(self, root: Path) -> Problem:
        """For the list of problems, at the line where the code of the repository was left."""
        frame = self.first_of(root)
        where = f" in {_short(frame.function)}" if frame is not None and frame.function else ""
        return Problem(
            "error",
            f"{self.reason}{where}",
            self.code,
            frame.path if frame else "",
            frame.line if frame else 0,
            source=self.program,
            details=self.details,
            calls=self.frames,
        )

    @property
    def summary(self) -> str:
        return f"{self.program} {'had an error' if self.alive else 'crashed'}"


def _plain(path: str) -> str:
    return path.replace("\\", "/").casefold()


def _short(function: str) -> str:
    return function.partition("(")[0].strip()


def reason_of(code: int, parameters: tuple[int, ...] = ()) -> str:
    """A code of Windows in words."""
    name = NAMES.get(code, f"Exception 0x{code:08X}")
    if code == ACCESS and len(parameters) >= 2:
        what = {0: "reading", 1: "writing", 8: "running"}.get(parameters[0], "using")
        return f"{name} {what} 0x{parameters[1]:X}"
    if code == 0xC0000409 and parameters:
        return CHECKS.get(parameters[0], name)
    return name


def looks_crashed(code: int) -> bool:
    """Whether a program ended by an exception and not by its own decision."""
    return code & 0xFFFFFFFF in NAMES or (code & 0xF0000000) == 0xC0000000 or code < 0


# Python

_TRACEBACK = "Traceback (most recent call last):"
_FILE = re.compile(r'^\s+File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<name>.+))?\s*$')
_ERROR = re.compile(r"^(?P<name>[A-Za-z_][\w.]*)(?:: (?P<text>.*))?$")


def python_crash(program: str, lines: list[str]) -> Crash | None:
    """The last error that Python wrote."""
    starts = [i for i, line in enumerate(lines) if line.rstrip().endswith(_TRACEBACK)]
    if not starts:
        return None
    frames, reason, rows = [], "", []
    for line in lines[starts[-1] + 1 :]:
        place = _FILE.match(line)
        if place:
            frames.append(Frame(place["name"] or "", place["path"], int(place["line"])))
        elif not line[:1].isspace() and line.strip():
            if reason and not _ERROR.match(line):
                rows.append(line.strip())
                continue
            if reason:
                break
            reason = line.strip()
    if not reason:
        return None
    return Crash(program, reason, frames=tuple(reversed(frames[-MAX_FRAMES:])), details=tuple(rows))


# .NET

_UNHANDLED = re.compile(
    r"^(?:Unhandled exception\.|Unhandled Exception:|Unbehandelte Ausnahme(?::|\.)|Exception Info:)"
    r"\s*(?P<text>\S.*)$",
    re.IGNORECASE,
)
_CALL = re.compile(r"^\s+(?:at|bei|à|en|in)\s+(?P<name>[^\s(]+(?:\s*\([^)]*\))?)")


def managed_crash(program: str, lines: list[str]) -> Crash | None:
    """The exception that ended a program for .NET, as it writes it or as Windows keeps it."""
    found = [(i, m) for i, line in enumerate(lines) if (m := _UNHANDLED.match(line.strip()))]
    if not found:
        return None
    start, match = found[-1]
    frames, details = [], []
    for line in lines[start + 1 :]:
        call = _CALL.match(line)
        if call:
            place = PLACE.search(line)
            frames.append(
                Frame(
                    call["name"],
                    place["path"].strip() if place else "",
                    int(place["line"]) if place else 0,
                )
            )
        elif line.strip() and not frames:
            details.append(line.strip())
        elif line.strip() and not line[:1].isspace():
            break
    return Crash(
        program,
        match["text"].strip(),
        frames=tuple(frames[:MAX_FRAMES]),
        details=tuple(details[:MAX_LINES]),
    )


def told_crash(program: str, lines: list[str]) -> Crash | None:
    """What a program itself says about its end."""
    return managed_crash(program, lines) or python_crash(program, lines)
