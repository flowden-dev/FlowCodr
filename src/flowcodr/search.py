"""Finds a text in one or in every file of a patch, on both sides of the comparison."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

from . import cancel
from .lookup import Workspace, source_text
from .patch import FileChange, Patch
from .preview import HUNK, hunks_of

MAX_HITS = 5000


@dataclass(frozen=True)
class Hit:
    # of the file in the patch
    file: int
    path: str
    line: int
    after: bool
    column: int
    length: int


def find_matches(
    workspace: Workspace, patch: Patch, text: str, only: int | None = None
) -> list[Hit]:
    """Every match in the order of the comparison, or `only` those in one file. A line that is
    on both sides counts once."""
    wanted = re.compile(re.escape(text), re.IGNORECASE)
    found: list[Hit] = []
    for index, change in enumerate(patch.files):
        if only is not None and index != only:
            continue
        cancel.check()
        found += _in_file(workspace, index, change, wanted)
        if len(found) >= MAX_HITS:
            return found[:MAX_HITS]
    return found


def _in_file(workspace: Workspace, index: int, change: FileChange, wanted) -> list[Hit]:
    new = source_text(workspace.after.get(change.new)) if change.new else None
    old = source_text(workspace.before.get(change.old)) if change.old else None
    hits = _matches(index, change.new, new, True, wanted) if new else []
    gone = _matches(index, change.old, old, False, wanted) if old else []
    if not gone:
        return hits
    hunks = hunks_of(change)
    if new:
        removed = _removed_lines(change)
        gone = [hit for hit in gone if hit.line in removed]
    starts = [hunk.old_start for hunk in hunks]

    def place(hit: Hit) -> tuple[int, bool, int]:
        line = hit.line
        if not hit.after:
            before = bisect_right(starts, line) - 1
            if before >= 0:
                line += hunks[before].new_start - hunks[before].old_start
        return line, hit.after, hit.column

    return sorted(hits + gone, key=place)


def _removed_lines(change: FileChange) -> set[int]:
    """The numbers of the old lines that the patch takes out."""
    found, line, left, right = set(), 0, 0, 0
    for row in change.raw.split(b"\n"):
        if left <= 0 and right <= 0:
            head = HUNK.match(row)
            if head is not None:
                line = int(head[1])
                left = int(head[2]) if head[2] is not None else 1
                right = int(head[4]) if head[4] is not None else 1
            continue
        sign = row[:1]
        if sign == b"\\":
            continue
        if sign == b"-":
            found.add(line)
        if sign != b"+":
            line += 1
            left -= 1
        if sign != b"-":
            right -= 1
    return found


def _matches(index: int, path: str, text: str, after: bool, wanted) -> list[Hit]:
    found, line, start = [], 1, 0
    for match in wanted.finditer(text):
        begin = match.start()
        line += text.count("\n", start, begin)
        start = begin
        column = begin - (text.rfind("\n", 0, begin) + 1)
        found.append(Hit(index, path, line, after, column, match.end() - begin))
    return found
