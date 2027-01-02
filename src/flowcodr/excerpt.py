"""The changed lines of a whole commit below each other, as one text for the page of a commit.
Reading them takes a single call of Git, and coloring them is work for a helper process."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .commits import EMPTY_TREE, WORK, Changed, Commit
from .diff import colors_of, decode, display_text, utf16_length
from .engine import Engine
from .git import GitError
from .lines import ADDED, EQUAL, LOOK_NUMBERS, REMOVED, Lines, Rows
from .patch import PatchError, header_paths

# changed lines of one file and of all files, and the bytes of everything. More is one click away
FILE_LINES, ALL_LINES = 600, 2000
MAX_BYTES = 4 * 1024 * 1024
MAX_FILES = 80
MAX_LINE = 2000
CONTEXT = 3
# characters up to which the changed words of a line are looked for
MAX_WORDS = 4000
_HUNK = re.compile(rb"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)")
_WORD = re.compile(r"\w+|\s+|[^\w\s]")


@dataclass(frozen=True)
class Work:
    """What a helper gets: the output of Git, and the files it is about."""

    files: tuple[Changed, ...]
    # by the position of the file
    wanted: tuple[int, ...]
    data: bytes = b""
    # new files that Git does not know yet
    fresh: tuple[tuple[int, bytes], ...] = ()
    problem: str = ""


@dataclass(frozen=True)
class Excerpt:
    lines: Lines
    # the rows that begin a file, and those between two places of a file with what is there
    heads: dict[int, int]
    breaks: dict[int, str]
    # the row below the name and the last row of every file with lines: where its code begins
    # and ends on the page
    tops: dict[int, int] = field(default_factory=dict)
    ends: dict[int, int] = field(default_factory=dict)
    # why a file has no lines here
    notes: dict[int, str] = field(default_factory=dict)

    def row_of(self, file: int) -> int:
        return next((row for row, index in self.heads.items() if index == file), 0)


def chosen(files: Sequence[Changed]) -> tuple[int, ...]:
    """The files that are shown with their lines."""
    found, room = [], ALL_LINES
    for index, file in enumerate(files):
        if file.counts is None or file.link or not sum(file.counts):
            continue
        size = sum(file.counts)
        if size <= min(FILE_LINES, room) and len(found) < MAX_FILES:
            found.append(index)
            room -= size
    return tuple(found)


def read(engine: Engine, commit: Commit, files: tuple[Changed, ...]) -> Work:
    """Ask Git for the changed lines."""
    wanted = chosen(files)
    place, work = Path(commit.root), commit.oid == WORK
    fresh = [i for i in wanted if work and not (files[i].old or files[i].new)]
    known = [files[i] for i in wanted if i not in fresh]
    problem, data = "", b""
    if known:
        ends = (commit.parents[0] if commit.parents and commit.parents[0] else EMPTY_TREE,)
        if not work:
            ends += (commit.oid,)
        paths = dict.fromkeys(path for f in known for path in (f.old_path, f.path))
        try:
            data = (
                engine.git.run(
                    place,
                    "--literal-pathspecs",
                    "diff",
                    f"-U{CONTEXT}",
                    "-M",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--ignore-submodules=dirty",
                    "--src-prefix=a/",
                    "--dst-prefix=b/",
                    *ends,
                    "--",
                    *paths,
                    max_output=MAX_BYTES,
                )
                .require()
                .stdout
            )
        except GitError as exc:
            if "exceeded its limit" not in str(exc):
                raise
            problem = "Too large to show here"
    texts = []
    for index in fresh:
        try:
            texts.append((index, (place / files[index].path).read_bytes()[:MAX_BYTES]))
        except OSError:
            continue
    return Work(files, wanted, data, tuple(texts), problem)


def blocks_of(data: bytes) -> list[list[bytes]]:
    """The part of every file. Lines of a file never begin like this, they have a sign first."""
    found: list[list[bytes]] = []
    for line in data.split(b"\n"):
        if line.startswith(b"diff --git "):
            found.append([line])
        elif found:
            found[-1].append(line)
    return found


def _assigned(work: Work) -> dict[int, list[list[bytes]]]:
    """Which part belongs to which file. A file that became a link has two."""
    places = {work.files[i].path: i for i in work.wanted}
    places |= {
        work.files[i].old_path: i for i in work.wanted if work.files[i].old_path not in places
    }
    found: dict[int, list[list[bytes]]] = {}
    last = -1
    for block in blocks_of(work.data):
        try:
            old, new = header_paths(block[0])
            index = places.get(new, places.get(old, -1))
        except PatchError:
            # an unusual name, but Git keeps the order of the files
            index = next((i for i in work.wanted if i > last), -1)
        if index >= 0:
            last = index
            found.setdefault(index, []).append(block)
    return found


class _Side:
    """The lines of the old or the new file, to color them in one go."""

    def __init__(self):
        self.texts: list[str] = []
        self.rows: list[int] = []


class _Builder:
    def __init__(self):
        self.rows = Rows()
        self.colors: list[tuple] = []
        self.heads: dict[int, int] = {}
        self.breaks: dict[int, str] = {}
        self.tops: dict[int, int] = {}
        self.ends: dict[int, int] = {}
        self.notes: dict[int, str] = {}

    def row(self, text: str = " ", number: int = 0, kind: int = EQUAL) -> int:
        rows = self.rows
        rows.texts.append(text)
        rows.numbers.append(number)
        rows.kinds.append(kind)
        self.colors.append(())
        return len(rows.texts) - 1

    def note(self, text: str):
        self.breaks[self.row()] = text

    def file(self, path: str, blocks: list[list[bytes]]):
        raw = b"\n".join(line[1:] for block in blocks for line in block if line[:1] in b"+- ")
        # a line alone could look like another encoding than the file
        encoding = "utf-8" if decode(raw, "Auto")[1] == "UTF-8" else "cp1252"
        old, new = _Side(), _Side()
        first = True
        for block in blocks:
            old_at = new_at = 0
            gone: list[int] = []
            come: list[int] = []
            inside = False
            for line in block:
                head = _HUNK.match(line)
                if head is not None:
                    self._mark_words(gone, come)
                    gone, come = [], []
                    old_at, new_at, inside = int(head[1]), int(head[2]), True
                    where = display_text(head[3].decode(encoding, "replace").strip())
                    if not first or max(old_at, new_at) > 1:
                        self.note(where)
                    first = False
                    continue
                if not inside or line[:1] not in (b"+", b"-", b" "):
                    continue
                text = display_text(line[1:].removesuffix(b"\r").decode(encoding, "replace"))
                if len(text) > MAX_LINE:
                    text = text[:MAX_LINE] + "…"
                sign = line[:1]
                if sign == b"-":
                    if come:
                        self._mark_words(gone, come)
                        gone, come = [], []
                    at = self.row(text, old_at, REMOVED)
                    gone.append(at)
                    self._to(old, text, at)
                    old_at += 1
                elif sign == b"+":
                    at = self.row(text, new_at, ADDED)
                    come.append(at)
                    self._to(new, text, at)
                    new_at += 1
                else:
                    self._mark_words(gone, come)
                    gone, come = [], []
                    at = self.row(text, new_at)
                    self._to(new, text, at)
                    # the old file has the line too, and its colors depend on it
                    self._to(old, text, -1)
                    old_at += 1
                    new_at += 1
            self._mark_words(gone, come)
        for side in (old, new):
            if side.texts:
                spans = colors_of("\n".join(side.texts), path).rows()
                for at, colors in zip(side.rows, spans, strict=False):
                    if at >= 0:
                        self.colors[at] = colors

    @staticmethod
    def _to(side: _Side, text: str, at: int):
        side.texts.append(text)
        side.rows.append(at)

    def _mark_words(self, gone: list[int], come: list[int]):
        """The words that differ in lines that took the place of each other."""
        if len(gone) != len(come):
            return
        for one, other in zip(gone, come, strict=True):
            before, after = words_of(self.rows.texts[one], self.rows.texts[other])
            if before:
                self.rows.emphasis[one] = before
            if after:
                self.rows.emphasis[other] = after

    def done(self) -> Excerpt:
        rows = self.rows
        # the colors came by file and side, and a line keeps them in the order of the rows
        found = Rows()
        found.texts, found.numbers, found.kinds = rows.texts, rows.numbers, rows.kinds
        found.emphasis = rows.emphasis
        plain = Lines(_with_colors(found, self.colors))
        return Excerpt(plain, self.heads, self.breaks, self.tops, self.ends, self.notes)


def _with_colors(rows: Rows, colors: list[tuple]) -> Rows:
    for spans in colors:
        for start, length, *look in spans:
            rows.flat += (start, length, LOOK_NUMBERS[tuple(look)])
        rows.ends.append(len(rows.flat))
    return rows


def words_of(old: str, new: str) -> tuple[tuple, tuple]:
    """The parts of two lines that differ, counted like Qt does. Nothing when they have little
    in common, because then everything would be marked."""
    if old == new or max(len(old), len(new)) > MAX_WORDS:
        return (), ()
    a, b = _WORD.findall(old), _WORD.findall(new)
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    same = [(i, k, n) for i, k, n in matcher.get_matching_blocks() if n]
    shared = sum(len("".join(a[i : i + n]).strip()) for i, _, n in same)
    if shared * 2 < min(len(old.strip()), len(new.strip())):
        return (), ()
    marked: tuple[list, list] = ([], [])
    for tag, i, j, k, n in matcher.get_opcodes():
        if tag == "equal":
            continue
        for side, parts, first, last in ((marked[0], a, i, j), (marked[1], b, k, n)):
            if first < last:
                start = utf16_length("".join(parts[:first]))
                side.append((start, utf16_length("".join(parts[first:last]))))
    return tuple(marked[0]), tuple(marked[1])


def _why_not(file: Changed, problem: str) -> str:
    """What stands below a file without lines."""
    if file.link:
        return "Another repository"
    if file.counts is None:
        return "Binary file"
    if not sum(file.counts):
        return "Moved" if file.old_path != file.path else "Nothing to show"
    return problem or f"{sum(file.counts):,} changed lines"


def built(work: Work) -> Excerpt:
    """Everything as one text with colors."""
    builder, parts, fresh = _Builder(), _assigned(work), dict(work.fresh)
    for index, file in enumerate(work.files):
        builder.heads[builder.row()] = index
        if index not in fresh and index not in parts:
            builder.notes[index] = _why_not(file, work.problem)
            continue
        builder.tops[index] = builder.row()
        if index in fresh:
            lines = fresh[index].removesuffix(b"\n").split(b"\n")
            hunk = [b"@@ -0,0 +1 @@", *(b"+" + line for line in lines)]
            builder.file(file.path, [hunk])
        else:
            builder.file(file.path, parts[index])
        builder.ends[index] = builder.row()
    return builder.done()
