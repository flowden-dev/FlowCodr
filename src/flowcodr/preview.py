"""What a patch does without a repository it fits: a read-only view of its files.

Each file is looked up when it is shown. Whole files come from the delivery bundle, the Git
history of a known repository or its working files, and only count when they agree with the
patch. Without any of them the changed parts of the patch are shown. Nothing is written."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path

from . import cancel
from .comparison import Comparison
from .diff import Part
from .engine import MAX_FILE_BYTES, FileState, snapshot
from .git import Git, GitError
from .patch import FileChange, Patch, PatchError
from .sources import Source, changed_files

_HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_PAYLOAD = re.compile(rb"(?m)^(literal|delta) \d+\r?\n((?:[^\r\n]+\r?\n)+)")


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old: tuple[bytes, ...]
    new_start: int
    new: tuple[bytes, ...]


def hunks_of(change: FileChange) -> tuple[Hunk, ...]:
    """The changed parts of a text file. The parser already checked their line counts."""
    if change.binary:
        return ()
    lines = change.raw.split(b"\n")
    found, i = [], 0
    while i < len(lines):
        head = _HUNK.match(lines[i])
        i += 1
        if head is None:
            continue
        old_start, new_start = int(head[1]), int(head[3])
        old_left = int(head[2]) if head[2] is not None else 1
        new_left = int(head[4]) if head[4] is not None else 1
        sides: tuple[list[bytes], list[bytes]] = ([], [])
        last: tuple[int, ...] = ()
        while i < len(lines) and (old_left or new_left or lines[i][:1] == b"\\"):
            line = lines[i]
            i += 1
            if line[:1] == b"\\":
                for side in last:
                    sides[side][-1] = sides[side][-1][:-1]
                continue
            last = {b"-": (0,), b"+": (1,)}.get(line[:1], (0, 1))
            for side in last:
                sides[side].append(line[1:] + b"\n")
            old_left -= 0 in last
            new_left -= 1 in last
        found.append(Hunk(old_start, tuple(sides[0]), new_start, tuple(sides[1])))
    return tuple(found)


def _patched(content: bytes, hunks: tuple[Hunk, ...], back: bool) -> bytes | None:
    lines = content.split(b"\n")
    lines = [line + b"\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])
    result, position = [], 0
    for hunk in hunks:
        start, was, becomes = (
            (hunk.new_start, hunk.new, hunk.old) if back else (hunk.old_start, hunk.old, hunk.new)
        )
        # a side without lines names the line before it
        begin = start - 1 if was else start
        if begin < position or tuple(lines[begin : begin + len(was)]) != was:
            return None
        result += lines[position:begin]
        result += becomes
        position = begin + len(was)
    return b"".join(result + lines[position:])


def sparse(hunks: tuple[Hunk, ...], after: bool) -> bytes:
    """One side of a file with only the known lines filled in, each at its place."""
    lines: list[bytes] = []
    for hunk in hunks:
        start, known = (hunk.new_start, hunk.new) if after else (hunk.old_start, hunk.old)
        if known:
            lines += [b"\n"] * (start - 1 - len(lines))
            lines += known
    return b"".join(lines)


def both_sides(
    content: bytes, hunks: tuple[Hunk, ...], back: bool, sure: bool = False
) -> tuple[bytes, bytes] | None:
    """The file before and after, from one of them. None when the patch does not belong to it.
    `sure` means that Git's name for the content already proved that it does."""
    if not sure and content and not all(hunk.new if back else hunk.old for hunk in hunks):
        # new lines without a neighbor would fit any file
        return None
    # a working copy may have CRLF while the patch has LF
    for text in dict.fromkeys((content, content.replace(b"\r\n", b"\n"))):
        other = _patched(text, hunks, back)
        if other is not None:
            return (other, text) if back else (text, other)
    return None


def _literals(change: FileChange) -> tuple[bytes | None, bytes | None]:
    """A binary file before and after, as far as the patch has it completely."""
    found: list[bytes | None] = []
    for kind, block in _PAYLOAD.findall(change.raw):
        if kind != b"literal":
            found.append(None)
            continue
        packed = bytearray()
        for line in block.split():
            first = line[0]
            length = first - 64 if first <= 90 else first - 70
            packed += base64.b85decode(line[1:])[:length]
        found.append(zlib.decompress(bytes(packed)))
    after = found[0] if found else None
    before = found[1] if len(found) > 1 else None
    return before, after


def _matches(content: bytes, oid: str) -> bool:
    """Whether Git would give this content the object name from the patch."""
    name = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
    return any(
        name(b"blob %d\0" % len(data) + data).hexdigest().startswith(oid)
        for data in dict.fromkeys((content, content.replace(b"\r\n", b"\n")))
    )


class Preview:
    """The files of a patch, looked up one by one. Safe to use from several threads."""

    def __init__(
        self,
        source: Source,
        patch: Patch,
        git: Git | None = None,
        repos: tuple[Path, ...] = (),
        bundled: bool = True,
    ):
        self.source = source
        self.patch = patch
        self.git = git
        self.repos = repos
        self.bundled = bundled
        self._lock = threading.Lock()
        self._places: dict[str, Path] | None = None
        self._found: dict[int, tuple[bytes | None, bytes | None] | None] = {}

    @property
    def root(self) -> Path | None:
        """Where the other files of the project are."""
        return self.repos[0] if self.repos else None

    def sides(self) -> tuple[dict[str, bytes | None], dict[str, bytes | None]]:
        """Every file of the patch before and after it. Files that were not found have only the
        lines the patch knows, at their place, so names in them can still be looked up."""
        before: dict[str, bytes | None] = {}
        after: dict[str, bytes | None] = {}
        for index, change in enumerate(self.patch.files):
            cancel.check()
            hunks = hunks_of(change)
            pair = self._pair(index, change, hunks)
            if pair is None:
                pair = (
                    (None, None) if change.binary else (sparse(hunks, False), sparse(hunks, True))
                )
            for side, path, content in (
                (before, change.old, pair[0]),
                (after, change.new, pair[1]),
            ):
                if path:
                    side[path] = content
        return before, after

    def _pair(self, index: int, change: FileChange, hunks):
        """Both sides of a file, looked up once."""
        if index not in self._found:
            try:
                found = self._whole(change, hunks)
            except (PatchError, GitError, OSError, ValueError, zlib.error) as exc:
                logging.getLogger("flowcodr").info("Preview of %s: %s", change.path, exc)
                found = None
            self._found[index] = found
        return self._found[index]

    def comparison(self, index: int, encoding: str) -> Comparison:
        change = self.patch.files[index]
        hunks = hunks_of(change)
        found = self._pair(index, change, hunks)
        modes = [int(mode, 8) if mode else 0 for mode in (change.old_mode, change.new_mode)]
        if not all(modes):
            modes = [0, 0]
        if found is None:
            parts = tuple(
                Part(h.old_start, b"".join(h.old), h.new_start, b"".join(h.new)) for h in hunks
            )
            before, after = None, None
        else:
            parts = None
            before, after = found
        return Comparison(
            FileState(change.old or "", before, modes[0]),
            FileState(change.new or "", after, modes[1]),
            change.path,
            encoding,
            parts=parts,
        )

    def _whole(self, change: FileChange, hunks) -> tuple[bytes | None, bytes | None] | None:
        if change.binary:
            return self._binary(change)
        if change.old is None:
            return None, b"".join(line for hunk in hunks for line in hunk.new)
        if change.new is None:
            return b"".join(line for hunk in hunks for line in hunk.old), None
        ids = change.object_ids
        copies = changed_files(self.source, change.new) if self.bundled else ()
        # a copy with the name Git gave the result is certain, any other has to wait
        for exact in (True, False):
            for content in copies:
                if exact and not (ids and _matches(content, ids[1])):
                    continue
                found = both_sides(content, hunks, True, exact)
                if found is not None:
                    return found
            if exact:
                for back, oid in enumerate(ids):
                    content = self._stored(oid)
                    if content is None:
                        continue
                    found = both_sides(content, hunks, bool(back), True)
                    if found is not None:
                        return found
        if not hunks:
            return None
        for path, back in ((change.old, False), (change.new, True)):
            for root in self.repos[:1]:
                content = snapshot(root, (path,))[0].content
                found = both_sides(content, hunks, back) if content is not None else None
                if found is not None:
                    return found
        return None

    def _binary(self, change: FileChange) -> tuple[bytes | None, bytes | None] | None:
        found = list(_literals(change))
        ids = change.object_ids
        for side, path in enumerate((change.old, change.new)):
            if path is None:
                found[side] = None
            elif found[side] is None and ids:
                found[side] = self._stored(ids[side])
        if change.new and found[1] is None and self.bundled:
            copies = changed_files(self.source, change.new)
            found[1] = next((c for c in copies if ids and _matches(c, ids[1])), None)
        missing = (change.old and found[0] is None) or (change.new and found[1] is None)
        return None if missing else (found[0], found[1])

    def _stored(self, oid: str) -> bytes | None:
        """A version of a file from the history of a known repository."""
        if self.git is None or not self.repos:
            return None
        with self._lock:
            if self._places is None:
                self._places = self._locate()
        root = self._places.get(oid)
        if root is None:
            return None
        content = self.git.run(root, "cat-file", "blob", oid, max_output=MAX_FILE_BYTES).require()
        return content.stdout

    def _locate(self) -> dict[str, Path]:
        """Which repository has which version. One question per repository for all files."""
        names = list(dict.fromkeys(oid for change in self.patch.files for oid in change.object_ids))
        names = [name for name in names if name.strip("0")]
        if not names:
            return {}
        question = "\n".join(names).encode() + b"\n"

        def ask(root: Path) -> list[str]:
            try:
                answer = self.git.run(root, "cat-file", "--batch-check", data=question).require()
            except (GitError, OSError):
                return []
            rows = answer.stdout.decode("ascii", "replace").splitlines()
            return [
                name
                for name, row in zip(names, rows, strict=False)
                if row.split(" ")[1:2] == ["blob"]
            ]

        places: dict[str, Path] = {}
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="repo-preview") as pool:
            jobs = [pool.submit(copy_context().run, ask, root) for root in self.repos]
            for root, job in zip(self.repos, jobs, strict=True):
                for name in job.result():
                    places.setdefault(name, root)
        cancel.check()
        return places
