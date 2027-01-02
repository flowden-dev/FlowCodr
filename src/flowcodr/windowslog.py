"""What Windows itself noted about a program that crashed. For programs that no debugger watched,
and for those of .NET, whose exceptions are written there with all calls."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree

from .crash import Crash, Frame, managed_crash, reason_of

# the notes appear a moment after the program ended
TRIES, PAUSE = 5, 0.6
LIMIT = 10
_SPACE = "{http://schemas.microsoft.com/win/2004/08/events/event}"


def crash_of(
    program: Path,
    pid: int,
    seconds: float,
    place: Callable[[str, int], Frame | None] = lambda *_: None,
) -> Crash | None:
    """The newest note about a program that ran for the last `seconds`. `place` finds the
    function for an address in a module."""
    if sys.platform != "win32":
        return None
    for attempt in range(TRIES):
        if attempt:
            time.sleep(PAUSE)
        found = read(_query(seconds + 10), program, pid, place)
        if found is not None:
            return found
    return None


def _query(seconds: float) -> str:
    since = f"TimeCreated[timediff(@SystemTime) <= {int(seconds * 1000)}]"
    wanted = (
        "(Provider[@Name='.NET Runtime'] and EventID=1026) or "
        "(Provider[@Name='Application Error'] and EventID=1000)"
    )
    command = ["wevtutil.exe", "qe", "Application", f"/q:*[System[({wanted}) and {since}]]"]
    command += ["/rd:true", f"/c:{LIMIT}", "/f:xml", "/e:events"]
    try:
        answer = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logging.getLogger("flowcodr").info("Event log: %s", exc)
        return ""
    return answer.stdout.decode("utf-8", "replace")


def read(text: str, program: Path, pid: int, place=lambda *_: None) -> Crash | None:
    """The crash of one program in the notes, the one with the calls first."""
    try:
        events = ElementTree.fromstring(text or "<events/>")
    except ElementTree.ParseError:
        return None
    native = None
    for event in events.iter(f"{_SPACE}Event"):
        number = event.findtext(f"{_SPACE}System/{_SPACE}EventID")
        data = [item.text or "" for item in event.iter(f"{_SPACE}Data")]
        if number == "1026" and data:
            lines = data[0].replace("\r\n", "\n").split("\n")
            named = lines[0].partition(":")[2].strip().casefold()
            if named in (program.name.casefold(), str(program).casefold()):
                found = managed_crash(program.stem, lines)
                if found is not None:
                    return found
        elif number == "1000" and native is None and len(data) >= 12:
            native = _native(program, pid, data, place)
    return native


def _native(program: Path, pid: int, data: list[str], place) -> Crash | None:
    try:
        code, offset, number = (int(text, 16) for text in data[6:9])
    except ValueError:
        return None
    if number != pid or data[0].casefold() != program.name.casefold():
        return None
    module = PureWindowsPath(data[11]).name or data[3]
    frame = place(data[11], offset) or Frame(module=module, offset=offset)
    return Crash(program.stem, reason_of(code), f"0x{code:08X}", (frame,))
