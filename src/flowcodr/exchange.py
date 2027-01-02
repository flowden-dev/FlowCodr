"""Rules and private words as files, for another computer or somebody else. No Qt here.

Projects are numbers and repositories are folders on this computer, so a file has their names and
they are looked up again when it is read."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from . import rules as own_rules
from . import words as private_words
from .rules import Rule
from .util import atomic_write
from .words import CHOSEN, WordGroup

RULES, WORDS = "rules", "private-words"
NAMES = {RULES: "rules", WORDS: "private words"}
VERSION = 1
# a file with more than this is something else
LARGEST = 4_000_000


class Unreadable(ValueError):
    """Why a file cannot be used, in words for the user."""


@dataclass(frozen=True)
class Places:
    """The projects and repositories of this computer."""

    projects: tuple[tuple[int, str], ...] = ()
    repositories: tuple[str, ...] = ()

    def project(self, number) -> str:
        return dict(self.projects).get(number, "") if isinstance(number, int) else ""

    def number(self, name: str) -> int | None:
        wanted = name.strip().casefold()
        return next((n for n, known in self.projects if known.casefold() == wanted), None)

    def repository(self, name: str) -> str:
        wanted = name.strip().casefold()
        found = [r for r in self.repositories if Path(r).name.casefold() == wanted]
        return found[0] if found else ""


def _rule_out(rule: Rule, places: Places) -> dict:
    row = rule.dump()
    if rule.scope.startswith(own_rules.PROJECT):
        number = rule.scope.removeprefix(own_rules.PROJECT)
        name = places.project(int(number)) if number.isdigit() else ""
        row["scope"] = own_rules.PROJECT + name if name else own_rules.EVERYWHERE
    elif rule.scope.startswith(own_rules.REPOSITORY):
        root = rule.scope.removeprefix(own_rules.REPOSITORY)
        row["scope"] = own_rules.REPOSITORY + Path(root).name
    return row


def _rule_in(row, places: Places) -> tuple[Rule | None, bool]:
    """A rule, and whether its place is unknown here. Then it counts everywhere."""
    rule = Rule.load(row)
    if rule is None or rule.scope == own_rules.EVERYWHERE:
        return rule, False
    for kind in (own_rules.PROJECT, own_rules.REPOSITORY):
        if rule.scope.startswith(kind):
            name = rule.scope.removeprefix(kind)
            known = places.number(name) if kind == own_rules.PROJECT else places.repository(name)
            if known:
                return replace(rule, scope=f"{kind}{known}"), False
    return replace(rule, scope=own_rules.EVERYWHERE), True


def _words_out(group: WordGroup, places: Places) -> dict:
    row = group.dump()
    row["projects"] = [name for n in group.projects if (name := places.project(n))]
    row["repositories"] = [Path(root).name for root in group.repositories]
    return row


def _words_in(row, places: Places) -> tuple[WordGroup | None, bool]:
    """A list of words. One for chosen places that are all unknown protects everything, because
    too much is better than nothing here."""
    group = WordGroup.load(row)
    if group is None or not group.words:
        return None, False
    names = row.get("projects")
    names = [name for name in names if isinstance(name, str)] if isinstance(names, list) else []
    projects = tuple(n for name in names if (n := places.number(name)) is not None)
    roots = tuple(root for name in group.repositories if (root := places.repository(name)))
    group = replace(group, projects=projects, repositories=roots)
    if group.scope == CHOSEN and not projects and not roots:
        return replace(group, scope=private_words.EVERYWHERE), True
    return group, False


def complete(kind: str, entries: Iterable) -> list:
    """Without the entries that are still empty."""
    return [entry for entry in entries if (entry.pattern if kind == RULES else entry.words)]


def to_text(kind: str, entries: Iterable, places: Places) -> str:
    out = _rule_out if kind == RULES else _words_out
    rows = [out(entry, places) for entry in complete(kind, entries)]
    return (
        json.dumps({"flowcodr": kind, "version": VERSION, kind: rows}, indent=2, ensure_ascii=False)
        + "\n"
    )


def save(path: Path, kind: str, entries: Iterable, places: Places):
    atomic_write(path, to_text(kind, entries, places).encode("utf-8"))


def load(path: Path, kind: str, places: Places) -> tuple[list, int]:
    """The entries of a file, and how many of them count everywhere now."""
    try:
        if path.stat().st_size > LARGEST:
            raise Unreadable("This file is too large")
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Unreadable("This is no text file") from None
    except OSError as exc:
        raise Unreadable(exc.strerror or "Not readable") from exc
    if kind == WORDS and path.suffix.casefold() != ".json":
        # a plain list with one word or phrase per line
        lines = tuple(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
        if not lines:
            raise Unreadable("This file is empty")
        return [WordGroup(path.stem, lines)], 0
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise Unreadable("This is no file with " + NAMES[kind]) from None
    rows = data.get(kind) if isinstance(data, dict) else None
    if not isinstance(rows, list) or data.get("flowcodr") != kind:
        raise Unreadable("This is no file with " + NAMES[kind])
    read = _rule_in if kind == RULES else _words_in
    found, lost = [], 0
    for row in rows:
        entry, unknown = read(row, places)
        if entry is not None:
            found.append(entry)
            lost += unknown
    if not found:
        raise Unreadable("No " + NAMES[kind] + " in this file")
    return found, lost


@dataclass(frozen=True)
class Merged:
    entries: tuple
    added: int = 0
    replaced: int = 0

    def words(self, lost: int = 0) -> str:
        parts = [f"{self.added} added"] if self.added else []
        parts += [f"{self.replaced} replaced"] if self.replaced else []
        if lost:
            parts.append(f"{lost} now for all repositories")
        return ", ".join(parts) or "Nothing new"


def merged(known: Iterable, fresh: Iterable, name_of: Callable = lambda e: e.name) -> Merged:
    """The entries of a file together with the ones that are there. The same name means the same
    entry, so reading a newer file again brings it up to date."""
    entries, added, replaced = list(known), 0, 0
    for entry in fresh:
        wanted = name_of(entry).casefold()
        at = next((i for i, e in enumerate(entries) if name_of(e).casefold() == wanted), -1)
        if at < 0:
            entries.append(entry)
            added += 1
        elif entries[at] != entry:
            entries[at] = entry
            replaced += 1
    return Merged(tuple(entries), added, replaced)
