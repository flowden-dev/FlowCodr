"""Compare a branch with its server, and fast-forward it when the user wants that.

A check asks the server for one branch and at most downloads its objects. It changes no
ref, no index and no file, so it can be cancelled at any time. An update only ever moves
the branch forward. It never merges, rebases, stashes or overwrites local work."""

from __future__ import annotations

import logging
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from . import gitfiles
from .engine import MAX_INDEX_OUTPUT, Engine, _chunks, history_mark
from .git import GitError
from .patch import Patch, PatchError
from .storage import repository_lock
from .wire import Unfit

CHECK_TIMEOUT = 30
FETCH_TIMEOUT = 300
UPDATE_TIMEOUT = 1800
MAX_COMMITS = 30
QUIET = {"GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never"}
NO_UPKEEP = ("-c", "gc.auto=0", "-c", "maintenance.auto=false")
LINK = "160000"
# what a check can look at besides the branch itself
EVERYTHING = ("refs/heads/", "refs/tags/")


class UpdateError(PatchError):
    """The repository was not updated."""


@dataclass(frozen=True)
class Incoming:
    short: str
    author: str
    subject: str
    oid: str = ""
    email: str = ""


@dataclass(frozen=True)
class UpdateState:
    """`status` is current, behind, diverged, untracked or failed.

    Untracked means there is no server branch to compare with, so there is nothing to ask."""

    root: Path
    status: str
    branch: str = ""
    upstream: str = ""
    tracking: str = ""
    remote: str = ""
    head: str = ""
    tip: str = ""
    ahead: int = 0
    behind: int = 0
    commits: tuple[Incoming, ...] = ()
    paths: frozenset[str] = frozenset()
    problem: str = ""
    detail: str = ""
    # the name of the branch on the server, and the address when the files of Git tell it
    source: str = ""
    address: str = field(default="", repr=False)
    git_dir: Path | None = None
    mark: tuple = ()
    # the address in the commits of the user
    own: str = field(default="", compare=False, repr=False)
    # every branch and tag of the server, when somebody wanted to know
    refs: dict[str, str] | None = field(default=None, compare=False, repr=False)

    def unchanged(self) -> bool:
        """No commit, fetch or branch switch happened since the check."""
        return self.git_dir is not None and self.mark == history_mark(self.git_dir, self.branch, "")

    def installed(self) -> UpdateState:
        """The state right after this update."""
        mark = history_mark(self.git_dir, self.branch, "") if self.git_dir else ()
        return replace(
            self,
            status="current",
            head=self.tip,
            behind=0,
            commits=(),
            paths=frozenset(),
            mark=mark,
        )

    @property
    def name(self) -> str:
        return self.root.name or str(self.root)

    @property
    def missing(self) -> str:
        return "1 commit" if self.behind == 1 else f"{self.behind} commits"


@dataclass(frozen=True)
class Updated:
    root: Path
    branch: str
    upstream: str
    commits: int
    files: int
    submodules: tuple[str, ...]


@dataclass(frozen=True)
class _Change:
    path: str
    old_mode: str
    new_mode: str
    old: str
    new: str

    @property
    def added(self) -> bool:
        return self.old_mode == "000000"

    @property
    def deleted(self) -> bool:
        return self.new_mode == "000000"

    @property
    def link(self) -> bool:
        return LINK in (self.old_mode, self.new_mode)


def clean_detail(text: str) -> str:
    """Git's message without credentials that are part of an address."""
    return re.sub(r"(?<=//)[^/@\s]+@", "", text)


def reason(detail: str) -> str:
    """One plain sentence for the usual reasons why a server does not answer."""
    known = (
        (r"timed out after", "The server did not answer in time."),
        (
            r"could not resolve|failed to connect|connection (refused|timed out|reset)"
            r"|network is unreachable|operation timed out|couldn't connect",
            "The server could not be reached. Are you online?",
        ),
        (
            r"authentication failed|could not read (username|password)|permission denied"
            r"|terminal prompts disabled|invalid credentials|host key verification",
            "Git could not sign in to the server.",
        ),
        (
            r"repository .*not found|does not appear to be a git repository|does not exist",
            "The server does not know this repository.",
        ),
    )
    for pattern, message in known:
        if re.search(pattern, detail, re.IGNORECASE):
            return message
    lines = [line.strip() for line in clean_detail(detail).splitlines() if line.strip()]
    fatal = next((line for line in lines if line.startswith(("fatal:", "error:"))), "")
    text = (fatal or (lines[0] if lines else "Git gave no reason")).split(": ", 1)[-1]
    return f"{text[:1].upper()}{text[1:].rstrip('.')}."


def check(
    engine: Engine,
    root: Path,
    prompts: bool = False,
    before: UpdateState | None = None,
    everything: bool = False,
) -> UpdateState:
    """Ask the server whether the current branch has new commits. Changes no ref and no file.

    With the last answer in `before` nothing is worked out again as long as both sides are where
    they were. `everything` also brings the other branches and the tags."""
    try:
        return _check(engine, root, prompts, before, everything)
    except (PatchError, OSError, ValueError) as exc:
        return UpdateState(root, "failed", problem=reason(str(exc)), detail=clean_detail(str(exc)))


def _from_files(root: Path) -> UpdateState | None:
    """What has to be known before the server is asked, without starting Git."""
    found = gitfiles.standing(root)
    if found is None:
        return None
    if found.upstream is None:
        return UpdateState(root, "untracked", found.branch)
    return UpdateState(
        root,
        "failed",
        found.branch,
        found.upstream.short,
        found.upstream.tracking,
        found.upstream.remote,
        found.head,
        git_dir=found.git_dir,
        mark=history_mark(found.git_dir, found.branch, ""),
        source=found.upstream.ref,
        address=found.upstream.url,
    )


def _from_git(engine: Engine, root: Path) -> UpdateState:
    """The same, for everything the files do not tell plainly."""
    git = engine.git
    head_ref = git.run(root, "symbolic-ref", "--quiet", "HEAD").stdout.decode().strip()
    if not head_ref.startswith("refs/heads/"):
        return UpdateState(root, "untracked")
    branch = head_ref.removeprefix("refs/heads/")
    fields = "%00".join(
        f"%(upstream{part})" for part in ("", ":short", ":remotename", ":remoteref")
    )
    described = git.run(root, "for-each-ref", f"--format={fields}", head_ref).require().stdout
    parts = described.decode("utf-8", "surrogateescape").rstrip("\r\n").split("\0")
    if len(parts) != 4 or not all(parts):
        return UpdateState(root, "untracked", branch)
    tracking, upstream, remote, remote_ref = parts
    located = git.run(root, "rev-parse", "--absolute-git-dir").require().stdout
    git_dir = Path(os.fsdecode(located.rstrip(b"\r\n")))
    return UpdateState(
        root,
        "failed",
        branch,
        upstream,
        tracking,
        remote,
        git_dir=git_dir,
        mark=history_mark(git_dir, branch, ""),
        source=remote_ref,
    )


def _still(before: UpdateState | None, now: UpdateState) -> bool:
    """Whether the last answer is still right, because neither side moved."""
    if before is None or before.status not in ("current", "behind", "diverged"):
        return False

    def sides(state: UpdateState) -> tuple:
        return state.branch, state.tracking, state.remote, state.head, state.tip

    return sides(before) == sides(now)


def _check(
    engine: Engine, root: Path, prompts: bool, before: UpdateState | None, everything: bool
) -> UpdateState:
    git = engine.git
    quiet = {} if prompts else QUIET
    base = _from_files(root) or _from_git(engine, root)
    if base.status == "untracked":
        return base
    upstream, remote, remote_ref = base.upstream, base.remote, base.source
    tracking = base.tracking

    def network(*args, timeout):
        result = git.run(
            root,
            *NO_UPKEEP,
            *args,
            data=b"",
            timeout=timeout,
            prompts=prompts,
            extra_env={"GIT_NO_LAZY_FETCH": "0", **quiet},
        )
        return result.require()

    def counted(oid: str) -> tuple[int, int] | None:
        """Own commits and those of the server, or nothing while they are not here yet."""
        result = git.run(root, "rev-list", "--left-right", "--count", f"HEAD...{oid}", "--")
        numbers = result.stdout.split()
        return (int(numbers[0]), int(numbers[1])) if not result.code and len(numbers) == 2 else None

    def failed(detail: str, problem: str = "") -> UpdateState:
        return replace(base, problem=problem or reason(detail), detail=clean_detail(detail))

    def listed() -> dict[str, str]:
        wanted = EVERYTHING if everything else (remote_ref,)
        if base.address and engine.wire is not None:
            try:
                return engine.wire.refs(base.address, *wanted)
            except Unfit:
                pass
        # a name alone would also match the end of longer ones
        names = tuple(f"{name}*" if name.endswith("/") else name for name in wanted)
        answer = network("ls-remote", "--", remote, *names, timeout=CHECK_TIMEOUT)
        rows = (line.split(b"\t", 1) for line in answer.stdout.splitlines())
        return {
            os.fsdecode(row[1]): row[0].decode()
            for row in rows
            if len(row) == 2 and not row[1].endswith(b"^{}")
        }

    try:
        head = base.head
        if not head:
            head = git.run(root, "rev-parse", "--verify", "HEAD").require().stdout.decode().strip()
            base = replace(base, head=head)
        for attempt in range(2):
            if remote == ".":
                found = git.run(root, "rev-parse", "--verify", "--quiet", tracking)
                tip = found.stdout.decode().strip()
            else:
                refs = listed()
                tip = refs.get(remote_ref, "")
                if everything:
                    base = replace(base, refs=refs)
            if not tip:
                return failed("", f"{upstream} no longer exists on the server.")
            if tip == head:
                return replace(base, status="current", tip=tip)
            if _still(before, replace(base, tip=tip)):
                return replace(before, mark=base.mark, refs=base.refs)
            counts = counted(tip)
            if counts is not None:
                break
            if remote == "." or attempt:
                return failed("", f"The new commits of {upstream} could not be read.")
            network(
                "fetch",
                "--quiet",
                "--no-tags",
                "--no-prune",
                "--no-recurse-submodules",
                "--refmap=",
                "--",
                remote,
                remote_ref,
                timeout=FETCH_TIMEOUT,
            )
            counts = counted(tip)
            if counts is not None:
                break
        if counts is None:
            return failed("", f"The new commits of {upstream} could not be read.")
        ahead, behind = counts
        if not behind:
            return replace(base, status="current", tip=tip, ahead=ahead)
        entries = git.run(
            root,
            "log",
            f"--max-count={MAX_COMMITS}",
            "--format=%h%x00%aN%x00%H%x00%aE%x00%s",
            f"HEAD..{tip}",
            "--",
        ).require()
        rows = (
            line.split("\0", 4) for line in entries.stdout.decode("utf-8", "replace").split("\n")
        )
        commits = tuple(
            Incoming(short, author, subject, oid, email)
            for short, author, oid, email, subject in (row for row in rows if len(row) == 5)
        )
        span = f"HEAD...{tip}" if ahead else f"HEAD..{tip}"
        names = git.run(
            root,
            "diff",
            "--no-ext-diff",
            "--name-only",
            "-z",
            "--no-renames",
            span,
            "--",
            max_output=MAX_INDEX_OUTPUT,
        )
        paths = frozenset(
            name.decode("utf-8", "surrogateescape") for name in names.stdout.split(b"\0") if name
        )
        return replace(
            base,
            status="diverged" if ahead else "behind",
            tip=tip,
            ahead=ahead,
            behind=behind,
            commits=commits,
            paths=paths,
            own=engine.wire.own_email(root) if engine.wire is not None else "",
        )
    except (GitError, OSError, ValueError) as exc:
        return failed(str(exc))


def forecast(engine: Engine, state: UpdateState, patch: Patch) -> str:
    """How the patch relates to the server's version: ready, applied or conflict."""
    with tempfile.TemporaryDirectory(
        prefix="flowcodr-index-", ignore_cleanup_errors=True
    ) as directory:
        env = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
        engine.git.run(state.root, "read-tree", state.tip, extra_env=env).require()

        def fits(*options) -> bool:
            args = ("apply", "--cached", "--check", *options, "-p1", "-")
            return not engine.git.run(state.root, *args, data=patch.data, extra_env=env).code

        if fits():
            return "ready"
        return "applied" if fits("--reverse") else "conflict"


def _changes(engine: Engine, root: Path, old: str, new: str) -> list[_Change]:
    raw = engine.git.run(
        root,
        "diff-tree",
        "-r",
        "-z",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        old,
        new,
        max_output=MAX_INDEX_OUTPUT,
    ).require()
    fields = raw.stdout.split(b"\0")
    found = []
    for info, path in zip(fields[::2], fields[1::2], strict=False):
        old_mode, new_mode, old_oid, new_oid, _ = info.decode().lstrip(":").split()
        name = path.decode("utf-8", "surrogateescape")
        found.append(_Change(name, old_mode, new_mode, old_oid, new_oid))
    return found


def _changed_here(engine: Engine, root: Path, paths) -> dict[str, str]:
    """Uncommitted, staged and untracked files among the paths, with Git's two status letters."""
    found = {}
    for chunk in _chunks(paths):
        listing = engine.git.run(
            root,
            "--literal-pathspecs",
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--untracked-files=all",
            "--ignore-submodules=all",
            "--",
            *chunk,
            max_output=MAX_INDEX_OUTPUT,
        ).require()
        for entry in listing.stdout.split(b"\0"):
            if len(entry) > 3:
                found[entry[3:].decode("utf-8", "surrogateescape")] = entry[:2].decode()
    return found


def _content_id(engine: Engine, root: Path, path: str) -> str:
    """The blob a working file would become, or nothing when it is not a readable file."""
    target = root / path
    if target.is_symlink() or not target.is_file():
        return ""
    result = engine.git.run(root, "-c", "core.safecrlf=false", "hash-object", "--", path)
    return result.stdout.decode().strip() if result.code == 0 else ""


def _in_the_way(engine: Engine, root: Path, changes: list[_Change]) -> list[str]:
    """Local work the update would have to replace. Git misses ignored and hidden files."""
    files = [change for change in changes if not change.link]
    blocked = set(_changed_here(engine, root, [change.path for change in files]))
    removed = {change.path.casefold() for change in files if change.deleted}
    for change in files:
        if not change.added or change.path.casefold() in removed:
            continue
        if os.path.lexists(root / change.path):
            blocked.add(change.path)
        for parent in PurePosixPath(change.path).parents:
            place = root / parent
            if str(parent) == "." or place.is_dir() and not place.is_symlink():
                break
            if os.path.lexists(place) and str(parent).casefold() not in removed:
                blocked.add(str(parent))
    tracked = {change.path: change for change in files if not change.added}
    for chunk in _chunks(tracked):
        listing = engine.git.run(root, "--literal-pathspecs", "ls-files", "-v", "-z", "--", *chunk)
        for entry in listing.require().stdout.split(b"\0"):
            if len(entry) < 3:
                continue
            tag, path = entry[:1].decode(), entry[2:].decode("utf-8", "surrogateescape")
            hidden = tag in "Ss"
            if tag.islower() and path in tracked:
                hidden = hidden or _content_id(engine, root, path) != tracked[path].old
            if hidden:
                blocked.add(path)
    return sorted(blocked)


def _names(paths) -> str:
    shown = ", ".join(paths[:3])
    return shown + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")


def _undo(engine: Engine, root: Path, changes: list[_Change]) -> list[str]:
    """Take back files of an update that stopped halfway, and name those that need a look.

    Every one of these files was clean before. Only files that hold exactly the server's
    version, or that are gone, are put back, so an edit made meanwhile stays."""
    by_path = {change.path: change for change in changes if not change.link}
    restore = []
    for path, letters in _changed_here(engine, root, by_path).items():
        change = by_path.get(path)
        if change is None:
            continue
        ours = _content_id(engine, root, path) == change.new
        if letters == "??" and change.added and ours:
            (root / path).unlink()
            for parent in PurePosixPath(path).parents:
                if str(parent) == ".":
                    break
                try:
                    (root / parent).rmdir()
                except OSError:
                    break
        elif not change.added and (ours or not os.path.lexists(root / path)):
            restore.append(path)
    if restore:
        engine._run_unlocked(
            root,
            "checkout-index",
            "--force",
            "-z",
            "--stdin",
            data=b"".join(path.encode("utf-8", "surrogateescape") + b"\0" for path in restore),
        )
    return sorted(_changed_here(engine, root, by_path))


def _move_tracking_ref(engine: Engine, state: UpdateState):
    """Record what the server has, as a fetch would, unless another program already did."""
    git, root = engine.git, state.root
    known = git.run(root, "rev-parse", "--verify", "--quiet", state.tracking).stdout
    old = known.decode().strip()
    if old and not git.run(root, "merge-base", "--is-ancestor", state.tip, old).code:
        return
    moved = git.run(
        root,
        "update-ref",
        "-m",
        "flowcodr: update",
        state.tracking,
        state.tip,
        old or "0" * len(state.tip),
    )
    if moved.code:
        logging.getLogger("flowcodr").info("Tracking ref: %s", moved.detail)


def update(engine: Engine, state: UpdateState) -> Updated:
    """Move the branch forward to exactly the commit that was checked, or change nothing."""
    if state.status != "behind":
        raise UpdateError("Only a branch without own new commits can be updated here.")
    root, git = state.root, engine.git
    with repository_lock(engine.data_dir, root):
        repo = engine.repo_state(root)
        root = repo.root
        branch = repo.branch.decode("utf-8", "replace").strip()
        if branch != state.branch or repo.head.decode().strip() != state.head:
            raise UpdateError(
                f"{state.name} changed since the check, so it was not updated. Check again."
            )
        if git.run(root, "merge-base", "--is-ancestor", state.head, state.tip).code:
            raise UpdateError(f"{branch} cannot be moved forward to {state.upstream}.")
        changes = _changes(engine, root, state.head, state.tip)
        blocked = _in_the_way(engine, root, changes)
        if blocked:
            raise UpdateError(
                f"Update blocked by local changes: {_names(blocked)}. "
                "Commit or move them first. Nothing was changed."
            )
        try:
            result = engine._run_unlocked(
                root,
                *NO_UPKEEP,
                "-c",
                "merge.autoStash=false",
                "-c",
                "submodule.recurse=false",
                "merge",
                "--ff-only",
                "--no-overwrite-ignore",
                "--no-stat",
                state.tip,
                data=b"",
                timeout=UPDATE_TIMEOUT,
                prompts=True,
                extra_env={"GIT_NO_LAZY_FETCH": "0"},
            )
            detail = clean_detail(result.detail)
        except GitError as exc:
            detail = clean_detail(str(exc))
        now = git.run(root, "rev-parse", "--verify", "HEAD").require().stdout.decode().strip()
        if now != state.tip:
            left = _undo(engine, root, changes)
            first = reason(detail)
            if left:
                raise UpdateError(
                    f"Update stopped halfway: {first} These files need a look: {_names(left)}. "
                    f"Your branch still is at its old commit.\n{detail}"
                )
            raise UpdateError(
                f"Not updated: {first.rstrip('.')}. Your files are as before.\n{detail}"
            )
        if state.remote != ".":
            _move_tracking_ref(engine, state)
    submodules = tuple(change.path for change in changes if change.link)
    return Updated(root, branch, state.upstream, state.behind, len(changes), submodules)
