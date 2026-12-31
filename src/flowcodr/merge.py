"""One list from the commits of many repositories. What every repository adds to it is worked
out once, because hundreds of them have tens of thousands of commits."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Sequence
from heapq import merge
from itertools import islice

from .commits import Commit, Look


def order(commit: Commit) -> tuple[int, bool]:
    return -commit.when, not commit.incoming


class Tally:
    """The commits of one repository, the latest first, and how many there are of each kind."""

    def __init__(self, commits: Sequence[Commit]):
        self.commits = sorted(commits, key=order)
        self.people = Counter(commit.author for commit in commits)
        self.fresh = frozenset(commit.oid for commit in commits if commit.new)
        # what the user can mark as seen
        self.unseen = frozenset(c.oid for c in commits if c.new and not c.incoming)
        self.oids = frozenset(commit.oid for commit in commits)
        self._days: tuple[tuple[float, ...], list[int]] = ((), [])

    def days(self, begins: tuple[float, ...]) -> list[int]:
        """The number of commits on each of some days, by when these begin."""
        if self._days[0] != begins:
            counts = [0] * len(begins)
            for commit in self.commits:
                if commit.when < begins[0]:
                    break
                counts[bisect_right(begins, commit.when) - 1] += 1
            self._days = begins, counts
        return self._days[1]


class Tallies:
    """Keeps the tally of every repository until it is read again."""

    def __init__(self):
        self._known: dict[str, tuple[Look, Tally]] = {}

    def of(self, look: Look) -> Tally:
        known = self._known.get(look.root)
        if known is None or known[0] is not look:
            known = self._known[look.root] = look, Tally(look.commits)
        return known[1]

    def all(self, looks: Sequence[Look]) -> list[Tally]:
        """One for each repository. The same one can be there twice, in two folders, and then
        the second only has what the first is missing."""
        found = [self.of(look) for look in looks]
        seen = frozenset().union(*(tally.oids for tally in found))
        if len(seen) == sum(len(tally.oids) for tally in found):
            return found
        once, seen = [], set()
        for tally in found:
            if seen.isdisjoint(tally.oids):
                once.append(tally)
            else:
                once.append(Tally([c for c in tally.commits if c.oid not in seen]))
            seen |= tally.oids
        return once

    def keep(self, roots):
        """Forget the repositories that are off the list."""
        self._known = {root: known for root, known in self._known.items() if root in roots}


def newest(
    tallies: Sequence[Tally], wanted: Callable[[Commit], bool] | None, limit: int
) -> tuple[list[Commit], int]:
    """The latest commits of all repositories, and how many there are."""
    parts = [
        tally.commits if wanted is None else [c for c in tally.commits if wanted(c)]
        for tally in tallies
    ]
    parts = [part for part in parts if part]
    if len(parts) == 1:
        return parts[0][:limit], len(parts[0])
    return list(islice(merge(*parts, key=order), limit)), sum(map(len, parts))


def people(tallies: Sequence[Tally]) -> dict[str, int]:
    found: Counter[str] = Counter()
    for tally in tallies:
        found.update(tally.people)
    return found
