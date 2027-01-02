"""Understands the output of MSBuild, the Microsoft compiler and the linker."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import PureWindowsPath

MAX_LINES = 20_000
MAX_PROBLEMS = 1_000
MAX_DETAILS = 12

_PREFIX = re.compile(r"^\s*\d+(?::\d+)?>")
_PROBLEM = re.compile(
    r"^(?P<origin>.*?)\s*:\s*(?:(?:Command line|Befehlszeilen)\s*|[\w ]*?\b(?:fatal|schwerwiegender)\s+)?"
    r"(?P<kind>error|warning|Fehler|Warnung)\s*(?P<code>[A-Z]{1,8}\d{1,6}|(?-i:[A-Z]{4,14}))?\s*:\s*"
    r"(?P<text>.*)$",
    re.IGNORECASE,
)
_NOTE = re.compile(
    r"^(?P<origin>.*?)\s*:\s*(?:note|message|Hinweis)\s*:\s*(?P<text>.*)$", re.IGNORECASE
)
_PLACE = re.compile(r"^(?P<path>.*?)\s*\((?P<line>\d+)(?:[,-](?P<column>\d+))?(?:[,-]\d+)*\)$")
_PROJECT = re.compile(r"\s*\[(?P<project>[^\[\]]+?proj)(?:::[^\]]*)?\]\s*$", re.IGNORECASE)
_OUTPUT = re.compile(r"^(?P<project>[^\\/:*?\"<>|]+?)\.\w*proj -> (?P<path>.+)$", re.IGNORECASE)
_SOURCE = re.compile(
    r"^[^\\/:*?\"<>|]+\.(?:c|cc|cpp|cxx|c\+\+|ixx|cppm|asm|rc|idl|hlsl)$", re.IGNORECASE
)
# the compiler or linker itself had no memory left
OUT_OF_MEMORY = {"C1060", "C1002", "C1076", "C3859", "LNK1102", "LNK1171", "D8040"}
# the same in the words of other languages and tools
_NO_MEMORY = re.compile(
    r"\bMemoryError\b|\bOutOfMemoryException\b|\bstd::bad_alloc\b|virtual memory exhausted"
    r"|cannot allocate memory|memory allocation of \d+ bytes failed|not enough memory"
    r"|insufficient memory|out of (?:heap|memory)\b",
    re.IGNORECASE,
)
# these stand for other problems that the log names as well
_FOLLOWING = {"MSB6006", "MSB3073", "LNK1120"}


@dataclass(frozen=True)
class Frame:
    """One call, the innermost one first in every stack."""

    function: str = ""
    path: str = ""
    line: int = 0
    module: str = ""
    offset: int = 0

    @property
    def place(self) -> str:
        name = PureWindowsPath(self.path).name
        return f"{name}:{self.line}" if name and self.line else name

    def as_text(self) -> str:
        name = self.function or (f"{self.module} + 0x{self.offset:X}" if self.module else "?")
        if self.path:
            return f"{name}  {self.path}({self.line})"
        return f"{name}  {self.module}" if self.function and self.module else name


@dataclass(frozen=True)
class Problem:
    kind: str
    text: str
    code: str = ""
    path: str = ""
    line: int = 0
    column: int = 0
    # the program that said it when it was not about a file, such as LINK
    source: str = ""
    project: str = ""
    details: tuple[str, ...] = ()
    # those that led to a crash, the innermost first
    calls: tuple[Frame, ...] = ()
    # a warning that was not there before the last patch
    fresh: bool = False

    @property
    def name(self) -> str:
        return PureWindowsPath(self.path).name if self.path else self.source

    @property
    def where(self) -> str:
        return f"{self.name}:{self.line}" if self.line else self.name

    def as_text(self) -> str:
        place = self.path or self.source
        if self.line:
            place += f"({self.line}{f',{self.column}' if self.column else ''})"
        head = f"{place}: " if place else ""
        code = f" {self.code}" if self.code else ""
        calls = (call.as_text() for call in self.calls)
        return "\n".join((f"{head}{self.kind}{code}: {self.text}", *self.details, *calls))


@dataclass
class Reader:
    """Takes the output line by line and keeps what matters."""

    known: frozenset[str] = frozenset()
    problems: list[Problem] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    compiled: int = 0
    # the file the compiler named last
    file: str = ""
    phase: str = "Building"
    dropped: int = 0
    # the names of all files that were compiled, in small letters
    sources: set[str] = field(default_factory=set)
    _seen: set = field(default_factory=set)
    _open: bool = False

    @property
    def errors(self) -> int:
        return sum(p.kind == "error" for p in self.problems)

    @property
    def warnings(self) -> int:
        return sum(p.kind == "warning" for p in self.problems)

    def feed(self, raw: str) -> str:
        """Add a line. Returns it as it is shown, without the prefix of parallel projects."""
        line = _PREFIX.sub("", raw.rstrip()).replace("\0", "")
        if len(self.lines) < MAX_LINES:
            self.lines.append(line)
        else:
            self.dropped += 1
        text = line.strip()
        if not text:
            self._open = False
            return line
        self._understand(line, text)
        return line

    def _understand(self, line: str, text: str):
        if _SOURCE.match(text) and (not self.known or text.casefold() in self.known):
            self.compiled += 1
            self.sources.add(text.casefold())
            self.file, self.phase, self._open = text, "Compiling", False
            return
        project = _PROJECT.search(text)
        body = text[: project.start()] if project else text
        found = _PROBLEM.match(body) if len(body) < 8000 else None
        if found and _plausible(found["origin"], bool(found["code"])):
            self._add(found, project["project"] if project else "")
            return
        note = _NOTE.match(body) if self._open and len(body) < 8000 else None
        if note:
            self._attach(body)
            return
        if self._open and line[:6].isspace():
            self._attach(body)
            return
        self._open = False
        made = _OUTPUT.match(text)
        if made:
            self.outputs.append(made["path"].strip())
            self.phase = "Building"
        elif re.match(r"(?:Generating code|Code wird generiert)\b", text, re.IGNORECASE):
            self.phase = "Linking"

    def _add(self, found, project: str):
        origin = found["origin"].strip()
        place = _PLACE.match(origin)
        path, line, column, source = "", 0, 0, ""
        if place:
            path, line, column = place["path"], int(place["line"]), int(place["column"] or 0)
        elif re.search(r"[\\/]", origin) or re.search(r"\.\w{1,4}$", origin):
            path = origin
        else:
            source = origin
        kind = "error" if found["kind"].casefold() in ("error", "fehler") else "warning"
        problem = Problem(
            kind, found["text"].strip(), found["code"] or "", path, line, column, source, project
        )
        key = _key(problem)
        # MSBuild repeats every problem in its summary, and headers repeat theirs in each file
        self._open = key not in self._seen and len(self.problems) < MAX_PROBLEMS
        if self._open:
            self._seen.add(key)
            self.problems.append(problem)

    def _attach(self, text: str):
        last = self.problems[-1]
        if len(last.details) < MAX_DETAILS:
            fields = {**vars(last), "details": (*last.details, f"  {text}")}
            self.problems[-1] = Problem(**fields)

    def forget_errors(self, start: int):
        """Before the same is built again. Files that are done do not repeat their warnings."""
        for problem in self.problems[start:]:
            if problem.kind == "error":
                self._seen.discard(_key(problem))
        self.problems[start:] = [p for p in self.problems[start:] if p.kind == "warning"]
        self.file, self._open = "", False

    def ran_out_of_memory(self) -> bool:
        return any(p.code in OUT_OF_MEMORY for p in self.problems)


def says_memory(lines: Iterable[str]) -> bool:
    return any(_NO_MEMORY.search(line) for line in lines)


def _key(problem: Problem) -> tuple:
    place = problem.path.casefold(), problem.line, problem.column
    return (problem.kind, problem.code, *place, problem.text)


def _plausible(origin: str, coded: bool) -> bool:
    """Texts such as "0 Error(s)" or a comment with the word are no problems."""
    origin = origin.strip()
    if not origin or len(origin) > 500:
        return False
    return coded or bool(_PLACE.match(origin)) or bool(re.search(r"[\\/]|\.\w{1,4}$", origin))


def causes(problems: list[Problem]) -> list[Problem]:
    """Errors worth reading, without those that only say that something else failed."""
    errors = [p for p in problems if p.kind == "error"]
    real = [p for p in errors if p.code not in _FOLLOWING]
    return real or errors


def decoder(fallback: str):
    """Decodes a line of output. MSBuild and the tools it starts do not agree on an encoding."""

    def decode(data: bytes) -> str:
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode(fallback, "replace")

    return decode
