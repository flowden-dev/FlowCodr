"""Words that must not get into certain repositories, such as the name of a private project. No Qt.

A group of words says for itself where it counts: usually in every public repository, except those
of chosen owners. The words are only ever compared here and shown to the user, never logged."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache

from . import cancel
from .leaks import AUTHOR, MESSAGE, Added, Leak, mark_of
from .rules import trouble
from .storage import path_key
from .triage import fits, patterns
from .wire import Address, Unfit

SIMILAR, WHOLE, TEXT, EXPRESSION = "similar", "whole", "text", "expression"
MODES = (
    (SIMILAR, "Similar spellings"),
    (WHOLE, "Whole word"),
    (TEXT, "Text"),
    (EXPRESSION, "Regular expression"),
)
PUBLIC, EVERYWHERE, CHOSEN = "public", "all", "chosen"
SCOPES = (
    (PUBLIC, "Public repositories"),
    (EVERYWHERE, "All repositories"),
    (CHOSEN, "Chosen repositories"),
)
MOST, LONGEST, SHOWN = 200, 20_000, 60


@dataclass(frozen=True)
class WordGroup:
    name: str
    words: tuple[str, ...] = ()
    mode: str = SIMILAR
    # upper and lower case have to be the same
    case: bool = False
    scope: str = PUBLIC
    # owners on the server whose repositories are left alone, such as an organization
    owners: tuple[str, ...] = ()
    # of CHOSEN: numbers of projects, and paths
    projects: tuple[int, ...] = ()
    repositories: tuple[str, ...] = ()
    # a place that fits one of these is fine
    allowed: tuple[str, ...] = ()
    # files that are not looked at
    skip: str = ""
    names: bool = True
    messages: bool = True
    on: bool = True

    @classmethod
    def load(cls, data) -> WordGroup | None:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            return None
        usual = cls(data["name"].strip() or "Private")
        values: dict = {"name": usual.name}
        for name, known in (("mode", MODES), ("scope", SCOPES)):
            values[name] = (
                data[name] if data.get(name) in [key for key, _ in known] else getattr(usual, name)
            )
        for name in ("case", "names", "messages", "on"):
            values[name] = data[name] if isinstance(data.get(name), bool) else getattr(usual, name)
        for name in ("words", "owners", "repositories", "allowed"):
            rows = data[name] if isinstance(data.get(name), list | tuple) else ()
            values[name] = tuple(
                dict.fromkeys(row.strip() for row in rows if isinstance(row, str) and row.strip())
            )
        rows = data["projects"] if isinstance(data.get("projects"), list | tuple) else ()
        values["projects"] = tuple(row for row in rows if type(row) is int)
        values["skip"] = data["skip"] if isinstance(data.get("skip"), str) else ""
        return cls(**values)

    def dump(self) -> dict:
        return asdict(self)

    def problem(self) -> str:
        """Why the group cannot be used, in words for the user."""
        for word in (*(self.words if self.mode == EXPRESSION else ()), *self.allowed):
            if word in self.words or self.mode == EXPRESSION:
                if found := trouble(word):
                    return f"{word}: {found}"
                if re.compile(word).match(""):
                    return f"Fits everything: {word}"
        if self.mode == SIMILAR and any(not _parts(word) for word in self.words):
            return "A word without letters"
        return ""


def load(saved) -> tuple[WordGroup, ...]:
    rows = saved if isinstance(saved, list) else []
    return tuple(group for row in rows if (group := WordGroup.load(row)) is not None)


def plain(text: str) -> str:
    """Letters without accents and other forms of the same letter, one for one."""
    if text.isascii():
        return text
    found = []
    for sign in text:
        base = unicodedata.normalize("NFKD", sign)[:1]
        found.append(base if base.isalnum() else sign)
    return "".join(found)


def _parts(word: str) -> list[str]:
    """The words inside a word: `Blue harbor`, `BlueHarbor` and `blue_harbor` have the same two."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", plain(word))
    return re.findall(r"[^\W_]+", spaced)


def meaning(word: str, mode: str, case: bool) -> str:
    """What a word or phrase finds besides itself, in words for the user."""
    if mode == EXPRESSION:
        return "Expression"
    if mode == WHOLE:
        return "Only as a whole"
    if mode == TEXT:
        return "Also inside words"
    parts = _parts(word)
    if not parts:
        return ""
    if len(parts) == 1:
        return "Also inside words"
    low = parts if case else [part.casefold() for part in parts]
    joined = "".join(parts if case else (part[:1].upper() + part[1:] for part in low))
    examples = (joined, "_".join(low), "-".join(parts if case else (p.upper() for p in low)))
    return "  ".join(dict.fromkeys(text for text in examples if text != word))


@lru_cache(maxsize=512)
def compiled(word: str, mode: str, case: bool) -> re.Pattern:
    flags = 0 if case else re.IGNORECASE
    if mode == EXPRESSION:
        return re.compile(word, flags)
    if mode == SIMILAR:
        # any sign or none between the parts, so no way to write a name gets through
        return re.compile(r"[\W_]{0,3}".join(map(re.escape, _parts(word))) or r"(?!)", flags)
    text = re.escape(plain(word))
    if mode == WHOLE:
        # an underscore and a change of case end a word too
        before = r"(?<![^\W_])" if word[:1].isalnum() else ""
        after = r"(?![^\W_])" if word[-1:].isalnum() else ""
        text = f"{before}{text}{after}"
    return re.compile(text, flags)


@dataclass(frozen=True)
class Target:
    """What is known about a repository. `public` is None while nobody could say it."""

    root: str
    url: str = ""
    public: bool | None = None
    projects: frozenset[int] = frozenset()

    @property
    def owner(self) -> str:
        return owner_of(self.url)


_SHORT = re.compile(r"^(?:ssh://)?(?:[^@/\s]+@)?([^:/\s]+)[:/](?:\d+/)?(.+)$")


def web_address(url: str) -> str:
    """The https form of an address, which tells without a key whether it is public."""
    url = url.strip()
    if url.casefold().startswith("https://"):
        return url
    if url.casefold().startswith("http://"):
        return ""
    if re.match(r"^[A-Za-z]:[\\/]", url) or url.startswith(("/", "\\", ".", "file:")):
        return ""
    match = _SHORT.match(url)
    return f"https://{match[1]}/{match[2]}" if match and "." in match[1] else ""


def owner_of(url: str) -> str:
    """The account or organization in an address."""
    web = web_address(url)
    if not web:
        return ""
    try:
        path = Address.of(web).path
    except Unfit:
        return ""
    return path.strip("/").split("/")[0]


def counts_for(group: WordGroup, target: Target) -> bool:
    """Whether the words are private in this repository. When nobody can say whether it is public,
    they are."""
    if not group.on or not group.words or group.problem():
        return False
    if target.owner and target.owner.casefold() in {name.casefold() for name in group.owners}:
        return False
    if group.scope == EVERYWHERE:
        return True
    if group.scope == PUBLIC:
        return target.public is not False
    here = path_key(target.root) if target.root else ""
    return bool(target.projects & set(group.projects)) or here in map(path_key, group.repositories)


def needs_visibility(groups: Iterable[WordGroup]) -> bool:
    return any(group.on and group.words and group.scope == PUBLIC for group in groups)


@dataclass(frozen=True)
class Guard:
    """The groups that count for one repository, ready to search."""

    groups: tuple[WordGroup, ...] = ()
    root: str = ""
    ignored: frozenset[str] = field(default=frozenset(), repr=False)

    def __bool__(self) -> bool:
        return bool(self.groups)

    def without(self, marks: Iterable[str]) -> Guard:
        return replace(self, ignored=self.ignored | frozenset(marks))

    def _find(self, text: str, group: WordGroup):
        """(begin, end) of every private word in a line."""
        if len(text) > LONGEST:
            text = text[:LONGEST]
        flat = text if group.mode == EXPRESSION else plain(text)
        fine = None
        for word in group.words:
            for match in compiled(word, group.mode, group.case).finditer(flat):
                if match.start() == match.end():
                    continue
                if fine is None:
                    fine = self._allowed(flat, group)
                if not any(a <= match.start() and match.end() <= b for a, b in fine):
                    yield match.start(), match.end()

    @staticmethod
    def _allowed(text: str, group: WordGroup) -> list[tuple[int, int]]:
        mode = EXPRESSION if group.mode == EXPRESSION else TEXT
        return [
            match.span()
            for word in group.allowed
            for match in compiled(word, mode, group.case).finditer(text)
        ]

    def in_added(self, files: Iterable[Added]) -> tuple[Leak, ...]:
        """Private words in new lines, in file names and in messages."""
        found: dict[tuple[str, str, int], Leak] = {}
        for added in files:
            cancel.check()
            message = added.path in (MESSAGE, AUTHOR)
            for group in self.groups:
                if (message and not group.messages) or (
                    not message and group.skip and fits(added.path, patterns(group.skip))
                ):
                    continue
                if group.names and not message and added.named:
                    for begin, end in self._find(added.path, group):
                        self._keep(found, added, 0, group, added.path[begin:end])
                for at, (number, line) in enumerate(added.lines):
                    if not at % 2000:
                        cancel.check()
                    for begin, end in self._find(line, group):
                        self._keep(found, added, number, group, line[begin:end])
                if len(found) >= MOST:
                    return tuple(found.values())
        return tuple(found.values())

    def _keep(self, found: dict, added: Added, line: int, group: WordGroup, value: str):
        mark = self.mark(value)
        # every line, because all of them have to be changed
        key = added.path, mark, line
        if mark not in self.ignored and key not in found:
            shown = value if len(value) <= SHOWN else f"{value[:SHOWN]}…"
            found[key] = Leak(
                added.path, line, group.name, shown, mark, False, added.commit, private=True
            )

    def mark(self, value: str) -> str:
        """Recognizes a word again, in this repository only and however it is written."""
        flat = "".join(_parts(value)).casefold() or value
        return mark_of(f"word\0{path_key(self.root) if self.root else ''}\0{flat}")


def guard_for(groups: Iterable[WordGroup], target: Target, ignored: Iterable[str] = ()) -> Guard:
    chosen = tuple(group for group in groups if counts_for(group, target))
    return Guard(chosen, target.root, frozenset(ignored))
