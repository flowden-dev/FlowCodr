"""What the window knows about the repositories, and the work that keeps it up to date.

Local facts come first, because they need no network. The server is asked behind them, a few
repositories at a time. Everything here stands still while no one looks at the repositories,
so it never slows down a patch. Only a pull runs to its end."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .commits import (
    COMMITS,
    MAX_COMMITS,
    Look,
    Seen,
    look,
    mark_of,
    pull,
    repositories_in,
    seen_now,
)
from .jobs import Job
from .looks import Looks
from .storage import path_key
from .updates import UpdateState
from .watcher import Watcher

# starting programs costs the window its turn, so a small computer gets fewer at once
LOOK_LANES = max(2, min(4, (os.cpu_count() or 2) // 2))
CHECK_LANES = LOOK_LANES + 2
PULL_LANES = 4
# so many repositories are read as fast as possible, the rest quietly behind them
FIRST = 40
QUIET_LANES = max(1, LOOK_LANES // 2)
# milliseconds between two looks for commits of other programs
WATCH = 5_000
# seconds until the server is asked again: when somebody comes back, and without a reason
RETURN = 120.0
RECHECK = 600.0
# somebody who comes back sooner only gets what changed, because fifty repositories take a moment
FRESH = 30.0
# a pull trusts a check for so long
YOUNG = 60.0
# a folder that is written all the time, such as by a compiler, is read at most so often
CALM = 12.0
# after so long a repository is read again even if nobody told about a change
TRUST = 1800.0
log = logging.getLogger("flowcodr")


@dataclass(frozen=True)
class Pulled:
    """How a pull ended."""

    root: str
    commits: int = 0
    files: int = 0
    submodules: tuple[str, ...] = ()
    problem: str = ""


class Pull:
    """A running pull. It answers the questions of schedule.py like a patch does, so nothing
    else writes to the repository meanwhile."""

    _doing = "pull"
    # patches have their turn by number, and a pull waits for whatever runs
    _ticket = 0

    def __init__(self, root: str):
        self.root = root
        self.job: Job | None = None

    def job_scope(self) -> tuple[str, str]:
        return "write", self.root

    def target(self) -> str:
        return self.root

    def looks_at(self, root: str) -> bool:
        return False

    def waits_before(self, other) -> bool:
        return False


@dataclass(frozen=True)
class Pushed:
    """How a push ended."""

    root: str
    commits: int = 0
    problem: str = ""
    # nobody answered the question about a possible secret with yes
    cancelled: bool = False


class Push(Pull):
    """First the secret check, which only reads, and then the push of the commit it looked at."""

    _doing = "push"

    def __init__(self, root: str, branch: str, commits: int):
        super().__init__(root)
        self.branch, self.commits = branch, commits
        self.checked: str | None = None

    def job_scope(self) -> tuple[str, str] | None:
        return ("write" if self.checked is not None else "read", self.root) if self.job else None


class Repos(QObject):
    # the facts of one repository are new
    changed = Signal(str)
    # how much of a round is done
    progressed = Signal()
    # a round is through, so the repositories can be put in order
    settled = Signal()
    # every pull is through, with a list of Pulled
    pulled = Signal(list)
    # pulls that never began, with their repositories
    dropped = Signal(list)
    # a push is over, with its Pushed
    pushed = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.active = False
        self._looks: dict[str, Look] = {}
        self._looking: dict[str, Job] = {}
        self._to_look: dict[str, str] = {}
        # changed while another view was in front
        self._missed: dict[str, str] = {}
        self._read_all: float | None = None
        self._round_open = False
        self._to_check: dict[str, str] = {}
        self._checking: set[str] = set()
        self._asked: set[str] = set()
        self._prompts: set[str] = set()
        self._round = 0
        self._waiting: dict[str, str] = {}
        self._pulls: dict[str, Pull] = {}
        self._results: list[Pulled] = []
        self._pushes: dict[str, Push] = {}
        # shown until the repository is checked again
        self.outcomes: dict[str, Pulled] = {}
        self._seen = self._read_seen()
        self._shown: set[str] = set()
        # how many commits are wanted of a repository, when it is more than usual
        self._counts: dict[str, int] = {}
        self._watching: Job | None = None
        self.watcher = Watcher()
        # how many of the waiting repositories are urgent
        self._hurry = 0
        # what was known at the last start
        self.kept = Looks(window.store.folder / "looks")
        # when a repository was read the last time
        self._read_at: dict[str, float] = {}
        self._finding: Job | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(WATCH)
        self._timer.timeout.connect(self.watch)

    # facts

    def look_of(self, root) -> Look | None:
        return self._looks.get(path_key(root))

    def state_of(self, root) -> UpdateState | None:
        """The last answer of the server, unless the branch moved since."""
        state, found = self.host.update_state(root), self.look_of(root)
        if state is None or found is None or found.problem:
            return state
        if state.status in ("failed", "untracked"):
            return state if state.branch in ("", found.branch) else None
        return state if (state.branch, state.head) == (found.branch, found.head) else None

    def behind(self, root) -> int:
        state, found = self.state_of(root), self.look_of(root)
        if state is not None and state.status != "failed":
            return state.behind
        return found.behind if found is not None else 0

    def ahead(self, root) -> int:
        found = self.look_of(root)
        return found.ahead if found is not None else 0

    def can_pull(self, root) -> bool:
        """Whether a pull would bring something and nothing speaks against it yet."""
        state = self.state_of(root)
        if self.pulling(root):
            return False
        if state is not None and state.status in ("diverged", "untracked"):
            return False
        found = self.look_of(root)
        if found is not None and (found.unfinished or found.conflicts):
            return False
        return bool(self.behind(root)) and not self.ahead(root)

    def can_push(self, root) -> bool:
        """Whether there are commits the server gets without a merge."""
        found = self.look_of(root)
        if found is None or found.problem or found.unfinished or self.pulling(root):
            return False
        return bool(found.upstream and self.ahead(root)) and not self.behind(root)

    def checking(self, root) -> bool:
        key = path_key(root)
        return key in self._to_check or key in self._checking

    def pulling(self, root) -> str:
        """`running`, `waiting`, `pushing` or nothing."""
        key = path_key(root)
        if key in self._pushes:
            return "pushing"
        return "running" if key in self._pulls else "waiting" if key in self._waiting else ""

    def doing(self, *what: str) -> int:
        """How many repositories are pulled, wait for that or are pushed."""
        known = {"running": self._pulls, "waiting": self._waiting, "pushing": self._pushes}
        return sum(len(known[name]) for name in what)

    def progress(self) -> tuple[int, int]:
        """Checked repositories of this round, and all of them."""
        left = len(self._to_check) + len(self._checking)
        return self._round - left, self._round if left else 0

    def busy(self) -> bool:
        return bool(self._looking or self._to_look or self._to_check or self._checking) or (
            self.pulls_running()
        )

    def reading(self) -> bool:
        return bool(self._to_look)

    def pulls_running(self) -> bool:
        """Pulls and pushes. Until they are through the window stays open."""
        return bool(self._pulls or self._waiting or self._pushes)

    def writers(self) -> list[Pull]:
        return [*self._pulls.values(), *self._pushes.values()]

    # rounds

    def start(self):
        """The repositories came on screen."""
        self.active = True
        self._timer.start()
        self.came_back()

    def rest(self):
        """Another view is in front. Reads that did not begin yet are dropped."""
        self.active = False
        self._timer.stop()
        self._missed |= self._to_look
        self._to_look.clear()
        self._to_check.clear()
        self._end_round()

    def refresh(self, asked: bool = False, roots=None):
        """Read the repositories again, and ask the server where the last answer is old. Those
        without a change since the last time are only read when somebody asked for it."""
        if roots is None:
            self._read_all = time.monotonic()
            roots = self.host.saved_repos()
            self.watcher.watch(roots)
        roots = list(roots)
        self._round_open = True
        if asked:
            self._hurry = max(self._hurry, len(roots))
        self.look(roots if asked else [root for root in roots if not self._as_before(root)])
        self.check(roots, asked)

    def _as_before(self, root) -> bool:
        """Nothing was written in the repository since it was read. Asks nobody and is certain."""
        found = self.look_of(root)
        if found is None or found.problem or found.number is None:
            return False
        age = time.monotonic() - self._read_at.get(path_key(root), 0.0)
        return found.number == self.watcher.number(root) and age < TRUST

    def look(self, roots):
        if self.host.engine is None:
            return
        roots = {path_key(root): str(root) for root in self._in_turn(roots)}
        if len(roots) <= LOOK_LANES:
            # somebody waits for these, so they go before a long round
            self._to_look = {**roots, **self._to_look}
        else:
            self._to_look.update(roots)
        self._hurry = max(self._hurry, min(FIRST, len(roots)))
        self._look_on()

    def _in_turn(self, roots) -> list:
        """What is on screen first, then the favorites, and the rest behind them."""
        projects = self.host.projects
        return sorted(roots, key=lambda r: (not projects.shows(r), not projects.is_favorite(r)))

    def _paced(self, seconds: float, each: float) -> float:
        """Hundreds of repositories take a while, so they are asked less often."""
        return max(seconds, each * len(self.host.saved_repos()))

    def look_back(self, root):
        """Read older commits of one repository too."""
        key = path_key(root)
        self._counts[key] = min(MAX_COMMITS, self._counts.get(key, COMMITS) * 5)
        self.look([root])

    def _lanes(self) -> int:
        return LOOK_LANES if self._hurry > 0 else QUIET_LANES

    def _look_on(self):
        while self._to_look and len(self._looking) < self._lanes():
            key = next((k for k in self._to_look if k not in self._looking), None)
            if key is None:
                return
            self._hurry -= 1
            self._look_at(key, self._to_look.pop(key))

    def _look_at(self, key: str, root: str):
        engine, before = self.host.engine, self._looks.get(key)
        state = self.host.update_state(root)
        seen, count = self._seen.get(key, Seen()), self._counts.get(key, COMMITS)

        news = state is not None and state.status in ("behind", "diverged")
        tip, asked_at = (state.tip, state.head) if news else ("", "")

        # first, so that what changes meanwhile counts as new
        number = self.watcher.number(root)

        def work():
            known = before or self.kept.read(root)
            found = look(engine, root, tip, seen, known, count, asked_at)
            if known is None or found.commits is not known.commits:
                self.kept.write(found)
            return replace(found, number=number)

        job = Job(work, self)
        self._looking[key] = job
        self._read_at[key] = time.monotonic()

        def finished():
            self._looking.pop(key, None)
            job.deleteLater()
            if job.error is not None:
                log.warning("Repository %s: %s\n%s", root, job.error, job.trace)
            elif not job.abandoned:
                self._take(key, root, job.value)
            self._look_on()
            self._settle()

        job.finished.connect(finished)
        job.start()

    def _take(self, key: str, root: str, found: Look):
        before = self._looks.get(key)
        if not self.host.is_saved(root):
            return
        self._looks[key] = found
        if key not in self._seen and found.tips:
            # from now on it is known what is new
            self._seen[key] = seen_now(found)
            found = self._looks[key] = replace(found, seen=self._seen[key])
        if self.active:
            self._shown.add(key)
        if before != found:
            self.changed.emit(root)

    def _differs(self, found: Look) -> bool:
        """Whether a repository has to be read again. Looks at the disk, so for a job."""
        root = Path(found.root)
        if found.missing:
            return root.is_dir()
        number = self.watcher.number(root)
        known = None not in (number, found.number)
        if known and number == found.number:
            return False
        if mark_of(root, found.branch, found.upstream) != found.mark:
            return True
        # files without a commit
        age = time.monotonic() - self._read_at.get(path_key(root), 0.0)
        return known and age > CALM

    def check(self, roots, asked: bool = False):
        """Ask the server. Without `asked` only where the user wants checks and none is young.
        For a single one Git may open its window to sign in."""
        if self.host.engine is None:
            return
        roots = list(roots)
        self._prompts = {path_key(root) for root in roots} if asked and len(roots) == 1 else set()
        for root in self._in_turn(roots):
            key = path_key(root)
            if self.checking(root) or (not asked and not self._due(root)):
                continue
            self._to_check[key] = str(root)
            self._round += 1
            self.outcomes.pop(key, None)
            if asked:
                self._asked.add(key)
        self._check_on()
        self._end_round()

    def _due(self, root, age: float = 0.0) -> bool:
        if not self.host.checks_updates(root):
            return False
        when, key = self.host.update_age(root), path_key(root)
        if when is None or when > (age or self._paced(RETURN, 0.5)):
            return True
        # the branch moved, unless that is just being read
        return self.state_of(root) is None and not (key in self._looking or key in self._to_look)

    def _check_on(self):
        while self._to_check and len(self._checking) < CHECK_LANES:
            key = next(iter(self._to_check))
            root = self._to_check.pop(key)
            self._checking.add(key)
            asked = key in self._asked
            self._asked.discard(key)
            prompts = key in self._prompts
            if not self.host.look_for_updates(root, force=True, asked=asked, prompts=prompts):
                self._checking.discard(key)
            self.changed.emit(root)

    def check_ended(self, root):
        """The window has an answer of the server, or gave up."""
        key = path_key(root)
        self._checking.discard(key)
        found, state = self._looks.get(key), self.host.update_state(root)
        tip = state.tip if state is not None and state.status in ("behind", "diverged") else ""
        if found is None or tip != found.tip or not self.state_of(root):
            self.written(root)
        self.changed.emit(str(root))
        self._check_on()
        self._end_round()

    def _end_round(self):
        if not self._to_check and not self._checking:
            self._round = 0
        self.progressed.emit()
        self._settle()

    def _settle(self):
        reads = self._to_look or self._looking or self._to_check or self._checking
        if self._round_open and self.active and not reads:
            self._round_open = False
            self.settled.emit()

    def watch(self):
        """Commits, pulls and pushes of other programs show up by themselves."""
        if self._watching is not None or self.host.engine is None or self.host.isMinimized():
            return
        known = [
            found
            for key, found in self._looks.items()
            if (found.missing or not found.problem) and key not in self._looking
        ]

        def work():
            return [found.root for found in known if self._differs(found)]

        job = self._watching = Job(work, self)

        def finished():
            self._watching = None
            job.deleteLater()
            if job.abandoned or job.error is not None or not self.active:
                return
            if job.value:
                self.look(job.value)
            roots = self.host.saved_repos()
            age = self._paced(RECHECK, 4.0)
            self.check([root for root in roots if self._due(root, age)])

        job.finished.connect(finished)
        job.start()

    def came_back(self):
        """Another program was in front, so files and commits may be others."""
        if not self.active:
            return
        missed, self._missed = list(self._missed.values()), {}
        fresh = self._paced(FRESH, 0.4)
        if self._read_all is None or time.monotonic() - self._read_all > fresh:
            self.refresh()
            return
        self._round_open = True
        self.look(missed)
        self.watch()
        self.check(self.host.saved_repos())

    def written(self, root):
        """There is something to read, because this window changed the repository or asked its
        server. It is read as soon as somebody looks."""
        if self.active:
            self.look([root])
        else:
            self._missed[path_key(root)] = str(root)

    def forget(self, paths):
        kept = self.kept
        self.host.save_later(lambda: kept.forget(paths))
        for path in paths:
            key = path_key(path)
            for known in (
                self._looks,
                self._read_at,
                self._missed,
                self._to_look,
                self._to_check,
                self.outcomes,
                self._waiting,
            ):
                known.pop(key, None)

    # what the user has seen

    def _read_seen(self) -> dict[str, Seen]:
        saved = self.host.store.get("seen_commits", {})
        found = {}
        for key, value in saved.items() if isinstance(saved, dict) else ():
            if isinstance(value, list) and value and isinstance(value[0], int | float):
                tips = tuple(oid for oid in value[1:] if isinstance(oid, str) and oid.isalnum())
                found[key] = Seen(tips, float(value[0]))
        return found

    def mark_seen(self, roots=None, now: bool = True):
        """Nothing is new any more. `now` updates what is on screen too."""
        keys = self._shown if roots is None else {path_key(root) for root in roots}
        for key in keys:
            found = self._looks.get(key)
            if found is not None and found.tips:
                self._seen[key] = seen_now(found)
                if now:
                    kept = tuple(replace(c, new=c.incoming) if c.new else c for c in found.commits)
                    self._looks[key] = replace(found, commits=kept, seen=self._seen[key])
        self._save_seen()

    def _save_seen(self):
        listed = {path_key(root) for root in self.host.saved_repos()}
        rows = {key: [seen.when, *seen.tips] for key, seen in self._seen.items() if key in listed}
        self.host.save_later(lambda: self.host.store.set("seen_commits", rows))

    # pulls

    def pull(self, roots):
        """Bring branches forward, a few at a time. What does not work is reported at the end."""
        for root in roots:
            key = path_key(root)
            if not self.pulling(root):
                self._waiting[key] = str(root)
                self.outcomes.pop(key, None)
                self.changed.emit(str(root))
        self.pull_on()

    def cancel_waiting(self):
        """Pulls that did not start yet. A running one cannot be stopped safely."""
        gone = list(self._waiting.values())
        self._waiting.clear()
        for root in gone:
            self.changed.emit(root)
        if gone:
            self.dropped.emit(gone)
        self._pulls_through()

    def _may_pull(self, pull: Pull) -> bool:
        host = self.host
        if host.window_busy() or host.builds.holds(pull.root) or host.patches_running(pull.root):
            return False
        return host.may_write(pull)

    def pull_on(self):
        for push in list(self._pushes.values()):
            if push.job is None and push.checked is not None and self._may_pull(push):
                self._send(push)
        for key, root in list(self._waiting.items()):
            if len(self._pulls) >= PULL_LANES:
                return
            running = Pull(root)
            if self._may_pull(running):
                del self._waiting[key]
                self._start_pull(key, running)

    def _start_pull(self, key: str, running: Pull):
        host, root, engine = self.host, running.root, self.host.engine
        state, age = self.state_of(root), host.update_age(root)
        young = age is not None and age < YOUNG
        host.stop_code_tools(root)
        job = running.job = Job(lambda: pull(engine, root, state, young), self)
        self._pulls[key] = running

        def finished():
            del self._pulls[key]
            job.deleteLater()
            self._pull_ended(root, job)
            self._pulls_through()
            host.job_finished()

        job.finished.connect(finished)
        self.changed.emit(root)
        job.start()

    def _pull_ended(self, root: str, job: Job):
        host = self.host
        if job.error is not None:
            log.warning("Pull of %s: %s", root, job.error)
            result = Pulled(root, problem=str(job.error).splitlines()[0])
            self.look([root])
        else:
            state, updated = job.value
            if updated is None:
                result = Pulled(root, problem=_why_not(state))
                host.store_update_state(state)
                self.look([root])
            else:
                result = Pulled(root, updated.commits, updated.files, updated.submodules)
                host.repository_updated(None, state)
        self._results.append(result)
        self.outcomes[path_key(root)] = result
        self.changed.emit(root)

    def _pulls_through(self):
        if not self._pulls and not self._waiting and self._results:
            results, self._results = self._results, []
            self.pulled.emit(results)

    # pushes

    def push(self, roots):
        """Send commits to the server. Each repository goes through the secret check first."""
        for root in roots:
            found = self.look_of(root)
            if self.can_push(root):
                running = Push(str(root), found.branch, found.ahead)
                self._pushes[path_key(root)] = running
                self.changed.emit(str(root))
                self._check_push(running)

    def _check_push(self, running: Push):
        engine, root = self.host.engine, Path(running.root)
        wanted = self.host.protection(root)
        if not wanted:
            self._push_checked(running, "")
            return
        job = running.job = Job(lambda: engine.leaks_in_push(root, running.branch, wanted), self)

        def finished():
            job.deleteLater()
            running.job = None
            if job.abandoned:
                return
            checked, leaks = job.value or ("", ())
            problem = ""
            if job.error is not None:
                log.warning("Secret check of %s: %s", root, job.error)
                problem = str(job.error).splitlines()[0]
            if leaks or problem:
                name = root.name
                if not self.host.ask_about_push(name, leaks, problem):
                    self._push_ended(running, Pushed(running.root, cancelled=True))
                    return
            self._push_checked(running, checked)

        job.finished.connect(finished)
        job.start()

    def _push_checked(self, running: Push, checked: str):
        running.checked = checked
        self.pull_on()

    def _send(self, running: Push):
        engine, root = self.host.engine, Path(running.root)
        job = running.job = Job(
            lambda: engine.push(root, running.branch, running.checked or ""), self
        )

        def finished():
            job.deleteLater()
            running.job = None
            problem = ""
            if job.error is not None:
                log.warning("Push of %s: %s", root, job.error)
                problem = str(job.error).splitlines()[0]
            self._push_ended(running, Pushed(running.root, running.commits, problem))
            self.host.push_ended(running.root)

        job.finished.connect(finished)
        job.start()

    def _push_ended(self, running: Push, result: Pushed):
        del self._pushes[path_key(running.root)]
        self.look([running.root])
        self.changed.emit(running.root)
        self.pushed.emit(result)

    # adding

    def find(self, folders, done) -> Job:
        """The repositories in some folders. `done` gets them, or the problem."""
        engine = self.host.engine

        def work():
            found = [place for folder in folders for place in repositories_in(engine, folder)]
            return list({path_key(place): place for place in found}.values())

        job = self._finding = Job(work, self)

        def finished():
            self._finding = None
            job.deleteLater()
            if not job.abandoned:
                done(job.value or [], job.error)

        job.finished.connect(finished)
        job.start()
        return job

    # the end

    def close_jobs(self) -> list[Job]:
        """The window closes. Pulls are over by now, everything else only reads."""
        self.watcher.close()
        if self._shown:
            self.mark_seen(now=False)
        self.rest()
        others = [job for job in (self._watching, self._finding) if job is not None]
        jobs = [*self._looking.values(), *others]
        for job in jobs:
            job.token.cancel()
        return jobs


def _why_not(state: UpdateState) -> str:
    if state.status == "current":
        return ""
    if state.status == "failed":
        return state.problem
    if state.status == "diverged":
        return "Own commits and new ones on the server, so they have to be merged first."
    return "The branch has no server to pull from."
