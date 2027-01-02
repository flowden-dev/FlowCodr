"""What happened in the repositories since the last look at their servers. No Qt here.

`Ledger` remembers where each server was. It gets every answer of a server, whoever asked, and
returns what is new in it, so nothing is told twice."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace

from .sounds import NAMES
from .storage import path_key
from .updates import UpdateState

COMMITS, OWN, BRANCH, TAG = "commits", "own", "branch", "tag"
FAILED, BUILT, PATCHED, CRASHED = "failed", "built", "patched", "crashed"
FOUND = "found"


@dataclass(frozen=True)
class Kind:
    name: str
    text: str
    icon: str
    tone: str
    on: bool
    sound: str


KINDS = (
    Kind(COMMITS, "New commits", "commit", "signal", True, "drop"),
    Kind(OWN, "Own commits from elsewhere", "person", "dim", False, "none"),
    Kind(BRANCH, "New branches", "branch", "violet", False, "none"),
    Kind(TAG, "New tags", "tag", "warn", True, "drop"),
    Kind(FAILED, "Failed builds", "x-circle", "error", True, "low"),
    Kind(BUILT, "Finished builds", "hammer", "ok", False, "chime"),
    Kind(CRASHED, "Crashed programs", "bug", "error", True, "low"),
    Kind(FOUND, "Investigator", "search", "signal", True, "chime"),
    Kind(PATCHED, "Patch all", "patch", "ok", True, "chime"),
)
KIND = {kind.name: kind for kind in KINDS}
# those that come from a server. The others only matter while another program is in front
REMOTE = (COMMITS, OWN, BRANCH, TAG)
# more repositories than this in one go become a single message
MANY = 3


@dataclass(frozen=True)
class News:
    kind: str
    root: str
    # who, or what it is about
    title: str
    text: str
    # of the person, for the picture
    person: str = ""
    email: str = ""
    # how many there are besides the one in the text
    more: int = 0
    oid: str = ""
    # of a message that stands for several
    roots: tuple[str, ...] = field(default=())


SECONDS, MINUTES = (2, 120), (1, 2, 5, 10, 30, 60)
EVERYWHERE, FAVORITES, PROJECT = "all", "favorites", "project:"
SIDES = ("right", "left")
# what happens to a message in a certain situation, from nothing special to the quietest
SHOW, MUTE, HOLD, HIDE = "show", "mute", "hold", "hide"
QUIETNESS = (SHOW, MUTE, HOLD, HIDE)
# the situations with what can be chosen. Held messages come afterwards
GAMING = ((HOLD, "Show later"), (MUTE, "No sound"), (SHOW, "Show"))
WATCHING = ((HOLD, "Show later"), (MUTE, "No sound"), (SHOW, "Show"))
IN_FRONT = ((SHOW, "Show"), (MUTE, "No sound"), (HIDE, "Hide"))


@dataclass(frozen=True)
class Wishes:
    """What the user set for notifications. A wrong value falls back to its default."""

    on: bool = True
    # the kinds that are shown, and the sound of each one
    shown: frozenset[str] = frozenset(kind.name for kind in KINDS if kind.on)
    sounds: tuple[tuple[str, str], ...] = tuple((kind.name, kind.sound) for kind in KINDS)
    # one switch for all of them
    sound: bool = True
    volume: int = 70
    file: str = ""
    seconds: int = 8
    # stays until somebody closes it
    stays: bool = False
    side: str = "right"
    scope: str = EVERYWHERE
    minutes: int = 2
    # while FlowCodr is in front, during games and everything else that has the whole screen, and
    # while a video plays anywhere
    in_front: str = SHOW
    gaming: str = HOLD
    watching: str = MUTE
    # programs that count as a game while they are in front, such as `player.exe`
    programs: tuple[str, ...] = ()
    # closing the window leaves the program running
    tray: bool = False

    @classmethod
    def load(cls, data) -> Wishes:
        data = data if isinstance(data, dict) else {}
        usual, values = cls(), {}
        for name in ("on", "stays", "sound", "tray"):
            values[name] = data[name] if isinstance(data.get(name), bool) else getattr(usual, name)
        for name, low, high in (("volume", 0, 100), ("seconds", *SECONDS)):
            number = data.get(name)
            values[name] = (
                min(high, max(low, number)) if type(number) is int else getattr(usual, name)
            )
        for name in ("file", "scope"):
            values[name] = data[name] if isinstance(data.get(name), str) else getattr(usual, name)
        values["side"] = data.get("side") if data.get("side") in SIDES else usual.side
        values["minutes"] = data.get("minutes") if data.get("minutes") in MINUTES else usual.minutes
        # two switches of earlier versions are choices now
        if data.get("front") is False:
            values["in_front"] = HIDE
        if data.get("quiet") is False:
            values["gaming"] = SHOW
        for name, known in (("in_front", IN_FRONT), ("gaming", GAMING), ("watching", WATCHING)):
            if data.get(name) in [key for key, _ in known]:
                values[name] = data[name]
        rows = data["programs"] if isinstance(data.get("programs"), list | tuple) else ()
        values["programs"] = tuple(row for row in rows if isinstance(row, str) and row)
        if isinstance(data.get("shown"), list):
            values["shown"] = frozenset(name for name in data["shown"] if name in KIND)
        chosen = data.get("sounds") if isinstance(data.get("sounds"), dict) else {}
        known = {name for name, _ in NAMES}
        values["sounds"] = tuple(
            (name, chosen[name] if chosen.get(name) in known else sound)
            for name, sound in usual.sounds
        )
        return cls(**values)

    def dump(self) -> dict:
        return asdict(self) | {"shown": sorted(self.shown), "sounds": dict(self.sounds)}

    def sound_of(self, kind: str) -> str:
        return dict(self.sounds).get(kind, "none")

    def wants(self, kind: str) -> bool:
        return self.on and kind in self.shown

    def quietness(self, in_front: bool, gaming: bool, watching: bool) -> str:
        """The quietest of what counts at the moment."""
        found = [SHOW]
        for now, wish in (
            (in_front, self.in_front),
            (gaming, self.gaming),
            (watching, self.watching),
        ):
            if now:
                found.append(wish)
        return max(found, key=QUIETNESS.index)


def _commit_news(state: UpdateState, last: str, own: str) -> Iterable[News]:
    fresh = []
    for commit in state.commits:
        if last and commit.oid == last:
            break
        fresh.append(commit)
    mine = [c for c in fresh if own and c.email.casefold() == own.casefold()]
    others = [c for c in fresh if c not in mine]
    # the list is cut for a branch that is far behind
    cut = max(0, state.behind - len(state.commits)) if len(fresh) == len(state.commits) else 0
    for kind, commits, missing in ((COMMITS, others, cut), (OWN, mine, 0)):
        if commits:
            top = commits[0]
            people = dict.fromkeys(c.author for c in commits)
            title = top.author if len(people) == 1 else f"{top.author} +{len(people) - 1}"
            more = len(commits) - 1 + missing
            root = str(state.root)
            yield News(kind, root, title, top.subject, top.author, top.email, more, top.oid)


class Ledger:
    """The last known state of every server. `dump` and `load` keep it between two starts."""

    def __init__(self, saved=None):
        self._tips: dict[str, str] = {}
        self._refs: dict[str, frozenset[str]] = {}
        saved = saved if isinstance(saved, dict) else {}
        for key, tip in saved.items():
            if isinstance(tip, str) and tip.isalnum():
                self._tips[key] = tip

    def dump(self) -> dict[str, str]:
        return dict(self._tips)

    def forget(self, roots):
        for root in roots:
            self._tips.pop(path_key(root), None)
            self._refs.pop(path_key(root), None)

    def heard(self, state: UpdateState) -> list[News]:
        """What an answer brings. The first one of a repository is only remembered, unless it has
        commits that are not here yet."""
        found: list[News] = []
        if state.status not in ("current", "behind", "diverged") or not state.tip:
            return found
        key = path_key(state.root)
        last = self._tips.get(key, "")
        if state.tip != last:
            self._tips[key] = state.tip
            if state.behind:
                found += _commit_news(state, last, state.own)
        if state.refs is not None:
            found += self._named(key, state)
        return found

    def _named(self, key: str, state: UpdateState) -> Iterable[News]:
        names = frozenset(state.refs)
        known = self._refs.get(key)
        self._refs[key] = names
        for name in sorted(names - known) if known is not None else ():
            root, oid = str(state.root), state.refs[name]
            if name.startswith("refs/tags/"):
                yield News(TAG, root, name.removeprefix("refs/tags/"), "New tag", oid=oid)
            elif name.startswith("refs/heads/"):
                yield News(BRANCH, root, name.removeprefix("refs/heads/"), "New branch", oid=oid)


def _joined(news: list[News]) -> list[News]:
    """Several messages about the commits of one repository become one. That happens when they
    were held for a while."""
    found: dict = {}
    for at, item in enumerate(news):
        key = (item.kind, item.root) if item.kind in (COMMITS, OWN) else at
        last = found.pop(key, None)
        found[key] = replace(item, more=item.more + last.more + 1) if last is not None else item
    return list(found.values())


def gathered(news: list[News], name_of=str) -> list[News]:
    """What is shown of news that came together. Many repositories become one message."""
    news = _joined(news)
    repositories = dict.fromkeys(item.root for item in news if item.kind in REMOTE)
    if len(repositories) <= MANY:
        return news
    remote = [item for item in news if item.kind in REMOTE]
    count = sum(1 + item.more for item in remote if item.kind in (COMMITS, OWN))
    names = [name_of(root) for root in repositories]
    text = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    title = f"{count:,} new commits" if count else f"News in {len(names)} repositories"
    together = News(remote[0].kind, remote[0].root, title, text, roots=tuple(repositories))
    return [together, *(item for item in news if item.kind not in REMOTE)]
