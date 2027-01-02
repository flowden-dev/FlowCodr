"""What the review finds out about a whole patch: the order of its files, code that only moved and
what breaks a rule of the user. Also runs in a helper process, so no Qt here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache

from . import cancel
from .changed import Changed
from .moved import Moves, Place, find
from .rules import Finding, Parts, Rule, check
from .triage import Order, Verdict, arranged, judged, kind_of

# a patch above this is only sorted by the names of its files before its content is read
QUICK_BYTES = 4 * 1024 * 1024
# files above this are studied without their text, which is still there on the screen
MAX_TEXTS = 64 * 1024 * 1024


@dataclass(frozen=True)
class FileStudy:
    verdict: Verdict
    # lines that only moved, by their number before and after the patch
    gone: dict[int, Place] = field(default_factory=dict)
    come: dict[int, Place] = field(default_factory=dict)
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Study:
    files: tuple[FileStudy, ...] = ()
    # the name of a section, empty without section lines, and the numbers of its files
    sections: tuple[tuple[str, tuple[int, ...]], ...] = ()

    @property
    def order(self) -> tuple[int, ...]:
        return tuple(index for _, files in self.sections for index in files)

    @property
    def found(self) -> int:
        return sum(len(file.findings) for file in self.files)


@dataclass(frozen=True)
class Work:
    files: tuple[Changed, ...]
    order: Order = Order()
    moves: Moves = Moves()
    rules: tuple[Rule, ...] = ()


def changed_files(patch, before=None, after=None) -> tuple[Changed, ...]:
    """The files of a patch, with their whole text when it is known by path."""
    before, after = before or {}, after or {}
    return tuple(
        Changed(
            file.old,
            file.new,
            file.raw if not file.binary else b"",
            file.binary,
            None if file.binary else before.get(file.old),
            None if file.binary else after.get(file.new),
        )
        for file in patch.files
    )


def of_review(review, order: Order, moves: Moves, rules: tuple[Rule, ...]) -> Work:
    """What a helper needs for a patch that fits a repository."""
    before = {state.path: state.content for state in review.before}
    after = {state.path: state.content for state in review.after}
    if sum(len(c or b"") for side in (before, after) for c in side.values()) > MAX_TEXTS:
        before = after = {}
    return Work(changed_files(review.patch, before, after), order, moves, rules)


def studied(work: Work) -> Study:
    verdicts = []
    for changed in work.files:
        cancel.check()
        verdicts.append(judged(changed, work.order))
    moves = find(work.files, work.moves)
    files = []
    for changed, verdict, (gone, come) in zip(work.files, verdicts, moves, strict=True):
        cancel.check()
        found = tuple(check(changed, work.rules, Parts(changed))) if work.rules else ()
        files.append(FileStudy(verdict, gone, come, found))
    return Study(tuple(files), _sections(verdicts, work.order))


def _sections(verdicts: list[Verdict], order: Order):
    return tuple((name, tuple(files)) for name, files in arranged(verdicts, order))


@lru_cache(maxsize=64)
def _quick(_digest: str, patch, order: Order) -> Study:
    """The order as far as the patch alone shows it."""
    if len(patch.data) > QUICK_BYTES:
        order = replace(order, signs=order.signs & {"paths", "deleted", "database", "build"})
        found = [
            judged(Changed(f.old, f.new, b"", f.binary), order)
            if f.new is None or kind_of(f.path) == "database"
            else Verdict(judged(Changed(f.old, f.new, b"", f.binary), order).group)
            for f in patch.files
        ]
    else:
        found = [judged(changed, order) for changed in changed_files(patch)]
    return Study(tuple(FileStudy(verdict) for verdict in found), _sections(found, order))


def quick(patch, order: Order) -> Study:
    """The first order of the files, before anything of the repository is read. The answer is
    kept, so it can be worked out while the patch is read."""
    return _quick(patch.digest, patch, order)
