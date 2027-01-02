"""One file of a patch, ready for the checks of the review: its changed lines with their numbers,
and its whole text on both sides where it is known. No Qt here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property

from .symbols import CodeFile, family

_HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# a file above this is only looked at line by line
MAX_TEXT = 2 * 1024 * 1024

Lines = tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Hunk:
    """The numbers of the lines that one piece of a patch removes and adds."""

    old_lines: tuple[int, ...]
    new_lines: tuple[int, ...]


@dataclass(frozen=True)
class Changed:
    old: str | None
    new: str | None
    raw: bytes
    binary: bool = False
    before: bytes | None = None
    after: bytes | None = None

    @property
    def path(self) -> str:
        return self.new or self.old or ""

    @cached_property
    def _read(self) -> tuple[Lines, Lines, tuple[Hunk, ...], tuple[frozenset[int], frozenset[int]]]:
        if self.binary:
            return (), (), (), (frozenset(), frozenset())
        removed: list[tuple[int, str]] = []
        added: list[tuple[int, str]] = []
        hunks: list[Hunk] = []
        old = new = old_left = new_left = 0
        here: tuple[list[int], list[int]] = [], []
        empty: tuple[set[int], set[int]] = set(), set()

        def finish():
            if here[0] or here[1]:
                hunks.append(Hunk(tuple(here[0]), tuple(here[1])))

        for line in self.raw.split(b"\n"):
            if old_left > 0 or new_left > 0:
                sign = line[:1]
                if sign == b"-":
                    removed.append((old, _text(line)))
                    here[0].append(old)
                    old, old_left = old + 1, old_left - 1
                elif sign == b"+":
                    added.append((new, _text(line)))
                    here[1].append(new)
                    new, new_left = new + 1, new_left - 1
                elif sign != b"\\":
                    if here[0] or here[1]:
                        # lines that stay separate two places of the same piece
                        finish()
                        here = [], []
                    if not line.strip():
                        empty[0].add(old)
                        empty[1].add(new)
                    old, new, old_left, new_left = old + 1, new + 1, old_left - 1, new_left - 1
                continue
            if match := _HUNK.match(line):
                finish()
                here = [], []
                old, new = int(match[1]), int(match[3])
                old_left = int(match[2]) if match[2] is not None else 1
                new_left = int(match[4]) if match[4] is not None else 1
        finish()
        return tuple(removed), tuple(added), tuple(hunks), tuple(map(frozenset, empty))

    @property
    def removed(self) -> Lines:
        return self._read[0]

    @property
    def added(self) -> Lines:
        return self._read[1]

    @property
    def hunks(self) -> tuple[Hunk, ...]:
        """Every place that changed. Lines that stay lie between two of them."""
        return self._read[2]

    @property
    def empty(self) -> tuple[frozenset[int], frozenset[int]]:
        """The numbers of empty lines that stay, before and after the patch."""
        return self._read[3]

    @cached_property
    def _codes(self) -> tuple[CodeFile | None, CodeFile | None]:
        return tuple(
            _code_file(path, content, lines)
            for path, content, lines in (
                (self.old, self.before, self.removed),
                (self.new, self.after, self.added),
            )
        )

    def code(self, after: bool) -> CodeFile | None:
        """A side as code. None when it is no code, or its text is not known."""
        return self._codes[after]


def _text(line: bytes) -> str:
    raw = line[1:].removesuffix(b"\r")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def text_of(content: bytes | None) -> str:
    """The text of a file with the line ends that the other code expects."""
    if not content or len(content) > MAX_TEXT:
        return ""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", "replace")
    elif b"\0" in content[:8000]:
        return ""
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", "replace")
    return text.replace("\r\n", "\n")


def _code_file(path: str | None, content: bytes | None, lines: Lines) -> CodeFile | None:
    if path is None or not lines or not family(path):
        return None
    text = text_of(content)
    if not text or text.count("\n") + 1 < lines[-1][0]:
        # it is not the text that belongs to the patch
        return None
    return CodeFile(path, text)
