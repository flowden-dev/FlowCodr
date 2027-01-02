"""Tells the warnings that a patch brought from those that were there before.

A compiler says every warning again whenever it reads a file again, so after a change to a header
hundreds of old ones come back. What earlier builds said is kept beside their logs. Where no build
was seen yet, the changed lines decide. No Qt here."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path, PurePosixPath

from .buildlog import Problem
from .changed import Changed
from .patch import Patch
from .solution import MANAGED
from .util import atomic_write

NAME = "warnings.known"
# a warning this close to a changed line is about it
NEAR = 2
MAX_WORDS = 5000
MAX_KNOWN = 50_000
# how many commits belong to one patch: the one it was applied to, and its own
HEADS = 2
_SOURCES = (".c", ".cc", ".cpp", ".cxx", ".c++", ".ixx", ".cppm", ".asm", ".rc", ".idl", ".hlsl")
_WORD = re.compile(r"[^\W\d]\w{2,}")
_QUOTED = re.compile(r"['\"`‘“„«]([^'\"`’”“»\s]+)['\"`’”“»]")
_COMMON = frozenset(
    "bool byte char const double float int int8 int16 int32 int64 long object sbyte short signed "
    "string this uint uint8 uint16 uint32 uint64 ulong unsigned ushort void wchar_t auto return "
    "std true false null nullptr override virtual static public private protected".split()
)

Mark = tuple[str, str, str]


@dataclass(frozen=True)
class Cause:
    """What was changed, as far as warnings can be about it."""

    key: str = ""
    # the new lines of each file, by its path in small letters
    lines: dict[str, tuple[int, ...]] = field(default_factory=dict)
    # names in the changed lines. A call that no longer fits stands in another file
    words: frozenset[str] = frozenset()

    @classmethod
    def of(cls, patch: Patch) -> Cause:
        lines, words = {}, set()
        for file in patch.files:
            if file.binary or file.new is None:
                continue
            changed = Changed(file.old, file.new, file.raw)
            touched = {number for number, _ in changed.added}
            touched |= {hunk.new_lines[0] for hunk in changed.hunks if hunk.new_lines}
            lines[file.new.casefold()] = tuple(sorted(touched))
            if len(words) <= MAX_WORDS:
                for _, text in (*changed.added, *changed.removed):
                    words.update(_WORD.findall(text))
        few = len(words) <= MAX_WORDS
        return cls(patch.digest, lines, frozenset(words) if few else frozenset())

    @cached_property
    def _near(self) -> dict[str, set[int]]:
        around = range(-NEAR, NEAR + 1)
        return {
            path: {n + k for n in numbers for k in around} for path, numbers in self.lines.items()
        }

    def is_about(self, path: str, problem: Problem) -> bool:
        """Whether a warning that nobody has seen before is most likely from this change."""
        if problem.line in self._near.get(path, ()):
            return True
        names = {re.split(r"::|\.|->", name)[-1] for name in _QUOTED.findall(problem.text)}
        names = {re.split(r"[(<\[]", name)[0] for name in names}
        return any(
            name in self.words and name.casefold() not in _COMMON and not name.endswith("_t")
            for name in names
        )


@dataclass
class Seen:
    """What a build read again, so what it did not say any more is gone."""

    # names of source files and `project:name`, in small letters
    parts: frozenset[str] = frozenset()
    # everything there is was compiled
    full: bool = False


@dataclass
class Baseline:
    """What is known about the warnings of one repository."""

    known: Counter = field(default_factory=Counter)
    # those of the last patch, which stay new until the next one
    fresh: Counter = field(default_factory=Counter)
    cause: Cause = field(default_factory=Cause)
    heads: list[str] = field(default_factory=list)
    # what was compiled at least once, by the configuration
    watched: dict[str, set[str]] = field(default_factory=dict)
    full: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, folder: Path) -> Baseline:
        try:
            data = json.loads((folder / NAME).read_text(encoding="utf-8"))
            cause = data["cause"]
            return cls(
                Counter({(a, b, c): int(n) for a, b, c, n in data["known"]}),
                Counter({(a, b, c): int(n) for a, b, c, n in data["fresh"]}),
                Cause(
                    str(cause["key"]),
                    {path: tuple(map(int, rows)) for path, rows in cause["lines"].items()},
                    frozenset(cause["words"]),
                ),
                [str(head) for head in data["heads"]],
                {mode: set(names) for mode, names in data["watched"].items()},
                set(data["full"]),
            )
        except OSError:
            pass
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            logging.getLogger("flowcodr").warning("Known warnings of %s: %s", folder.name, exc)
        return cls()

    def save(self, folder: Path):
        def rows(marks: Counter):
            return [[*mark, number] for mark, number in marks.most_common(MAX_KNOWN)]

        data = {
            "known": rows(self.known),
            "fresh": rows(self.fresh),
            "cause": {
                "key": self.cause.key,
                "lines": self.cause.lines,
                "words": sorted(self.cause.words),
            },
            "heads": self.heads,
            "watched": {mode: sorted(names) for mode, names in self.watched.items()},
            "full": sorted(self.full),
        }
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / NAME, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    # comparing

    def compare(
        self,
        problems: Iterable[Problem],
        root: Path,
        modes: Iterable[str],
        seen: Seen,
        cause: Cause | None = None,
        head: str = "",
        test: bool = False,
    ) -> list[Problem]:
        """The same problems, with a mark on the warnings that are new. A test only learns what
        was there before, because nobody knows yet whether its patch stays."""
        problems, modes = list(problems), list(modes)
        cause = cause or self.cause
        same = bool(cause.key) and cause.key == self.cause.key
        if not test:
            self._begin(cause, head)
            cause = self.cause
            same = True
        before = self.known if same else self.known + self.fresh
        marks = [
            _mark(problem, root) if problem.kind == "warning" else None for problem in problems
        ]
        by_mark: dict[Mark, list[int]] = {}
        for at, mark in enumerate(marks):
            if mark is not None:
                by_mark.setdefault(mark, []).append(at)
        fresh: set[int] = set()
        for mark, places in by_mark.items():
            more = len(places) - before[mark]
            if more <= 0:
                continue
            about = [at for at in places if cause.is_about(mark[1], problems[at])]
            rest = [at for at in places if at not in about]
            if not self._watches(problems[places[0]], mark[1], modes):
                rest = []
            fresh.update((*about, *reversed(rest))[:more])
        self._learn(by_mark, fresh, problems, modes, seen, test)
        return [
            replace(problem, fresh=True) if at in fresh else problem
            for at, problem in enumerate(problems)
        ]

    def _begin(self, cause: Cause, head: str):
        """What was new with another patch is old now."""
        if cause.key and cause.key != self.cause.key:
            self.known += self.fresh
            self.fresh, self.cause, self.heads = Counter(), cause, [head]
            return
        if head in self.heads or not head:
            return
        if self.cause.key and len(self.heads) < HEADS:
            self.heads.append(head)
            return
        # commits that came without a patch
        self.known += self.fresh
        self.fresh, self.cause, self.heads = Counter(), Cause(), [head]

    def _watches(self, problem: Problem, path: str, modes: list[str]) -> bool:
        """Whether an earlier build would have said this as well."""
        if any(mode in self.full for mode in modes):
            return True
        part = _part(problem, path)
        return bool(part) and any(part in self.watched.get(mode, ()) for mode in modes)

    def _learn(self, by_mark, fresh: set[int], problems, modes, seen: Seen, test: bool):
        for mark, places in by_mark.items():
            old = sum(at not in fresh for at in places)
            if test:
                # those of the last patch stay new until this one is applied
                old -= self.fresh[mark]
            if old > self.known[mark]:
                self.known[mark] = old
            if not test and (new := len(places) - max(old, 0)):
                self.fresh[mark] = max(new, self.fresh[mark])
        if not test:
            for marks in (self.known, self.fresh):
                for mark in list(marks):
                    gone = mark not in by_mark and (seen.full or self._was_read(mark, seen))
                    if gone:
                        del marks[mark]
        for mode in modes:
            self.watched.setdefault(mode, set()).update(seen.parts)
            if seen.full:
                self.full.add(mode)

    @staticmethod
    def _was_read(mark: Mark, seen: Seen) -> bool:
        """Only for source files: who reads a header depends on who was compiled."""
        name = PurePosixPath(mark[1]).name
        return name.endswith(_SOURCES) and name in seen.parts


def _mark(problem: Problem, root: Path) -> Mark:
    """The same warning in another build, where lines above it may be new."""
    return problem.code, place_of(problem.path, root), problem.text


def place_of(path: str, root: Path) -> str:
    """The path in the repository, in small letters. Others stay as they are."""
    place, base = path.replace("\\", "/").casefold(), root.as_posix().casefold().rstrip("/")
    return place.removeprefix(f"{base}/")


def _part(problem: Problem, path: str) -> str:
    """What has to be compiled for a warning to be said."""
    project = PurePosixPath(problem.project.replace("\\", "/"))
    if project.suffix.casefold() in MANAGED:
        return f"project:{project.stem.casefold()}"
    name = PurePosixPath(path).name
    return name if name.endswith(_SOURCES) else ""
