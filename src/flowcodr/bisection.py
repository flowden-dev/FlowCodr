"""The search for the commit that broke something. Knows only what was found out about each commit
and says which one to look at next. No Git and no Qt here."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from math import ceil, log2

WORKS, BROKEN, SKIPPED = "works", "broken", "skipped"


@dataclass
class Search:
    """`commits` begins with the newest one. Every one of them changes something that matters."""

    commits: Sequence[str]
    # one that is known to work, or nothing
    good: str = ""
    verdicts: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self._at = {commit: i for i, commit in enumerate(self.commits)}
        if self.good in self._at:
            self.verdicts.setdefault(self.good, WORKS)

    def answer(self, commit: str, verdict: str):
        self.verdicts[commit] = verdict

    def _found(self, verdict: str) -> list[int]:
        return sorted(
            self._at[c] for c, v in self.verdicts.items() if v == verdict and c in self._at
        )

    @property
    def broken(self) -> int:
        """The oldest commit that is broken, counted from the newest. -1 before the first look."""
        works = self._found(WORKS)
        end = works[0] if works else len(self.commits)
        return max((i for i in self._found(BROKEN) if i < end), default=-1)

    @property
    def works(self) -> int:
        """The newest commit that works, or the number of commits while none is known."""
        return next(iter(self._found(WORKS)), len(self.commits))

    def next(self) -> str | None:
        """The commit to look at now, or None when nothing more can be found out."""
        if not self.commits:
            return None
        broken, works = self.broken, self.works
        if broken < 0:
            return self.commits[0] if self._is_open(0) else None
        if works == len(self.commits):
            return self._further_back(broken)
        return self._nearest((broken + works) // 2, broken, works)

    def _is_open(self, index: int) -> bool:
        return self.commits[index] not in self.verdicts

    def _further_back(self, broken: int) -> str | None:
        """Most mistakes are young, so the steps into the past get longer one by one."""
        end = len(self.commits)
        wanted = min(end - 1, max(1, broken * 2))
        places = [*range(wanted, end), *range(wanted - 1, broken, -1)]
        return next((self.commits[i] for i in places if self._is_open(i)), None)

    def _nearest(self, wanted: int, low: int, high: int) -> str | None:
        places = sorted(range(low + 1, high), key=lambda i: (abs(i - wanted), i))
        return next((self.commits[i] for i in places if self._is_open(i)), None)

    @property
    def over(self) -> bool:
        return self.next() is None

    @property
    def newest_works(self) -> bool:
        return bool(self.commits) and self.verdicts.get(self.commits[0]) == WORKS

    @property
    def never_worked(self) -> bool:
        """Even the first commit is broken, or nobody could tell about those before."""
        return self.over and self.broken >= 0 and self.works == len(self.commits)

    @property
    def suspects(self) -> tuple[str, ...]:
        """Where it can have happened: one commit at the end, more when some could not be judged.
        The oldest one comes first."""
        if self.broken < 0 or self.works == len(self.commits):
            return ()
        return tuple(self.commits[i] for i in range(self.works - 1, self.broken - 1, -1))

    @property
    def left(self) -> int:
        """About how many looks are still needed, 0 when that is not known."""
        if self.over or self.broken < 0 or self.works == len(self.commits):
            return 0
        return max(1, ceil(log2(self.works - self.broken)))
