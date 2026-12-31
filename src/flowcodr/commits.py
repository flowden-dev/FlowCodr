"""What is going on in a repository: its branch, local changes and the latest commits.

Only reads, and starts as few Git programs as possible, because the view of the repositories
asks for up to fifty of them at once. No Qt in here."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from . import cancel
from .comparison import Comparison
from .engine import MAX_FILE_BYTES, MAX_INDEX_OUTPUT, Engine, FileState, history_mark
from .git import GitError
from .patch import PatchError
from .updates import LINK, clean_detail

COMMITS = 100
# an update with more commits than usual is still listed completely
MAX_COMMITS = 5000
CHANGED_NAMES = 8
# changed files whose time is looked at
TOUCHED_FILES = 1000
FIELDS = ("%H", "%P", "%aN", "%aE", "%at", "%ct", "%D", "%s")
# stands for the files that were changed and not committed yet
WORK = "work"
# new files whose lines are counted, and how large they may be for it
COUNTED_FILES, COUNTED_BYTES = 200, 1024 * 1024
# what Git calls a commit without any files
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
KINDS = {"A": "Added", "D": "Deleted", "R": "Renamed", "C": "Copied"}
# files of Git that are there until the work is finished
UNFINISHED = (
    ("MERGE_HEAD", "Merge"),
    ("rebase-merge", "Rebase"),
    ("rebase-apply", "Rebase"),
    ("CHERRY_PICK_HEAD", "Cherry-pick"),
    ("REVERT_HEAD", "Revert"),
)
# folders that hold thousands of others and never a repository of the user
SKIPPED_FOLDERS = frozenset(("node_modules", "$recycle.bin", "system volume information"))
SEARCHED_FOLDERS = 3000


@dataclass(frozen=True)
class Seen:
    """Where the branches were when the user looked last."""

    tips: tuple[str, ...] = ()
    when: float = 0.0


NOTHING_SEEN = Seen()


@dataclass(frozen=True)
class Commit:
    root: str
    oid: str
    author: str
    email: str
    # when it was made, and when it got its place in the branch
    written: int
    when: int
    subject: str
    parents: tuple[str, ...] = ()
    # on the server and not here
    incoming: bool = False
    # here and not on the server
    outgoing: bool = False
    # from somebody else since the last look
    new: bool = False
    tags: tuple[str, ...] = ()

    @cached_property
    def _text(self) -> str:
        words = self.subject, self.author, self.email, Path(self.root).name, *self.tags
        return "\n".join(words).casefold()

    def matches(self, words: Iterable[str]) -> bool:
        return all(word in self._text or self.oid.startswith(word) for word in words)


@dataclass(frozen=True)
class Look:
    """The state of a repository on this computer. Nothing in it comes from the network."""

    root: str
    # why nothing could be read, in one sentence
    problem: str = ""
    missing: bool = False
    branch: str = ""
    upstream: str = ""
    head: str = ""
    ahead: int = 0
    behind: int = 0
    changed: int = 0
    conflicts: int = 0
    # a merge or something like it that was not finished
    unfinished: str = ""
    names: tuple[str, ...] = ()
    # when one of the changed files was written last
    touched: float = 0.0
    # the page of the repository on GitHub and similar servers
    page: str = ""
    # the same for the server that has the commits, which nobody knows of a branch without one
    server: str = ""
    commits: tuple[Commit, ...] = ()
    # the server's commit the list was read with, and what it depends on
    tip: str = ""
    mark: tuple = ()
    count: int = COMMITS
    # there are older commits that were not read
    more: bool = False
    seen: Seen = field(default=NOTHING_SEEN, compare=False)

    @property
    def tips(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(oid for oid in (self.head, self.tip) if oid))

    @property
    def work(self) -> Commit | None:
        """The changed files as the first line of the list."""
        if not self.changed:
            return None
        when = int(self.touched)
        text = "1 changed file" if self.changed == 1 else f"{self.changed:,} changed files"
        return Commit(self.root, WORK, "", "", when, when, text, (self.head,))


def git_folder(root: Path) -> Path | None:
    """The folder with the data of Git, also of a worktree or a submodule. Starts no Git."""
    place = root / ".git"
    try:
        if place.is_dir():
            return place
        text = place.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return None
    target = text.partition("gitdir:")[2].strip()
    return (root / target).resolve() if target else None


def mark_of(root: Path, branch: str, upstream: str) -> tuple:
    """Changes with every commit, fetch and switch of the branch."""
    folder = git_folder(root)
    if folder is None:
        return ()
    try:
        tags = (common_folder(folder) / "refs" / "tags").stat().st_mtime_ns
    except OSError:
        tags = 0
    return *history_mark(folder, branch, upstream), tags


def common_folder(folder: Path) -> Path:
    """Where a worktree shares its data with the others."""
    try:
        return folder / (folder / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        return folder


def head_of(root: Path) -> str:
    """The commit that is checked out, or nothing. Starts no Git."""
    folder = git_folder(root)
    if folder is None:
        return ""
    try:
        text = (folder / "HEAD").read_text(encoding="utf-8").strip()
        if not text.startswith("ref: "):
            return text
        name, common = text[5:].strip(), common_folder(folder)
        for place in (folder / name, common / name):
            if place.is_file():
                return place.read_text(encoding="utf-8").strip()
        for line in (common / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(f" {name}"):
                return line.split(" ", 1)[0]
    except (OSError, ValueError):
        pass
    return ""


def page_of(root: Path, upstream: str = "") -> str:
    """The page of the repository in the browser, from the settings of Git, or only that of the
    server an upstream is on. Starts no Git."""
    folder = git_folder(root)
    if folder is None:
        return ""
    try:
        text = (common_folder(folder) / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    remotes, name = [], ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = _REMOTE.match(line)
            name = section[1] if section else ""
        elif upstream and not upstream.startswith(f"{name}/"):
            continue
        elif name and line.partition("=")[0].strip().casefold() == "url":
            remotes.append(f"remote.{name}.url {line.partition('=')[2].strip().strip(chr(34))}")
    address = address_of("\n".join(remotes), "")
    return address.rsplit("/-/", 1)[0] if "/-/" in address else address.rsplit("/", 2)[0]


def look(
    engine: Engine,
    root: str,
    tip: str = "",
    seen: Seen = NOTHING_SEEN,
    before: Look | None = None,
    count: int = COMMITS,
    asked_at: str = "",
) -> Look:
    """`tip` is the commit the server had at the last check, when the branch was at `asked_at`.
    With `before` the commits are only read again when there may be others."""
    place = Path(root)
    if not place.is_dir():
        return Look(root, "The folder no longer exists.", missing=True)
    try:
        return _look(engine, root, tip, seen, before, count, asked_at)
    except (PatchError, OSError, ValueError) as exc:
        return Look(root, _reason(str(exc)))


def _reason(detail: str) -> str:
    detail = clean_detail(detail)
    if "not a git repository" in detail.casefold():
        return "This is no Git repository any more."
    if "dubious ownership" in detail.casefold():
        return "The folder belongs to another user, so Git does not open it."
    lines = [line.strip() for line in detail.splitlines() if line.strip()]
    text = (lines[0] if lines else "Git gave no reason").removeprefix("fatal: ")
    return f"{text[:1].upper()}{text[1:].rstrip('.')}."


def _look(
    engine: Engine,
    root: str,
    tip: str,
    seen: Seen,
    before: Look | None,
    count: int,
    asked_at: str,
) -> Look:
    place, git = Path(root), engine.git
    listing = git.run(
        place,
        "status",
        "--porcelain=v2",
        "--branch",
        "-z",
        "--no-renames",
        "--ignore-submodules=dirty",
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    facts, names = {}, []
    changed = conflicts = 0
    touched = 0.0
    for entry in listing.stdout.split(b"\0"):
        if entry.startswith(b"# branch."):
            key, _, value = entry[9:].decode("utf-8", "replace").partition(" ")
            facts[key] = value
        elif entry[:2] in (b"1 ", b"u ", b"? "):
            changed += 1
            conflicts += entry[:1] == b"u"
            if changed <= TOUCHED_FILES:
                # the path follows after a fixed number of facts
                skip = {b"1": 8, b"u": 10, b"?": 1}[entry[:1]]
                path = entry.split(b" ", skip)[skip]
                if len(names) < CHANGED_NAMES:
                    names.append(path.decode("utf-8", "replace"))
                touched = max(touched, written_at(place / os.fsdecode(path)))
    head = facts.get("oid", "")
    head = "" if head == "(initial)" else head
    if asked_at not in ("", head):
        # the answer was for another commit
        tip = ""
    branch = facts.get("head", "")
    branch = "" if branch == "(detached)" else branch
    upstream = facts.get("upstream", "")
    ahead, behind = (abs(int(n)) for n in facts.get("ab", "+0 -0").split())
    mark = mark_of(place, branch, upstream)
    folder = git_folder(place)
    states = [word for name, word in UNFINISHED if folder is not None and (folder / name).exists()]
    base = {
        "root": root,
        "branch": branch,
        "upstream": upstream,
        "head": head,
        "ahead": ahead,
        "behind": behind,
        "changed": changed,
        "conflicts": conflicts,
        "unfinished": states[0] if states else "",
        "names": tuple(names),
        "touched": touched,
        "page": page_of(place),
        "server": page_of(place, upstream) if upstream and "ab" in facts else "",
        "tip": tip,
        "mark": mark,
        "seen": seen,
        "count": count,
    }
    if (
        before is not None
        and not before.problem
        and mark
        and (before.mark, before.tip, before.head) == (mark, tip, head)
        and (before.seen, before.count) == (seen, count)
    ):
        return Look(**base, commits=before.commits, more=before.more)
    cancel.check()
    found = _commits(engine, base)
    return Look(**base, commits=found, more=len(found) >= count)


def written_at(path: Path) -> float:
    try:
        return path.lstat().st_mtime
    except (OSError, ValueError):
        return 0.0


def written_since(engine: Engine, root: Path, built: str, moment: float, matters) -> int:
    """How many files are newer than a build of a commit: changed here, committed or pulled."""
    git = engine.git
    listing = git.run(
        root,
        "status",
        "--porcelain=v2",
        "-z",
        "--no-renames",
        "--ignore-submodules=dirty",
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    paths = set()
    for entry in listing.stdout.split(b"\0"):
        skip = {b"1 ": 8, b"u ": 10, b"? ": 1}.get(entry[:2])
        if skip:
            paths.add(os.fsdecode(entry.split(b" ", skip)[skip]))
    head = head_of(root)
    if built and head and built != head:
        moved = git.run(
            root,
            *("diff", "--name-only", "-z", "--no-renames", built, head, "--"),
            max_output=MAX_INDEX_OUTPUT,
        )
        if moved.code:
            # the commit that was built is gone
            return 1
        paths |= {os.fsdecode(name) for name in moved.stdout.split(b"\0") if name}
    elif not built and head:
        when = git.run(root, "log", "-1", "--format=%ct", "HEAD", "--").stdout.strip()
        if when.isdigit() and int(when) > moment:
            return 1
    return sum(matters([path]) and written_at(root / path) > moment for path in paths)


def _oids(git, place: Path, *what: str) -> set[str] | None:
    """The commits of a range, or None when one of its ends is gone."""
    found = git.run(place, "rev-list", f"--max-count={MAX_COMMITS}", *what, "--")
    return set(found.stdout.decode().split()) if found.code == 0 else None


def _commits(engine: Engine, base: dict) -> tuple[Commit, ...]:
    git, root, place = engine.git, base["root"], Path(base["root"])
    head, tip = base["head"], base["tip"]
    tracking = f"refs/remotes/{base['upstream']}"
    ends = [head] if head else []
    incoming: set[str] = set()
    outgoing: set[str] = set()
    if tip or base["behind"]:
        missing = _oids(git, place, tip or tracking, *([f"^{head}"] if head else []))
        if missing:
            incoming = missing
            # first, so it is above commits of the same second
            ends.insert(0, tip or tracking)
    if head and base["ahead"]:
        # another program may have pushed since the last check
        servers = [f"^{tracking}", *([f"^{tip}"] if tip else [])]
        outgoing = _oids(git, place, head, *servers) or set()
    if not ends:
        return ()
    count = base["count"]
    if incoming:
        count = min(MAX_COMMITS, max(count, len(incoming) + COMMITS // 5))
    listing = git.run(
        place,
        "log",
        f"--max-count={count}",
        "--encoding=UTF-8",
        "--decorate-refs=refs/tags/",
        "-z",
        f"--format={'%x00'.join(FIELDS)}",
        *ends,
        "--",
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    parts = listing.stdout.decode("utf-8", "replace").split("\0")
    rows = [parts[i : i + len(FIELDS)] for i in range(0, len(parts) - len(FIELDS) + 1, len(FIELDS))]
    new = _unseen(engine, place, base, ends, rows, incoming)
    return tuple(
        Commit(
            root,
            oid,
            author,
            email,
            int(written or 0),
            int(when or 0),
            subject,
            tuple(parents.split()),
            oid in incoming,
            oid in outgoing,
            oid in new,
            tuple(tag.removeprefix("tag: ") for tag in tags.split(", ") if tag),
        )
        for oid, parents, author, email, written, when, tags, subject in rows
    )


def _unseen(engine: Engine, place: Path, base: dict, ends: list, rows: list, incoming) -> set[str]:
    """Commits since the last look. The user's own ones are no news, unless they still have to
    come here from another computer."""
    seen, git = base["seen"], engine.git
    if not seen.tips or {base["head"], *ends} <= {"", *seen.tips}:
        return set(incoming)
    found = _oids(git, place, *ends, *(f"^{oid}" for oid in seen.tips))
    if found is None:
        # the branch was written anew
        found = {row[0] for row in rows if int(row[5] or 0) > seen.when}
    if found - incoming:
        own = git.run(place, "config", "user.email").stdout.decode("utf-8", "replace").strip()
        mine = {row[0] for row in rows if own and row[3].casefold() == own.casefold()}
        found -= mine
    return found | incoming


# one commit


@dataclass(frozen=True)
class Changed:
    """A file of a commit."""

    path: str
    old_path: str
    kind: str
    old: str
    new: str
    counts: tuple[int, int] | None = None
    # another repository inside this one
    link: bool = False
    # the new version is the file in the folder
    work: bool = False

    @property
    def binary(self) -> bool:
        return self.counts is None and not self.link


@dataclass(frozen=True)
class Details:
    commit: Commit
    body: str
    committer: str
    files: tuple[Changed, ...]
    # the page of the commit on GitHub and similar servers
    address: str = ""


def details(engine: Engine, commit: Commit) -> Details:
    """The whole message and the files. A merge is compared with the branch it went into."""
    git, place = engine.git, Path(commit.root)
    if commit.oid == WORK:
        return Details(commit, "", "", _work(git, place, commit.parents[0]))
    shown = git.run(
        place, "log", "-1", "--encoding=UTF-8", "--format=%B%x00%cN", commit.oid, "--"
    ).require()
    body, _, committer = shown.stdout.decode("utf-8", "replace").rstrip("\n").partition("\0")
    cancel.check()
    ends = (commit.parents[0], commit.oid) if commit.parents else ("--root", commit.oid)
    listing = git.run(
        place,
        "diff-tree",
        "-r",
        "-z",
        "-M",
        "--no-commit-id",
        "--no-ext-diff",
        "--no-textconv",
        "--no-abbrev",
        "--raw",
        "--numstat",
        *ends,
        "--",
        max_output=MAX_INDEX_OUTPUT,
    )
    if listing.code and commit.parents:
        # the oldest commit of a shallow clone, its parent was never downloaded
        raise PatchError("The commit before this one is not on this computer.")
    listing.require()
    remotes = git.run(place, "config", "--get-regexp", r"^remote\..*\.url$").stdout
    return Details(
        commit,
        body.strip("\n"),
        committer,
        parse_changes(listing.stdout),
        address_of(remotes.decode("utf-8", "replace"), commit.oid),
    )


def _work(git, place: Path, head: str) -> tuple[Changed, ...]:
    """The changed files of the folder, compared with the last commit."""
    listing = git.run(
        place,
        "diff",
        "-z",
        "-M",
        "--no-ext-diff",
        "--no-textconv",
        "--no-abbrev",
        "--ignore-submodules=dirty",
        "--raw",
        "--numstat",
        head or EMPTY_TREE,
        "--",
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    cancel.check()
    names = git.run(
        place,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    files = [replace(file, work=True) for file in parse_changes(listing.stdout)]
    for i, name in enumerate(part for part in names.stdout.split(b"\0") if part):
        path, lines = os.fsdecode(name), None
        # a folder is a repository of its own
        if i < COUNTED_FILES and not path.endswith("/"):
            cancel.check()
            lines = _lines_of(place / path)
        counts = (0, lines) if lines is not None else None
        files.append(
            Changed(path, path, "Added", "", "", counts, link=path.endswith("/"), work=True)
        )
    return tuple(files)


def _lines_of(path: Path) -> int | None:
    try:
        if path.stat().st_size > COUNTED_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data.count(b"\n") + (data[-1:] not in (b"", b"\n"))


def parse_changes(data: bytes) -> tuple[Changed, ...]:
    """The output of diff-tree with --raw and --numstat, separated by zero bytes."""
    parts = [part.decode("utf-8", "surrogateescape") for part in data.split(b"\0")]
    files: dict[str, list] = {}
    at = 0
    while at < len(parts):
        head = parts[at].lstrip("\n")
        if head.startswith(":"):
            old_mode, new_mode, old, new, letter = head[1:].split()
            moved = letter[0] in "RC"
            old_path, path = parts[at + 1], parts[at + 2] if moved else parts[at + 1]
            kind = KINDS.get(letter[0], "Modified")
            files[path] = [path, old_path, kind, old, new, None, LINK in (old_mode, new_mode)]
            at += 3 if moved else 2
        elif head.count("\t") >= 2:
            added, removed, path = head.split("\t", 2)
            if not path:
                path = parts[at + 2]
                at += 2
            if path in files and added != "-":
                files[path][5] = int(removed), int(added)
            at += 1
        else:
            at += 1
    return tuple(Changed(*facts) for facts in files.values())


# where the page of a commit is, by the name of the server
_PAGES = {"github.com": "commit", "gitlab.com": "-/commit", "codeberg.org": "commit"}
_PAGES["bitbucket.org"] = "commits"
_REMOTE = re.compile(r'^\[remote\s+"(.+)"\]', re.IGNORECASE)
_ADDRESS = re.compile(
    r"^(?:https?://(?:[^/@\s]+@)?|ssh://(?:[^/@\s]+@)?|[^/@\s]+@)([\w.-]+)(?::\d+)?[/:]"
    r"([\w.~/-]+?)(?:\.git)?/?$"
)


def address_of(remotes: str, oid: str) -> str:
    """The page of a commit in the browser, or nothing for a server without a known one."""
    found = []
    for line in remotes.splitlines():
        name, _, url = line.partition(" ")
        match = _ADDRESS.match(url.strip())
        if match and match[1].casefold() in _PAGES and ".." not in match[2]:
            host = match[1].casefold()
            address = f"https://{host}/{match[2].strip('/')}/{_PAGES[host]}/{oid}"
            found.append((name != "remote.origin.url", address))
    return min(found)[1] if found else ""


def comparison(engine: Engine, commit: Commit, changed: Changed, encoding: str = "Auto"):
    """Both versions of a file, ready to be compared."""
    states = []
    for path, oid in ((changed.old_path, changed.old), (changed.path, changed.new)):
        if changed.work and states and not changed.link:
            states.append(_as_in_git(_file_now(Path(commit.root), path), states[0], changed))
            break
        if changed.link or not oid.strip("0"):
            states.append(FileState(path, None))
            continue
        try:
            found = engine.git.run(
                Path(commit.root), "cat-file", "blob", oid, max_output=MAX_FILE_BYTES
            )
        except GitError as exc:
            if "exceeded its limit" in str(exc):
                raise PatchError("The file is larger than 32 MiB.") from exc
            raise
        states.append(FileState(path, found.require().stdout))
        cancel.check()
    return Comparison(states[0], states[1], changed.path, encoding)


def _as_in_git(now: FileState, before: FileState, changed: Changed) -> FileState:
    """Git writes text files with the line endings of Windows into the folder, and does not count
    that as a change."""
    old, new = before.content or b"", now.content or b""
    whole = changed.counts is None or changed.counts[0] >= max(1, old.count(b"\n"))
    if whole or b"\r" in old or new.count(b"\r\n") != new.count(b"\n"):
        return now
    return FileState(now.path, new.replace(b"\r\n", b"\n"))


def _file_now(root: Path, path: str) -> FileState:
    place = root / path
    try:
        if place.is_symlink():
            return FileState(path, os.fsencode(os.readlink(place)))
        if place.stat().st_size > MAX_FILE_BYTES:
            raise PatchError("The file is larger than 32 MiB.")
        return FileState(path, place.read_bytes())
    except FileNotFoundError:
        return FileState(path, None)
    except OSError as exc:
        raise PatchError(f"The file could not be read: {exc.strerror}") from exc


# more than one repository


def pull(engine: Engine, root: str, state, young: bool):
    """Check again unless the last check is young, and move the branch forward if the server has
    more. Returns the state and what was updated, or nothing if there was nothing to do."""
    from .updates import check, update

    if state is None or not young or state.status != "behind" or not state.unchanged():
        state = check(engine, Path(root))
    return state, update(engine, state) if state.status == "behind" else None


def repositories_in(engine: Engine, folder: Path) -> tuple[Path, ...]:
    """The repository a folder belongs to, or those one or two levels below it."""
    try:
        return (_top(engine, folder),)
    except PatchError as exc:
        if git_folder(folder) is not None or "not a git repository" not in str(exc).casefold():
            raise
    found, looked = [], 0
    level = [folder]
    for _ in range(2):
        below = []
        for place in level:
            for child in _folders(place):
                cancel.check()
                looked += 1
                if looked > SEARCHED_FOLDERS:
                    break
                (found if git_folder(child) is not None else below).append(child)
        level = below
    return tuple(sorted(found, key=lambda place: str(place).casefold()))


def _top(engine: Engine, folder: Path) -> Path:
    shown = engine.git.run(folder, "rev-parse", "--show-toplevel").require().stdout
    return Path(os.fsdecode(shown.rstrip(b"\r\n"))).resolve()


def _folders(place: Path) -> list[Path]:
    try:
        with os.scandir(place) as entries:
            return [
                Path(entry.path)
                for entry in entries
                if not entry.name.startswith(".")
                and entry.name.casefold() not in SKIPPED_FOLDERS
                and entry.is_dir(follow_symlinks=False)
            ]
    except OSError:
        return []


def seen_now(found: Look) -> Seen:
    return Seen(found.tips, time.time())
