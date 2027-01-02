"""Everything that is looked for before something is applied, committed or pushed: secrets and
private words. No Qt here."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import gitfiles, leaks
from .leaks import Added, Leak
from .words import Guard, Target, WordGroup, guard_for, needs_visibility, owner_of, web_address

# seconds an answer about a repository holds. It seldom becomes public or private
REMEMBERED = 900.0


@dataclass(frozen=True)
class Checks:
    """The checks for one repository, ready to run."""

    secrets: bool = True
    ignored: frozenset[str] = field(default=frozenset(), repr=False)
    words: Guard = Guard()

    def find(self, files: Iterable[Added]) -> tuple[Leak, ...]:
        if not self.words:
            return leaks.in_added(files, self.ignored) if self.secrets else ()
        files = tuple(files)
        found = self.words.in_added(files)
        return (*leaks.in_added(files, self.ignored), *found) if self.secrets else found


@dataclass(frozen=True)
class Protection:
    """What the user wants to be checked. `ready` finds out what counts for a repository, which
    can ask its server."""

    secrets: bool = True
    ignored: frozenset[str] = field(default=frozenset(), repr=False)
    groups: tuple[WordGroup, ...] = field(default=(), repr=False)
    projects: frozenset[int] = frozenset()

    def __bool__(self) -> bool:
        return self.secrets or any(group.on and group.words for group in self.groups)

    def ready(self, engine, root) -> Checks:
        return Checks(self.secrets, self.ignored, self._guard(engine, root))

    def _guard(self, engine, root) -> Guard:
        groups = tuple(group for group in self.groups if group.on and group.words)
        if not groups:
            return Guard()
        root = str(root)
        urls = engine.remotes(Path(root)) or ("",)
        # with several servers the strictest one counts
        chosen: dict[str, WordGroup] = {}
        for url in urls:
            public = None
            if url and needs_visibility(self._left(groups, url)):
                public = engine.visibility.of(url)
            target = Target(root, url, public, self.projects)
            for group in guard_for(groups, target).groups:
                chosen[group.name] = group
        return Guard(tuple(g for g in groups if g.name in chosen), root, self.ignored)

    @staticmethod
    def _left(groups: tuple[WordGroup, ...], url: str) -> list[WordGroup]:
        """Those an owner does not rule out already, so nothing is asked for nothing."""
        owner = owner_of(url).casefold()
        return [g for g in groups if owner not in {name.casefold() for name in g.owners}]


class Visibility:
    """Whether everybody can read a repository. Its server says so, without a sign-in."""

    def __init__(self, wire):
        self._wire = wire
        self._known: dict[str, tuple[bool, float]] = {}
        self._lock = threading.Lock()

    def of(self, url: str) -> bool | None:
        """None when nobody can say it, such as without a network."""
        web = web_address(url)
        if not web:
            return None
        with self._lock:
            known = self._known.get(web)
        if known and time.monotonic() - known[1] < REMEMBERED:
            return known[0]
        answer = self._wire.is_public(web)
        if answer is None:
            logging.getLogger("flowcodr").info("No answer whether a repository is public")
            # an old answer is better than none
            return known[0] if known else None
        with self._lock:
            self._known[web] = (answer, time.monotonic())
        return answer


def remotes(git, root: Path) -> tuple[str, ...]:
    """The addresses a repository sends to."""
    folder = gitfiles.git_folder(root)
    found = gitfiles.settings(folder) if folder is not None else None
    if found is not None:
        names = [part for section, part, _ in found if section == "remote"]
        rows = []
        for name in dict.fromkeys(names):
            rows += found.get(("remote", name, "pushurl")) or found.get(("remote", name, "url"), ())
        return tuple(dict.fromkeys(filter(None, rows)))
    answer = git.run(root, "config", "-z", "--get-regexp", r"^remote\..*\.(push)?url$")
    text = answer.stdout.decode("utf-8", "replace") if not answer.code else ""
    rows = [row.partition("\n")[2] for row in text.split("\0")]
    return tuple(dict.fromkeys(filter(None, rows)))
