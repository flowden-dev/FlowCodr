"""Finds code that a patch only moves, so that the real changes stand out. No Qt here.

A block counts as moved when the patch removes it in one place and adds the same lines in another
one, also in another file. Lines in between that are empty belong to it."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

from . import cancel
from .changed import Changed

LINES = (1, 10)
# letters and digits a block has at least. Brackets and single words are everywhere
LETTERS = 30
# places of the same line that are tried. Some lines are in a file thousands of times
TRIES = 24
MAX_LINES = 300_000


@dataclass(frozen=True)
class Moves:
    """What the user wants dimmed."""

    on: bool = True
    # so many lines in a row at least
    lines: int = 3
    # also when the block has another indentation in its new place
    indented: bool = True
    # not the lines with the next change
    skip: bool = False

    @classmethod
    def load(cls, data) -> Moves:
        data, usual = data if isinstance(data, dict) else {}, cls()
        values = {
            name: data[name] if isinstance(data.get(name), bool) else getattr(usual, name)
            for name in ("on", "indented", "skip")
        }
        number = data.get("lines")
        low, high = LINES
        values["lines"] = min(high, max(low, number)) if type(number) is int else usual.lines
        return cls(**values)

    def dump(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Place:
    """Where the other copy of a line is: the number of the file in the patch, and the line."""

    file: int
    line: int


# for one file: the old lines that went somewhere, and the new ones that came from somewhere
Moved = tuple[dict[int, Place], dict[int, Place]]


def find(files: Sequence[Changed], wishes: Moves) -> list[Moved]:
    """The moved lines of every file of a patch."""
    found: list[Moved] = [({}, {}) for _ in files]
    total = sum(len(file.removed) + len(file.added) for file in files)
    if not wishes.on or total > MAX_LINES:
        return found
    key = str.strip if wishes.indented else str.rstrip
    old = _rows(((i, file.removed, file.empty[0]) for i, file in enumerate(files)), key)
    new = _rows(((i, file.added, file.empty[1]) for i, file in enumerate(files)), key)
    places: dict[str, list[int]] = {}
    for at, (text, _, _) in enumerate(old):
        if text:
            places.setdefault(text, []).append(at)
    at, steps = 0, 0
    while at < len(new):
        steps += 1
        if not steps % 2000:
            cancel.check()
        text = new[at][0]
        if text not in places:
            at += 1
            continue
        best, longest = -1, 0
        for start in places[text][:TRIES]:
            length = _common(old, start, new, at)
            if length > longest:
                best, longest = start, length
        if _counts(new[at : at + longest], wishes.lines):
            _keep(found, old[best : best + longest], new[at : at + longest])
            at += longest
        else:
            at += 1
    return found


Row = tuple[str, int, int]


def _rows(
    files: Iterable[tuple[int, tuple[tuple[int, str], ...], frozenset[int]]], key
) -> list[Row]:
    """All lines behind each other. A row without a text and a file ends what lies together. An
    empty line between two changed ones does not, also when it stays where it is."""
    rows: list[Row] = []
    for file, lines, empty in files:
        last = -1
        for number, text in lines:
            between = range(last + 1, number)
            if last >= 0 and len(between) < 4 and all(n in empty for n in between):
                rows += [("", file, n) for n in between]
            else:
                rows.append(("", -1, 0))
            rows.append((key(text), file, number))
            last = number
        rows.append(("", -1, 0))
    return rows


def _common(old: list[Row], a: int, new: list[Row], b: int) -> int:
    """How many lines are the same from here on, without empty ones at the end."""
    length = size = 0
    while a + length < len(old) and b + length < len(new):
        x, y = old[a + length], new[b + length]
        if x[0] != y[0] or x[1] < 0 or y[1] < 0:
            break
        length += 1
        if x[0]:
            size = length
    return size


def _counts(rows: list[Row], least: int) -> bool:
    texts = [text for text, _, _ in rows if text]
    return len(texts) >= least and sum(sum(map(str.isalnum, text)) for text in texts) >= LETTERS


def _keep(found: list[Moved], old: list[Row], new: list[Row]):
    for (_, from_file, from_line), (_, to_file, to_line) in zip(old, new, strict=True):
        found[from_file][0].setdefault(from_line, Place(to_file, to_line))
        found[to_file][1][to_line] = Place(from_file, from_line)


def runs(lines: dict[int, Place]) -> list[tuple[int, int, Place]]:
    """Blocks as (first line, last line, place of the first one)."""
    blocks: list[tuple[int, int, Place]] = []
    for number in sorted(lines):
        place = lines[number]
        if blocks:
            first, last, start = blocks[-1]
            if number == last + 1 and place == Place(start.file, start.line + number - first):
                blocks[-1] = first, number, start
                continue
        blocks.append((number, number, place))
    return blocks
