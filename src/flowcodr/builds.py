"""Runs builds in the background, one after the other, and keeps the setup of each repository."""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QObject, QTimer, Signal

from . import guard, testcopy
from .builder import builder_for, can_build, last_report, open_solution, proposed
from .buildmodel import BUILD, LATER, TEST, Options, Order, Report, Setup, State
from .commits import written_since
from .jobs import Job
from .patch import Patch, PatchError
from .storage import path_key

# the output goes to the window in small portions
PACE = 60
# seconds for a program to end before its files are written
FREE_LIMIT = 5.0
# builds that are compared with their files at the same time
DATE_LANES = 4
# compilers at once, however large the computer is
MOST_JOBS = 512
# which repositories test and build their patches without a choice of their own
OFF, STUDIO, ALL = "off", "studio", "all"
SCOPES = (OFF, STUDIO, ALL)
# a patch with nothing else cannot break a build. Pictures and texts can be resources
_HARMLESS = (".md", ".rst", ".adoc", ".yml", ".yaml")
_HARMLESS += (".gitignore", ".gitattributes", ".editorconfig", "license")


@dataclass(eq=False)
class Ticket:
    """A build that waits, runs or is over."""

    root: str
    test: bool = False
    title: str = ""
    order: Order | None = None
    done: Callable[[Report], None] | None = None
    state: State = State(phase="Waiting")
    lines: list[str] = field(default_factory=list)
    started: float = 0.0
    job: Job | None = None
    cancelled: bool = False
    # the patch that waits for the result
    owner: object = None
    over: bool = False

    @property
    def running(self) -> bool:
        return self.job is not None

    @property
    def reads_files(self) -> bool:
        """The files of the repository must stay as they are for the moment."""
        return self.running and (not self.test or self.state.phase in ("Preparing", "Copying"))


@dataclass(frozen=True)
class Paths:
    """Where the projects of a solution lead."""

    solution: str
    # the files that were read, with their times
    files: tuple[tuple[Path, int], ...] = ()
    outside: str = ""

    def fits(self, setup: Setup) -> bool:
        return self.solution == setup.solution


def _paths_of(root: str, setup: Setup, before: Paths | None) -> Paths:
    """Reads the projects, but only when one of them changed since the last time."""
    try:
        if before is not None and before.files and before.fits(setup):
            if all(file.stat().st_mtime_ns == when for file, when in before.files):
                return before
        if not setup.solution:
            return Paths("")
        solution = open_solution(Path(root) / setup.solution)
        places = {solution.path, *(project.path for project in solution.projects)}
        files = tuple((file, file.stat().st_mtime_ns) for file in places if file.is_file())
        return Paths(setup.solution, files, testcopy.leads_outside(Path(root), solution))
    except (PatchError, OSError) as exc:
        logging.getLogger("flowcodr").info("Projects of %s: %s", root, exc)
        return Paths(setup.solution)


class Builds(QObject):
    # a repository, by its path
    changed = Signal(str)
    progressed = Signal(object)
    printed = Signal(object, list)
    finished = Signal(object, object)
    # builds were compared with their files
    dated = Signal()
    # solutions were looked for in more repositories
    looked = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.waiting: deque[Ticket] = deque()
        self.running: Ticket | None = None
        self._setups: dict[str, tuple[str, Setup]] = {}
        # what repositories without a setup would build. Empty without a solution
        self._proposals: dict[str, Setup] = {}
        # which of them this computer can build, with its Visual Studio or its .NET SDK
        self._able: dict[str, bool] = {}
        self._search: Job | None = None
        self._wanted: dict[str, str] = {}
        self._asked: list[tuple[str, Callable[[], None]]] = []
        self._reports: dict[str, Report | None] = {}
        # whether a copy can build them, for the repositories of the open patches
        self._paths: dict[str, Paths] = {}
        self._to_prepare: dict[str, str] = {}
        # how many files are newer than the last build of a repository
        self.newer: dict[str, int] = {}
        self._dating: Job | None = None
        self._to_date: dict[str, str] = {}
        # repositories to build once their patches are through
        self.due: dict[str, tuple[str, tuple[str, ...], Patch | None]] = {}
        self._heard: deque[str] = deque()
        self._state: State | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(PACE)
        self._timer.timeout.connect(self._flush)
        self._told = QTimer(self)
        self._told.setSingleShot(True)
        self._told.setInterval(120)
        self._told.timeout.connect(self.looked)
        self._load()

    @staticmethod
    def matters(paths) -> bool:
        """Whether one of the files can change what the compiler sees."""
        return not all(PurePosixPath(path).name.casefold().endswith(_HARMLESS) for path in paths)

    # setup

    @property
    def logs(self) -> Path:
        return self.host.store.folder / "build-logs"

    @property
    def copies(self) -> Path:
        chosen = self.host.store.get("test_copies", "")
        usual = self.host.store.folder / "test-copies"
        return Path(chosen) if chosen and Path(chosen).is_absolute() else usual

    def _load(self):
        saved = self.host.store.get("builds", [])
        for entry in saved if isinstance(saved, list) else ():
            if isinstance(entry, dict) and isinstance(entry.get("root"), str):
                self._setups[path_key(entry["root"])] = entry["root"], Setup.load(entry)

    def options(self) -> Options:
        get, (low, high) = self.host.store.get, guard.SHARES
        return Options(
            min(high, max(low, int(get("build_memory", Options.share)))),
            min(MOST_JOBS, max(0, int(get("build_jobs", 0)))),
            get("msbuild", ""),
            tuple(part.strip() for part in get("build_variables", "").split(";")),
        )

    def setup(self, root) -> Setup:
        """The saved setup, or an empty one for a repository that is not built here."""
        found = self._setups.get(path_key(root)) if root else None
        return found[1] if found else Setup()

    def scope(self, step: str) -> str:
        """The setting of the program for a step."""
        value = self.host.store.get(f"auto_{step}", STUDIO)
        return value if value in SCOPES else STUDIO

    def is_ready(self, root) -> bool:
        return self.setup(root).ready

    def known(self, root) -> bool:
        """Whether it is clear what this repository builds."""
        return bool(self.setup(root).solution) or path_key(root) in self._proposals

    def prepared(self, root) -> bool:
        """Whether everything is known that a patch for this repository needs."""
        return self.known(root) and (not self.plan(root).ready or path_key(root) in self._paths)

    def shown(self, root) -> bool:
        """Whether a repository is in the list of builds."""
        plan = self.plan(root)
        return bool(plan.solution) and not plan.hidden

    def plan(self, root) -> Setup:
        """The saved setup, or the proposal until something is changed or built."""
        saved = self.setup(root)
        if saved.solution or saved.hidden or not root:
            return saved
        return self._proposals.get(path_key(root), Setup())

    def keep_plan(self, root) -> bool:
        """The first build saves what was proposed."""
        plan = self.plan(root)
        return plan.ready and self.save_setup(root, plan)

    @property
    def looking(self) -> bool:
        return self._search is not None

    @property
    def settled(self) -> bool:
        """Everybody knows what the search found."""
        searching = self._search is not None or self._dating is not None
        return not searching and not self._told.isActive()

    def look(self, roots, again: bool = False):
        """Look for solutions in the background. `again` repeats it where none was found."""
        for root in roots:
            key = path_key(root)
            found = self._proposals.get(key)
            saved = self.setup(root)
            if not (saved.solution or saved.hidden) and (
                found is None or (again and not found.ready)
            ):
                self._wanted[key] = str(root)
        self._look_next()

    def prepare(self, root):
        """Read in the background what a patch for this repository needs."""
        self._to_prepare[path_key(root)] = str(root)
        self.look([root])

    def when_prepared(self, root, then: Callable[[], None]):
        self._asked.append((str(root), then))
        self.prepare(root)
        self._answer()

    def _answer(self):
        ready = [entry for entry in self._asked if self.prepared(entry[0]) or not self.looking]
        self._asked = [entry for entry in self._asked if entry not in ready]
        for _, then in ready:
            then()

    def _look_next(self):
        if self._search is not None or not (self._wanted or self._to_prepare):
            return
        roots, self._wanted = self._wanted, {}
        places, self._to_prepare = self._to_prepare, {}
        plans = {key: (self.plan(root), self._paths.get(key)) for key, root in places.items()}

        def work():
            found = {
                key: propose(Path(root)) if Path(root).is_dir() else Setup()
                for key, root in roots.items()
            }
            able = {key: can_build(Path(roots[key]), plan) for key, plan in found.items()}
            paths = {
                key: _paths_of(places[key], found.get(key, plan), before)
                for key, (plan, before) in plans.items()
            }
            return found, able, paths

        job = Job(work, self.host)
        self._search = job

        def finished():
            if job.abandoned or self._search is not job:
                return
            self._search = None
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("flowcodr").error("Solutions: %s\n%s", job.error, job.trace)
            nothing = {key: Paths(plan.solution) for key, (plan, _) in plans.items()}
            found, able, paths = job.value or (dict.fromkeys(roots, Setup()), {}, nothing)
            self._proposals.update(found)
            self._able.update(able)
            # a setup that changed meanwhile asks again
            self._paths.update(
                (key, now) for key, now in paths.items() if now.fits(self.plan(places[key]))
            )
            self._look_next()
            if not self._told.isActive():
                # every open patch looks at its buttons then, so not after each repository
                self._told.start()
            self._answer()

        job.finished.connect(finished)
        job.start()

    def save_setup(self, root, setup: Setup) -> bool:
        key = path_key(root)
        if self.setup(root) == setup:
            return True
        setups = {**self._setups, key: (str(root), setup)}
        rows = [{"root": place, **chosen.dump()} for place, chosen in setups.values()]
        if not self.host.save(lambda: self.host.store.set("builds", rows)):
            return False
        self._setups = setups
        if key in self._paths and not self._paths[key].fits(setup):
            del self._paths[key]
            self.prepare(root)
        self.changed.emit(str(root))
        return True

    def forget(self, paths) -> dict:
        """Drop the setups. `restore` puts back what this returns."""
        keys = {path_key(path) for path in paths}
        gone = {key: self._setups.pop(key) for key in keys & self._setups.keys()}
        for key in keys:
            self._proposals.pop(key, None)
            self._able.pop(key, None)
            self._paths.pop(key, None)
            self.newer.pop(key, None)
        if gone:
            self._save_setups()
        return gone

    def restore(self, setups: dict):
        if setups:
            self._setups = {**self._setups, **setups}
            self._save_setups()

    def _save_setups(self):
        rows = [{"root": place, **chosen.dump()} for place, chosen in self._setups.values()]
        self.host.save(lambda: self.host.store.set("builds", rows))

    def leads_outside(self, root) -> str:
        """Why a test in a copy would not work here."""
        key, setup = path_key(root), self.plan(root)
        known = self._paths.get(key)
        if known is None or not known.fits(setup):
            known = self._paths[key] = _paths_of(str(root), setup, None)
        return known.outside

    def wants(self, root, step: str, quick: bool = False, setup: Setup | None = None) -> bool:
        """Whether a step runs around the patches of a repository. `quick` is for Apply, commit,
        push in one click and for Patch all."""
        plan = setup or self.plan(root)
        if not plan.ready:
            return False
        choice = plan.choice(step, quick)
        if choice:
            return choice == "on"
        scope = self.scope(step)
        if plan.kind in ("python", "own"):
            return scope == ALL
        # without a compiler only a repository that was set up says that it is missing
        return scope != OFF and (self.is_ready(root) or self._able.get(path_key(root), False))

    def tests(self, root, quick: bool = False) -> bool:
        """A patch is compiled in a copy before it is applied."""
        return self.wants(root, TEST, quick) and not self.leads_outside(root)

    def modes_after(self, root, quick: bool = False) -> tuple[str, ...]:
        """What is built in the real folder after a patch. Also what a copy could not test."""
        plan, modes = self.plan(root), ()
        if self.wants(root, TEST, quick) and self.leads_outside(root):
            modes += plan.wanted(TEST, quick)
        if self.wants(root, LATER, quick):
            modes += plan.wanted(LATER, quick)
        return tuple(dict.fromkeys(modes))

    # reports

    def report(self, root) -> Report | None:
        """The last build of the real folder, also from an earlier start of the app."""
        key = path_key(root)
        if key not in self._reports:
            self._reports[key] = last_report(self.logs, root)
        return self._reports[key]

    def outdated(self, root) -> bool:
        """Whether files are newer than the last good build."""
        report = self.report(root)
        good = report is not None and report.ok and report.action != "Clean"
        return bool(good and self.newer.get(path_key(root)))

    def look_for_newer(self, roots):
        """Compare the last builds with the files, in the background."""
        for root in roots:
            report = self.report(root)
            if report is not None and report.ok and report.action != "Clean":
                self._to_date[path_key(root)] = str(root)
        engine = self.host.engine
        if self._dating is not None or engine is None or not self._to_date:
            return
        due, self._to_date = self._to_date, {}
        reports = {key: self._reports[key] for key in due}

        def date(key: str) -> int | None:
            built = reports[key]
            try:
                return written_since(engine, Path(due[key]), built.head, built.ended, self.matters)
            except (PatchError, OSError, ValueError) as exc:
                logging.getLogger("flowcodr").info("Age of %s: %s", due[key], exc)
                return None

        def work():
            with ThreadPoolExecutor(DATE_LANES) as pool:
                found = {key: pool.submit(copy_context().run, date, key) for key in due}
                return {key: answer.result() for key, answer in found.items()}

        job = self._dating = Job(work, self.host)

        def finished():
            job.deleteLater()
            if self._dating is not job:
                return
            self._dating = None
            for key, number in (job.value or {}).items():
                # built again meanwhile
                if number is None or self._reports.get(key) is not reports[key]:
                    continue
                self.newer[key] = number
            self.dated.emit()
            self.look_for_newer(())

        job.finished.connect(finished)
        job.start()

    def ticket(self, root) -> Ticket | None:
        """The build of a repository that runs or waits."""
        key = path_key(root) if root else ""
        candidates = (self.running, *self.waiting)
        return next((t for t in candidates if t and path_key(t.root) == key), None)

    def active(self) -> bool:
        return self.running is not None or bool(self.waiting) or bool(self.due)

    def holds(self, root) -> bool:
        """A build reads the files of this repository, so nothing may write them."""
        ticket = self.running
        return bool(ticket and ticket.reads_files and path_key(ticket.root) == path_key(root))

    # building

    def start(
        self,
        root,
        *,
        action: str = "Build",
        modes: tuple[str, ...] = (),
        test: bool = False,
        patched: tuple = (),
        title: str = "",
        done=None,
        owner=None,
        cause: Patch | None = None,
        commit: str = "",
    ) -> Ticket | None:
        """Queue a build. The same build is not queued twice."""
        setup = self.plan(root)
        chosen = modes or setup.wanted(TEST if test else BUILD)
        if not setup.solution or not chosen:
            return None
        if not test and owner is None:
            twin = next((t for t in self.waiting if self._same(t, root, action)), None)
            if twin is not None:
                # one build for both, with everything either of them wanted
                chosen = tuple(dict.fromkeys((*twin.order.modes, *chosen)))
                cause = cause or twin.order.cause
                self._remove(twin)
        order = Order(
            Path(root),
            Path(root) / setup.solution,
            tuple(chosen),
            setup,
            self.options(),
            action,
            test,
            tuple(patched),
            self.copies,
            # the builds of a search would push out those of the user
            None if commit else self.logs,
            title,
            cause,
            commit,
        )
        ticket = Ticket(str(root), test, title, order, done, owner=owner)
        ticket.state = replace(ticket.state, steps=len(chosen))
        self.waiting.append(ticket)
        self.changed.emit(str(root))
        self.resume()
        return ticket

    @staticmethod
    def _same(ticket: Ticket, root, action: str) -> bool:
        """A waiting build that a new one can take over. Nobody waits for its result."""
        free = not ticket.test and ticket.owner is None and ticket.done is None
        return free and ticket.order.action == action and path_key(ticket.root) == path_key(root)

    def resume(self):
        """Start the next build whose repository is not being written."""
        if self.running is not None:
            return
        for ticket in list(self.waiting):
            if not self.host.may_build(ticket):
                continue
            self.waiting.remove(ticket)
            self._run(ticket)
            return

    def _run(self, ticket: Ticket):
        engine = self.host.engine
        self._heard.clear()
        self._state = None
        ticket.state = replace(ticket.state, phase="Preparing")
        ticket.started = time.monotonic()
        git = engine.git if engine else None

        def show(state: State):
            self._state = state

        order = ticket.order
        # a program that runs from the copy holds its files
        ends = self.host.programs.free_copy(ticket.root) if order.test else ()

        def work():
            for end in ends:
                end.wait(FREE_LIMIT)
            return builder_for(order, git, self._heard.append, show).run()

        job = Job(work, self.host)
        ticket.job, self.running = job, ticket

        def finished():
            self._timer.stop()
            self._flush()
            self.running = None
            ticket.job = None
            report = job.value
            if ticket.cancelled and report is not None and not report.ok:
                report.stopped = "cancelled"
            if report is None:
                report = Report(ticket.root, stopped="cancelled" if ticket.cancelled else "")
                if job.error is not None:
                    logging.getLogger("flowcodr").error("Build: %s\n%s", job.error, job.trace)
                    report.lines = [str(job.error)]
            job.deleteLater()
            if not ticket.test:
                self._reports[path_key(ticket.root)] = report
                self.newer.pop(path_key(ticket.root), None)
            ticket.over = True
            if ticket.done is not None:
                ticket.done(report)
            self.finished.emit(ticket, report)
            self.changed.emit(ticket.root)
            self.host.build_finished(ticket, report)
            self.resume()

        job.finished.connect(finished)
        self._timer.start()
        self.changed.emit(ticket.root)
        job.start()

    def _flush(self):
        ticket = self.running
        if ticket is None:
            return
        lines = []
        while self._heard and len(lines) < 2000:
            lines.append(self._heard.popleft())
        if lines:
            ticket.lines += lines
            self.printed.emit(ticket, lines)
        if self._state is not None and self._state is not ticket.state:
            before, ticket.state = ticket.state, self._state
            self.progressed.emit(ticket)
            if before.phase in ("Preparing", "Copying") and not ticket.reads_files:
                self.host.job_finished()

    def cancel(self, ticket: Ticket | None):
        if ticket is None:
            return
        ticket.cancelled = True
        if ticket.job is not None:
            ticket.job.token.cancel()
        else:
            self._remove(ticket)

    def _remove(self, ticket: Ticket):
        if ticket in self.waiting:
            self.waiting.remove(ticket)
            report = Report(ticket.root, test=ticket.test, stopped="cancelled")
            ticket.over = True
            if ticket.done is not None:
                ticket.done(report)
            self.changed.emit(ticket.root)

    def stop(self) -> list[Job]:
        """End everything because the window closes."""
        self.waiting.clear()
        self.due.clear()
        self._wanted.clear()
        self._asked.clear()
        self._timer.stop()
        self._told.stop()
        search, self._search = self._search, None
        dating, self._dating = self._dating, None
        for job in (search, dating):
            if job is not None:
                job.token.cancel()
                job.wait()
        ticket, self.running = self.running, None
        if ticket is None or ticket.job is None:
            return []
        ticket.job.finished.disconnect()
        ticket.job.token.cancel()
        return [ticket.job]

    # after patches

    def build_later(self, root, modes: tuple[str, ...], cause: Patch | None = None):
        """Build the real folder as soon as no patch for it is on its way any more."""
        _, earlier, _ = self.due.get(path_key(root), ("", (), None))
        self.due[path_key(root)] = str(root), tuple(dict.fromkeys((*earlier, *modes))), cause

    def start_due(self):
        for key, (root, modes, cause) in list(self.due.items()):
            if not self.host.patches_running(root):
                del self.due[key]
                self.start(root, modes=modes, cause=cause)

    # test copies

    def testing(self) -> bool:
        """A test needs its copy at the moment."""
        return self.running is not None and self.running.test

    def copy_of(self, root) -> Path:
        """Where the test copy of a repository is."""
        return testcopy.folder_for(self.copies, Path(root))

    def clear_copies(self):
        testcopy.clear(self.copies)

    def space(self) -> int:
        try:
            return testcopy.used_space(self.copies)
        except OSError:
            return 0


def propose(root: Path) -> Setup:
    """For a job: what a repository would build. Empty when there is nothing."""
    try:
        return proposed(root)
    except (PatchError, OSError) as exc:
        logging.getLogger("flowcodr").info("Solutions in %s: %s", root, exc)
        return Setup()
