"""Builds older commits in a copy until it is clear which one broke something."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import QObject, Signal

from .bisection import BROKEN, SKIPPED, WORKS, Search
from .buildmodel import TRY, Report
from .jobs import Job
from .pastcopy import past_folder

# the name for a check by the user
BY_HAND = "hand"
READING, BUILDING, ASKING, OVER, FAILED = "reading", "building", "asking", "over", "failed"
MOST = 3000
_FIELDS = "%x1e%H%x1f%an%x1f%ae%x1f%ct%x1f%s%x1f"


@dataclass(frozen=True)
class PastCommit:
    oid: str
    author: str
    email: str
    when: float
    subject: str
    files: tuple[str, ...] = ()
    # one of its files can change what the compiler sees
    matters: bool = True


def read_past(git, root: Path, matters: Callable, most: int = MOST) -> tuple[PastCommit, ...]:
    """The commits of the branch, the newest first. What a merge brought counts as one."""
    answer = git.run(
        root,
        "log",
        "--first-parent",
        "-m",
        f"-n{most}",
        "--name-only",
        "--no-renames",
        f"--format={_FIELDS}",
        timeout=120,
        max_output=256 * 1024 * 1024,
    ).require()
    found = []
    for row in answer.stdout.decode("utf-8", "replace").split("\x1e")[1:]:
        oid, author, email, when, subject, names = (row.split("\x1f") + [""] * 6)[:6]
        files = tuple(name for name in names.split("\n") if name.strip())
        found.append(
            PastCommit(
                oid, author, email, float(when or 0), subject, files, bool(files) and matters(files)
            )
        )
    # nobody can look before the first commit
    return tuple(found)


def failure_of(report: Report) -> frozenset[tuple[str, str]]:
    """What went wrong, without lines and folders, so two builds can be compared."""
    if report.stopped == "memory":
        return frozenset({("memory", "")})
    found = set()
    for problem in report.problems:
        if problem.kind == "error":
            name = PureWindowsPath(problem.path).name or problem.source
            found.add((problem.code or problem.source, name.casefold()))
    return frozenset(found)


class Investigation(QObject):
    """One search in one repository. The builds wait in the same line as all others."""

    changed = Signal()

    def __init__(self, host, root: str):
        super().__init__(host)
        self.host = host
        self.root = str(root)
        self.state = ""
        self.commits: tuple[PastCommit, ...] = ()
        self.search: Search | None = None
        self.check = ""
        self.good = ""
        # the commit that is looked at now
        self.current = ""
        self.note = ""
        self.reports: dict[str, Report] = {}
        self._failure: frozenset | None = None
        self._ticket = None
        self._job: Job | None = None
        self._stopped = False

    @property
    def running(self) -> bool:
        return self.state in (BUILDING, ASKING)

    @property
    def by_hand(self) -> bool:
        return self.check == BY_HAND

    def commit(self, oid: str) -> PastCommit | None:
        return next((commit for commit in self.commits if commit.oid == oid), None)

    def verdict(self, oid: str) -> str:
        return self.search.verdicts.get(oid, "") if self.search else ""

    @property
    def culprits(self) -> tuple[PastCommit, ...]:
        """The commits that can be the reason, once the search is over."""
        if self.state != OVER or self.search is None:
            return ()
        return tuple(c for oid in self.search.suspects if (c := self.commit(oid)) is not None)

    def is_suspect(self, oid: str) -> bool:
        """Still in the part of the past where it happened."""
        search = self.search
        if search is None or oid not in search._at:
            return False
        return search.broken <= search._at[oid] < search.works

    # reading

    def read(self):
        """Get the commits. Not while a search goes on, which has its own list."""
        engine = self.host.engine
        if engine is None or self._job is not None or self.running:
            return
        root, matters = Path(self.root), self.host.builds.matters
        job = self._job = Job(lambda: read_past(engine.git, root, matters), self)
        if not self.commits:
            self.state = READING
            self.changed.emit()

        def finished():
            job.deleteLater()
            if self._job is not job:
                return
            self._job = None
            if self.state == READING:
                self.state = ""
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Commits: %s", job.error)
                self.note = str(job.error)
            elif job.value and job.value != self.commits:
                newest = self.commits[0].oid if self.commits else ""
                self.commits = job.value
                if newest and newest != self.commits[0].oid:
                    # the result was about another state
                    self._forget()
            self.changed.emit()

        job.finished.connect(finished)
        job.start()

    def _forget(self):
        self.search, self.state, self.current, self.note = None, "", "", ""
        self.reports.clear()
        self._failure = None

    # searching

    def start(self, check: str, good: str = ""):
        """`check` is a configuration, a command or BY_HAND."""
        if self.running or not self.commits:
            return
        self._forget()
        self.check, self.good, self._stopped = check, good, False
        mattering = [commit.oid for commit in self.commits if commit.matters or commit.oid == good]
        self.search = Search(mattering, good)
        self._go_on()

    def stop(self):
        if not self.running:
            return
        self._stopped = True
        if self._ticket is not None:
            self.host.builds.cancel(self._ticket)
        self._end("Stopped")

    def answer(self, verdict: str):
        """What the user saw in the program."""
        if self.state != ASKING:
            return
        self.host.programs.stop(self.root, True)
        self._judge(verdict)

    def _judge(self, verdict: str):
        self.search.answer(self.current, verdict)
        self._go_on()

    def _go_on(self):
        oid = self.search.next()
        if oid is None:
            self._conclude()
            return
        self.current, self.state = oid, BUILDING
        plan = self.host.builds.plan(self.root)
        modes = plan.wanted("test") if self.by_hand else (self.check,)
        ticket = self.host.builds.start(
            self.root,
            action=TRY if self.by_hand else "Build",
            test=True,
            modes=modes,
            commit=oid,
            title=f"Investigator {oid[:8]}",
            done=self._built,
            owner=self,
        )
        if ticket is None:
            self._end("Nothing to build")
            return
        if not ticket.over:
            self._ticket = ticket
        self.changed.emit()

    def _built(self, report: Report):
        self._ticket = None
        if self._stopped:
            return
        if report.stopped == "cancelled":
            self._end("Stopped")
            return
        self.reports[self.current] = report
        if report.ok and self.by_hand:
            self._show_program(report)
            return
        if report.ok:
            self._judge(WORKS)
            return
        failure = failure_of(report)
        if self._failure is None:
            own = all(problem.source == "FlowCodr" for problem in report.problems)
            if (report.problems and own) or self.by_hand:
                # the newest commit cannot even be looked at
                self._end(report.problems[0].text if report.problems else report.summary)
                return
            self._failure = failure
            self._judge(BROKEN)
            return
        # another problem says nothing about the one that is looked for
        same = bool(failure & self._failure) or failure == self._failure
        self._judge(BROKEN if same else SKIPPED)

    def _show_program(self, report: Report):
        def failed(problem: str):
            self._end(problem)

        self.state = ASKING
        folder = past_folder(self.host.builds.copies, Path(self.root))
        self.host.programs.start(
            self.root, report.outputs, tried=True, copy=folder, owner=self, failed=failed
        )
        self.changed.emit()

    def _conclude(self):
        self.current, self.state = "", OVER
        if self.search.newest_works:
            self.note = "The newest commit works"
        elif self.search.never_worked:
            self.note = "No commit works"
        elif len(self.search.suspects) > 1:
            self.note = f"One of {len(self.search.suspects)} commits"
        self.changed.emit()
        self.host.notifier.investigated(self)

    def _end(self, note: str):
        self.current, self.state, self.note = "", FAILED, note
        self.changed.emit()

    # of a program that is looked at

    def program_changed(self, _running):
        self.changed.emit()

    def program_crashed(self, _report):
        """The user still decides, because the crash may be what is looked for."""
        self.changed.emit()

    def close(self) -> list[Job]:
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            return [job]
        return []
