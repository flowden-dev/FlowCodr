"""Lines of code in a compact form.

A file on screen has thousands of lines with ten colored words each. As single objects they would
fill the memory and make Python look at every one of them whenever it cleans up, which stops the
window. So a side of a comparison is one text and a few arrays, and a line is made when somebody
asks for it."""

from __future__ import annotations

from array import array
from collections.abc import Iterable, Sequence
from itertools import accumulate
from typing import NamedTuple

from .theme import SyntaxStyle

KINDS = ("equal", "removed", "added", "gap")
EQUAL, REMOVED, ADDED, GAP = range(4)

# (start, length, color, bold, italic) for some characters of a line
Span = tuple[int, int, str, bool, bool]
Look = tuple[str, bool, bool]
# every color of the code. A span stores the position in this list, in every process the same
LOOKS: tuple[Look, ...] = tuple(
    sorted(
        {
            ("#" + style["color"], style["bold"], style["italic"])
            for _, style in SyntaxStyle
            if style["color"]
        }
    )
)
LOOK_NUMBERS = {look: number for number, look in enumerate(LOOKS)}
_SMALL = 0xFFFF


class Line(NamedTuple):
    text: str
    number: int | None
    kind: str = "equal"
    syntax: tuple[Span, ...] = ()
    emphasis: tuple[tuple[int, int], ...] = ()


class Colors(NamedTuple):
    """The spans of all lines behind each other, three numbers each, and where a line ends."""

    flat: list[int]
    ends: list[int]

    def rows(self) -> list[tuple[Span, ...]]:
        flat, rows, start = self.flat, [], 0
        for end in self.ends:
            rows.append(_spans(flat, start, end, LOOKS))
            start = end
        return rows


def _spans(flat, start: int, end: int, looks) -> tuple[Span, ...]:
    if start == end:
        return ()
    return tuple([(flat[i], flat[i + 1], *looks[flat[i + 2]]) for i in range(start, end, 3)])


class Rows:
    """Collects the lines of one side."""

    def __init__(self, colors: Colors | None = None):
        self.texts: list[str] = []
        self.numbers: list[int] = []
        self.kinds = bytearray()
        self.flat: list[int] = colors.flat if colors else []
        self.ends: list[int] = []
        self.emphasis: dict[int, tuple[tuple[int, int], ...]] = {}
        self.looks: tuple[Look, ...] = LOOKS

    def take(self, texts: list[str], ends: list[int], start: int, stop: int, kind: int):
        """Some lines of a file. Their colors come in the order of the file."""
        self.texts += texts[start:stop]
        self.numbers += range(start + 1, stop + 1)
        self.kinds += bytes((kind,)) * (stop - start)
        self.ends += ends[start:stop]

    def fill(self, count: int):
        """Empty lines beside those that only the other side has."""
        self.texts += [""] * count
        self.numbers += [0] * count
        self.kinds += bytes((GAP,)) * count
        self.ends += [self.ends[-1] if self.ends else 0] * count

    def add(self, line: Line):
        if line.emphasis:
            self.emphasis[len(self.texts)] = line.emphasis
        self.texts.append(line.text)
        self.numbers.append(line.number or 0)
        self.kinds.append(KINDS.index(line.kind))
        for start, length, *look in line.syntax:
            number = LOOK_NUMBERS.get(look := tuple(look))
            if number is None:
                if look not in self.looks:
                    self.looks += (look,)
                number = self.looks.index(look)
            self.flat += (start, length, number)
        self.ends.append(len(self.flat))

    def lines(self) -> Lines:
        return Lines(self)


class Lines(Sequence):
    """All lines of one side. Reads like a tuple of Line."""

    __slots__ = (
        "text",
        "starts",
        "numbers",
        "kinds",
        "longest",
        "emphasis",
        "_flat",
        "_ends",
        "_looks",
    )

    def __init__(self, rows: Rows):
        texts = rows.texts
        self.text = "\n".join(texts)
        lengths = list(map(len, texts))
        self.starts = array("I", accumulate((n + 1 for n in lengths), initial=0))
        # 0 where the other side has a line and this one does not
        self.numbers = array("I", rows.numbers)
        self.kinds = bytes(rows.kinds)
        self.emphasis = rows.emphasis
        widest = max(lengths, default=0)
        if "\t" in self.text:
            lengths = [n + 3 * text.count("\t") for n, text in zip(lengths, texts, strict=True)]
        self.longest = lengths.index(max(lengths)) if lengths else -1
        self._flat = array("H" if widest * 2 < _SMALL else "I", rows.flat)
        self._ends = array("I", rows.ends)
        self._looks = rows.looks

    @classmethod
    def of(cls, lines: Iterable[Line]) -> Lines:
        if isinstance(lines, cls):
            return lines
        rows = Rows()
        for line in lines:
            rows.add(line)
        return cls(rows)

    @classmethod
    def colored(cls, texts: list[str], colors: Colors, added=frozenset(), cut: int = 0) -> Lines:
        """A whole file, with the numbers of its added lines."""
        rows = Rows(colors)
        count = min(len(texts), len(colors.ends))
        rows.take([text[:cut] for text in texts] if cut else texts, colors.ends, 0, count, EQUAL)
        for number in added:
            if 0 < number <= count:
                rows.kinds[number - 1] = ADDED
        return cls(rows)

    def __len__(self) -> int:
        return len(self.kinds)

    def text_of(self, row: int) -> str:
        return self.text[self.starts[row] : self.starts[row + 1] - 1]

    def spans(self, row: int) -> tuple[Span, ...]:
        return _spans(self._flat, self._ends[row - 1] if row else 0, self._ends[row], self._looks)

    def row_of(self, number: int) -> int | None:
        """The row of a line of the file."""
        try:
            return self.numbers.index(number) if number > 0 else None
        except (ValueError, OverflowError):
            return None

    def code(self) -> str:
        """The file itself, without the empty lines of the comparison."""
        if GAP not in self.kinds and 0 not in self.numbers:
            return self.text
        texts = self.text.split("\n")
        return "\n".join([t for t, n in zip(texts, self.numbers, strict=False) if n])

    def _line(self, row: int) -> Line:
        return Line(
            self.text_of(row),
            self.numbers[row] or None,
            KINDS[self.kinds[row]],
            self.spans(row),
            self.emphasis.get(row, ()),
        )

    def __getitem__(self, row):
        if isinstance(row, slice):
            return tuple(map(self._line, range(*row.indices(len(self)))))
        count = len(self)
        if not -count <= row < count:
            raise IndexError(row)
        return self._line(row % count)

    def __iter__(self):
        return map(self._line, range(len(self)))

    def __eq__(self, other):
        if not isinstance(other, (Lines, tuple)):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other, strict=True))

    __hash__ = None

    def __getstate__(self):
        return tuple(getattr(self, name) for name in self.__slots__)

    def __setstate__(self, state):
        for name, value in zip(self.__slots__, state, strict=True):
            setattr(self, name, value)

    def runs(self, kind: int) -> list[tuple[int, int]]:
        """Where lines of a kind follow each other, as (first, last + 1)."""
        found, kinds, mark, position = [], self.kinds, bytes((kind,)), 0
        while (start := kinds.find(mark, position)) >= 0:
            position = start + 1
            while position < len(kinds) and kinds[position] == kind:
                position += 1
            found.append((start, position))
        return found
