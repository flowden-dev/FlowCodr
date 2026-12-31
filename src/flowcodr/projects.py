"""Favorites and projects. A project is a name with a color for some repositories, and a scope
is the part of all repositories that the views show at the moment."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Signal

from .storage import path_key
from .theme import PROJECT_COLORS

# stands for the repositories without a project
NONE = 0
MAX_NAME = 40
# colors that are closer than this are hard to tell apart
ALIKE = 0.05


def oklab(color: str) -> tuple[float, float, float]:
    """A color in a space where the distance is how different two colors look."""
    parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    long = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    middle = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    short = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    return (
        0.2104542553 * long + 0.7936177850 * middle - 0.0040720468 * short,
        1.9779984951 * long - 2.4285922050 * middle + 0.4505937099 * short,
        0.0259040371 * long + 0.4072456426 * middle - 0.4328454637 * short,
    )


def from_lch(light: float, chroma: float, hue: float) -> str:
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    long = (light + 0.3963377774 * a + 0.2158037573 * b) ** 3
    middle = (light - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (light - 0.0894841775 * a - 1.2914855480 * b) ** 3
    parts = (
        4.0767416621 * long - 3.3077115913 * middle + 0.2309699292 * short,
        -1.2684380046 * long + 2.6097574011 * middle - 0.3413193965 * short,
        -0.0041960863 * long - 0.7034186147 * middle + 1.7076147010 * short,
    )
    shown = (
        12.92 * p if p <= 0.0031308 else 1.055 * p ** (1 / 2.4) - 0.055
        for p in (min(1.0, max(0.0, p)) for p in parts)
    )
    return "#" + "".join(f"{round(p * 255):02x}" for p in shown)


def distance(one: str, other: str) -> float:
    return math.dist(oklab(one), oklab(other))


PALETTE = tuple(PROJECT_COLORS)
# for more projects than the palette has colors
_FINER = tuple(
    from_lch(light, chroma, 10 * step)
    for light, chroma in ((0.82, 0.08), (0.74, 0.12), (0.7, 0.05))
    for step in range(36)
)


def free_color(used) -> str:
    """The next color of the palette that looks different from those in use."""
    used = [color for color in used if is_color(color)]

    def apart(color: str) -> float:
        return min((distance(color, other) for other in used), default=1.0)

    for least in (0.1, 0.07, ALIKE):
        for color in PALETTE:
            if apart(color) >= least:
                return color
    return max((*PALETTE, *_FINER), key=apart)


def is_color(value) -> bool:
    if not isinstance(value, str) or len(value) != 7 or value[0] != "#":
        return False
    return all(letter in "0123456789abcdef" for letter in value[1:])


@dataclass(frozen=True)
class Project:
    id: int
    name: str
    color: str


@dataclass(frozen=True)
class Scope:
    """All repositories, the favorites, or those of some projects."""

    favorites: bool = False
    projects: frozenset[int] = frozenset()

    def __bool__(self) -> bool:
        return self.favorites or bool(self.projects)

    @property
    def single(self) -> bool:
        """One project, which then is the same for everything on screen."""
        return len(self.projects) == 1


class Projects(QObject):
    # a project, its repositories or a favorite is another one
    changed = Signal()
    # the views show another part of the repositories
    scoped = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self._projects: dict[int, Project] = {}
        # the folder and the projects of a repository, by its key
        self._members: dict[str, tuple[str, frozenset[int]]] = {}
        self._favorites: dict[str, str] = {}
        self.scope = Scope()
        self._load()

    def _load(self):
        get = self.host.store.get
        saved = get("projects", [])
        for entry in saved if isinstance(saved, list) else ():
            if not isinstance(entry, dict):
                continue
            number, name, color = (entry.get(part) for part in ("id", "name", "color"))
            if type(number) is int and number > NONE and isinstance(name, str) and name.strip():
                if not is_color(color):
                    color = free_color(p.color for p in self._projects.values())
                self._projects[number] = Project(number, name, color)
        members = get("project_repositories", {})
        for root, numbers in members.items() if isinstance(members, dict) else ():
            if isinstance(numbers, list):
                known = frozenset(n for n in numbers if type(n) is int and n in self._projects)
                if known:
                    self._members[path_key(root)] = root, known
        favorites = get("favorites", [])
        for root in favorites if isinstance(favorites, list) else ():
            if isinstance(root, str):
                self._favorites[path_key(root)] = root
        scope = get("scope", {})
        if isinstance(scope, dict):
            chosen = scope.get("projects")
            numbers = [n for n in chosen if type(n) is int] if isinstance(chosen, list) else []
            self.scope = self._possible(Scope(scope.get("favorites") is True, frozenset(numbers)))

    # facts

    def all(self) -> list[Project]:
        return sorted(self._projects.values(), key=lambda p: (p.name.casefold(), p.id))

    def get(self, number: int) -> Project | None:
        return self._projects.get(number)

    def ids(self, root) -> frozenset[int]:
        found = self._members.get(path_key(root))
        return found[1] if found else frozenset()

    def of(self, root) -> list[Project]:
        """The projects of a repository, by name."""
        found = [self._projects[number] for number in self.ids(root)]
        return sorted(found, key=lambda p: (p.name.casefold(), p.id))

    def members(self, number: int) -> list[str]:
        """The repositories of a project, or those of the list that are in none."""
        return [r for r in self.host.saved_repos() if self._belongs(r, frozenset((number,)))]

    def named(self, name: str) -> Project | None:
        wanted = name.strip().casefold()
        return next((p for p in self._projects.values() if p.name.casefold() == wanted), None)

    def is_favorite(self, root) -> bool:
        return path_key(root) in self._favorites

    def next_color(self) -> str:
        return free_color(project.color for project in self._projects.values())

    # the scope

    def _belongs(self, root, numbers: frozenset[int]) -> bool:
        own = self.ids(root)
        return bool(own & numbers) or (not own and NONE in numbers)

    def shows(self, root) -> bool:
        if self.scope.favorites:
            return self.is_favorite(root)
        return not self.scope.projects or self._belongs(root, self.scope.projects)

    def scope_name(self) -> str:
        if self.scope.favorites:
            return "Favorites"
        numbers = self.scope.projects
        if len(numbers) > 1:
            return f"{len(numbers)} projects"
        if numbers:
            project = self._projects.get(next(iter(numbers)))
            return project.name if project else "No project"
        return "All repositories"

    def _possible(self, scope: Scope) -> Scope:
        """Without the projects that are gone."""
        known = frozenset(n for n in scope.projects if n in self._projects)
        if NONE in scope.projects and self._projects:
            known |= {NONE}
        return replace(scope, projects=frozenset() if scope.favorites else known)

    def show(self, scope: Scope):
        scope = self._possible(scope)
        if scope == self.scope:
            return
        self.scope = scope
        saved = {"favorites": scope.favorites, "projects": sorted(scope.projects)}
        self.host.save_later(lambda: self.host.store.set("scope", saved))
        self.scoped.emit()

    def reveal(self, root):
        """Somebody wants to see this repository, so it cannot be left out."""
        if not self.shows(root):
            self.show(Scope())

    # changes

    def _keep(self, projects: dict, members: dict, favorites: dict) -> bool:
        """Save the new state, and only then use it."""
        rows = {
            "projects": [{"id": p.id, "name": p.name, "color": p.color} for p in projects.values()],
            "project_repositories": {root: sorted(ids) for root, ids in members.values() if ids},
            "favorites": list(favorites.values()),
        }
        if not self.host.save(lambda: self.host.store.set_many(rows)):
            return False
        self._projects, self._favorites = projects, favorites
        self._members = {key: entry for key, entry in members.items() if entry[1]}
        self.changed.emit()
        self.show(self.scope)
        return True

    def set_favorite(self, roots, wanted: bool) -> bool:
        favorites = dict(self._favorites)
        for root in roots:
            if wanted:
                favorites[path_key(root)] = str(root)
            else:
                favorites.pop(path_key(root), None)
        return self._keep(self._projects, self._members, favorites)

    def toggle_favorite(self, roots) -> bool:
        """All of them, unless they are already."""
        return self.set_favorite(roots, not all(map(self.is_favorite, roots)))

    def create(self, name: str, color: str = "", roots=()) -> Project | None:
        number = max(self._projects, default=NONE) + 1
        project = Project(number, name.strip()[:MAX_NAME], color or self.next_color())
        members = self._assigned(self._members, number, {path_key(r): str(r) for r in roots})
        done = self._keep(self._projects | {number: project}, members, self._favorites)
        return project if done else None

    @staticmethod
    def _assigned(members: dict, number: int, roots: dict[str, str]) -> dict:
        """A project has exactly these repositories."""
        found = {}
        for key, (root, ids) in members.items():
            found[key] = root, ids | {number} if key in roots else ids - {number}
        for key, root in roots.items():
            if key not in found:
                found[key] = root, frozenset((number,))
        return found

    def edit(self, number: int, name: str, color: str, roots) -> bool:
        project = Project(number, name.strip()[:MAX_NAME], color)
        # one that is not on the list at the moment is not on screen either
        roots = {path_key(root): str(root) for root in roots}
        members = self._assigned(self._members, number, roots)
        return self._keep(self._projects | {number: project}, members, self._favorites)

    def assign(self, number: int, roots, wanted: bool) -> bool:
        members = dict(self._members)
        for root in roots:
            key = path_key(root)
            ids = self.ids(root)
            members[key] = str(root), ids | {number} if wanted else ids - {number}
        return self._keep(self._projects, members, self._favorites)

    def remove(self, number: int):
        """Delete a project. The repositories stay. Returns what brings it back."""
        project = self._projects.get(number)
        if project is None:
            return None
        roots = {key: root for key, (root, ids) in self._members.items() if number in ids}
        scope = self.scope
        others = {key: value for key, value in self._projects.items() if key != number}
        members = self._assigned(self._members, number, {})
        if not self._keep(others, members, self._favorites):
            return None

        def undo():
            now = self._projects | {number: project}
            members = dict(self._members)
            for key, root in roots.items():
                members[key] = root, self.ids(root) | {number}
            if self._keep(now, members, self._favorites):
                self.show(scope)

        return undo

    def forget(self, paths):
        """The repositories are off the list. Returns what `restore` puts back."""
        keys = {path_key(path) for path in paths}
        members = {key: self._members[key] for key in keys & self._members.keys()}
        favorites = {key: self._favorites[key] for key in keys & self._favorites.keys()}
        if members or favorites:
            self._keep(
                self._projects,
                {key: entry for key, entry in self._members.items() if key not in keys},
                {key: root for key, root in self._favorites.items() if key not in keys},
            )
        return members, favorites

    def restore(self, gone):
        members, favorites = gone
        if not (members or favorites):
            return
        # a project may have been deleted meanwhile
        back = {
            key: (root, frozenset(n for n in ids if n in self._projects))
            for key, (root, ids) in members.items()
        }
        self._keep(self._projects, self._members | back, self._favorites | favorites)
