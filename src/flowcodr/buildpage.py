"""The build view: every repository with a solution, its last build, its setup and projects."""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import guard, icons
from .actionbar import ActionBar, BarButton, Field, Figure
from .builder import program_in, reports, setup_for, solutions
from .buildmodel import NO_PROJECT, TRY, Report, Setup, State
from .builds import Ticket
from .buildsetup import Facts, ModePicker, SetupPage, look_at
from .buildview import OutputView, ProblemsView
from .components import (
    ROLE_INFO,
    IconLabel,
    SearchField,
    Splitter,
    StatusBanner,
    mono,
)
from .days import ago, exact
from .hints import Hint, hint
from .history import when_text
from .investigatorpage import InvestigatorPage
from .jobs import Job
from .keys import in_menu, named, page_tip
from .launcher import Running
from .projectpage import ProjectPage
from .projects import Scope
from .repolist import (
    ERROR,
    FAVORITES,
    LOOK,
    NEWS,
    REST,
    Row,
    Section,
    arranged,
    by_name,
    by_project,
    counted,
    finds,
    latest,
    names_of,
)
from .repomenu import add_places, show_folder, show_solution
from .repopanel import RepoPanel
from .repos import Pulled
from .scopes import add_project_entries, section_entries
from .solution import Mode
from .storage import path_key
from .theme import C

PAGE_OUTPUT, PAGE_PROBLEMS, PAGE_PROJECT, PAGE_SETUP, PAGE_INVESTIGATOR = range(5)
# seconds until all builds are compared with their files again. The chosen ones always are
FRESH = 30.0
GROUPS = (("kind", "Kind"), ("project", "Project"), ("none", "Nothing"))
SORTS = (("name", "Name"), ("latest", "Latest build"))
# what a repository is built with: the name of its section and the key that is saved with it
KINDS = {
    "native": ("Visual Studio", "studio"),
    "sharp": (".NET", "sharp"),
    "python": ("Python", "code"),
    "own": ("Commands", "own"),
}
# what stands beside a favorite, where no section names the kind
SIGNS = {
    "studio": ("studio", "violet"),
    "sharp": ("hash", "violet"),
    "code": ("code", "#8fc7ff"),
    "own": ("terminal", "dim"),
}
# nothing is compiled, so there is nothing to clean either
ONLY_STEPS = ("python", "own")
MODE_NAMES = {"python": "Steps", "own": "Command"}
# the numbers in the bar: what they count, their color, tooltip and icon
FIGURES = (
    ("updates", "Updates", "signal", "Repositories with new commits on the server", "download"),
    ("outdated", "Outdated", "warn", "Files are newer than the build", "outdated"),
    ("failed", "Failed", "error", "The last build failed", "x-circle"),
)


def mode_words(modes) -> str:
    """`Release x64`, or a count when there are several."""
    modes = [str(Mode.parse(key)) for key in modes]
    return " and ".join(modes) if len(modes) < 3 else f"{len(modes)} configurations"


def state_words(state: State) -> str:
    """The step of a running build in a few words."""
    named = state.phase in ("Building", "Compiling", "Running")
    words = f"{state.phase} {state.mode}" if named else state.phase
    if state.steps > 1 and state.step:
        words += f" ({state.step} of {state.steps})"
    return words.strip()


def ticket_words(ticket: Ticket) -> str:
    """The same with what it is for, when it is no plain build."""
    words, order = state_words(ticket.state), ticket.order
    if order is not None and order.commit:
        return f"Investigator: {words}"
    if not ticket.test:
        return words
    return f"{'Try' if order is not None and order.action == TRY else 'Test'}: {words}"


def progress_words(state: State) -> str:
    parts = []
    if state.compiled:
        parts.append("1 file" if state.compiled == 1 else f"{state.compiled} files")
    if state.phase == "Running" and state.file:
        parts.append(state.file)
    if state.quiet >= 60:
        parts.append(f"no output for {state.quiet // 60} min")
    return ", ".join(parts)


class MemoryMeter(QWidget):
    """How much memory the build uses, and where the guard ends it."""

    WIDTH = 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.used = self.limit = 0
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Memory")

    def set_state(self, state: State):
        self.used, self.limit = state.used, state.limit
        jobs = f"\n{state.jobs} compilers at once" if state.jobs > 1 else "\nOne compiler"
        self.setToolTip(
            f"Memory of this build. It ends at {guard.amount(self.limit)}, before the computer "
            f"runs out{jobs}"
        )
        self.updateGeometry()
        self.update()

    def _text(self) -> str:
        if not self.limit:
            return ""
        return f"{self.used / guard.GB:.1f} / {self.limit / guard.GB:.0f} GB"

    def sizeHint(self):
        return QSize(
            self.WIDTH + 10 + QFontMetrics(mono(8.75)).horizontalAdvance("88.8 / 88 GB"), 20
        )

    def paintEvent(self, event):
        if not self.limit:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        part = min(1.0, self.used / self.limit)
        track = QRectF(0, self.height() / 2 - 2.5, self.WIDTH, 5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.LINE_STRONG))
        painter.drawRoundedRect(track, 2.5, 2.5)
        tone = C.REMOVED if part > 0.9 else C.AMBER if part > 0.7 else C.SIGNAL
        painter.setBrush(QColor(tone))
        painter.drawRoundedRect(QRectF(0, track.top(), max(5.0, self.WIDTH * part), 5), 2.5, 2.5)
        painter.setFont(mono(8.75))
        painter.setPen(QColor(C.DIM))
        area = self.rect().adjusted(self.WIDTH + 10, 0, 0, 0)
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, self._text())


class BuildView(QWidget):
    add_requested = Signal()

    def __init__(self, host):
        super().__init__(host.stack)
        self.host = host
        self.builds = host.builds
        self.root = ""
        # the repository to show once the search has found it
        self._wished = ""
        self._facts: dict[str, Facts] = {}
        self._startable = False
        self._stamps: dict[str, tuple | None] = {}
        self._look: Job | None = None
        self._jobs: set[Job] = set()
        self._shown_report: Report | None = None
        self.names: dict[str, str] = {}
        self._figure = ""
        # every repository that can be built, also those that are not on screen
        self._known: dict[str, Row] = {}
        self._sections: dict[str, list[str]] = {}
        # the result in the status bar
        self._said = ""
        # when all builds were compared with their files
        self._asked = -FRESH
        # what the build on screen made
        self._program: Path | None = None
        # builds that wait for a pull
        self._pull_first: dict[str, tuple[str, str, tuple[str, ...]]] = {}
        self._build()
        self.host.repos.changed.connect(self._facts_changed)
        programs = self.host.programs
        programs.changed.connect(self._program_changed)
        programs.printed.connect(self._program_printed)
        programs.crashed.connect(self._program_crashed)
        programs.ended.connect(self._program_ended)
        self.host.repos.pulled.connect(self._pulled)
        self.host.repos.dropped.connect(self._pulls_dropped)
        self.builds.changed.connect(self._changed)
        self.builds.progressed.connect(self._progressed)
        self.builds.printed.connect(self._printed)
        self.builds.finished.connect(self._finished)
        self.builds.looked.connect(self._solutions_found)
        self.builds.dated.connect(self._dated)
        self.host.projects.changed.connect(self._projects_changed)
        self.host.projects.scoped.connect(self._scoped)

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_bar())
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.splitter = Splitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.stack.addWidget(self.splitter)
        self.stack.addWidget(self._build_empty())
        side = self.sidebar = RepoPanel(
            self,
            self.host.build_panels,
            "build",
            GROUPS,
            SORTS,
            "Add a repository",
            self._show_more,
        )
        side.searched.connect(self._fill_list)
        side.rearranged.connect(self._fill_list)
        self.panel_header, self.list = side.header, side.list
        self.add_row = side.add_button
        self.list.currentItemChanged.connect(self._repo_picked)
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.customContextMenuRequested.connect(self._repo_menu)
        self.list.section_menu.connect(self._section_menu)
        self.splitter.addWidget(side)
        self.pages = QTabWidget()
        self.pages.setObjectName("pages")
        self.pages.setIconSize(QSize(14, 14))
        self.output_page = QStackedWidget()
        self.output = OutputView()
        self.output_page.addWidget(self.output)
        self.output_page.addWidget(self._build_quiet())
        self.output_page.setFocusProxy(self.output)
        self.problems = ProblemsView()
        self.problems.open_requested.connect(self.host.open_code)
        self.problems.only_new_picked.connect(self.host.show_only_new)
        self.setup_page = SetupPage(self.builds)
        self.setup_page.edited.connect(self._setup_edited)
        self.setup_page.refresh_wanted.connect(lambda: self._look_at(True))
        self.setup_page.solution_wanted.connect(self._choose_solution)
        self.project_page = ProjectPage()
        self.project_page.edited.connect(self._controls)
        self.project_page.refresh_wanted.connect(lambda: self._look_at(True))
        self.investigator = InvestigatorPage(self.host)
        self.investigator.problems_wanted.connect(self._show_earlier)
        for page, icon_name, name in (
            (self.output_page, "terminal", "Output"),
            (self.problems, "alert", "Problems"),
            (self.project_page, "sliders", "Project"),
            (self.setup_page, "hammer", "Setup"),
            (self.investigator, "search", "Investigator"),
        ):
            self.pages.addTab(page, icons.icon(icon_name), name)
        self.pages.setCornerWidget(self._build_corner())
        self.pages.currentChanged.connect(self._page_changed)
        # beside a list without a row there is nothing to show
        self.main = QStackedWidget()
        self.main.addWidget(self.pages)
        nothing = QWidget()
        nothing.setObjectName("placeholder")
        self.main.addWidget(nothing)
        self.splitter.addWidget(self.main)
        self.splitter.setStretchFactor(1, 1)
        self.host.build_panels.add(self)
        self.status = StatusBanner(self)
        self.status.ticked.connect(self._spin)
        layout.addWidget(self.status)

    def _build_quiet(self) -> QWidget:
        """Instead of an output without a line."""
        page = QWidget()
        page.setObjectName("placeholder")
        column = QVBoxLayout(page)
        column.addStretch(3)
        self.quiet_icon = IconLabel("hammer", "faint", 40)
        column.addWidget(self.quiet_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(8)
        self.quiet_text = QLabel("No build yet")
        self.quiet_text.setObjectName("dim")
        column.addWidget(self.quiet_text, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(4)
        return page

    def _build_corner(self) -> QWidget:
        """What belongs to the page in front."""
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 12, 3)
        row.setSpacing(8)
        self.meter = MemoryMeter()
        self.meter.hide()
        self.agent_button = QPushButton(icons.icon("robot", "signal"), " Copy for Claude")
        self.agent_button.setObjectName("batch")
        hint(self.agent_button, Hint("Copy the problems with their code", "agent"))
        self.agent_button.clicked.connect(self.copy_for_agent)
        self.discard_button = QPushButton(icons.icon("undo"), " Discard")
        self.discard_button.clicked.connect(self.project_page.discard)
        self.review_button = QPushButton(icons.icon("eye", "signal"), " Review")
        self.review_button.setObjectName("batch")
        self.review_button.clicked.connect(self.review_changes)
        self.find_text = SearchField("search", "Find in output")
        self.find_text.setFixedWidth(220)
        self.find_text.textChanged.connect(lambda text: self._find(stay=True))
        self.find_text.returnPressed.connect(self._find)
        for part in (self.meter, self.agent_button, self.discard_button, self.review_button):
            row.addWidget(part)
        row.addWidget(self.find_text)
        return corner

    def _build_empty(self) -> QWidget:
        page = QWidget()
        page.setObjectName("placeholder")
        column = QVBoxLayout(page)
        column.addStretch(3)
        self.empty_icon = IconLabel("hammer", "faint", 44)
        column.addWidget(self.empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(12)
        self.empty_text = QLabel("Looking for solutions")
        self.empty_text.setObjectName("bigTitle")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty_text)
        column.addSpacing(14)
        self.add_button = QPushButton(icons.icon("folder-plus", "void"), " Add repository")
        self.add_button.setObjectName("primary")
        self.add_button.clicked.connect(self.add_requested)
        column.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(4)
        return page

    def _build_bar(self) -> QWidget:
        """What can be done with the chosen repositories, and how all of them are doing."""
        bar = self.bar = ActionBar()
        self.main_button = BarButton(
            "hammer", "Build", lambda: self.build(), main=True, stop=self.stop
        )
        self.modes = ModePicker("Configurations")
        self.modes.setFixedWidth(176)
        self.modes.edited.connect(self._modes_picked)
        self.modes_field = Field("Configuration", self.modes)
        self.pull_button = BarButton("download", "Pull, build", self.pull_and_build)
        self.rebuild_button = BarButton(
            "refresh", "Rebuild", lambda: self.rebuild(), Hint("Rebuild", "rebuild")
        )
        self.clean_button = BarButton(
            "trash", "Clean", lambda: self.build("Clean"), "Delete the build files"
        )
        bar.add(self.main_button, self.modes_field, self.pull_button)
        bar.add(self.rebuild_button, self.clean_button)
        bar.add_divider()
        self.run_button = BarButton("play", "Run", self.run_result, stop=self.stop_program)
        self.studio_button = BarButton(
            "studio",
            "Solution",
            lambda: show_solution(self.host, self.root),
            "Open in Visual Studio",
        )
        self.folder_button = BarButton(
            "folder-search", "Result", self._reveal, "Show the result in Explorer"
        )
        self.options_button = BarButton("notes", "Logs", None, "The log and earlier builds")
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.options_button.set_menu(self.menu)
        bar.add(self.run_button, self.studio_button, self.folder_button, self.options_button)
        bar.add_stretch()
        self.figures = {}
        for name, text, tone, tip, icon in FIGURES:
            figure = self.figures[name] = Figure(text, tone, tip, icon)
            figure.clicked.connect(lambda on, name=name: self._filter_list(name if on else ""))
            bar.add(figure)
        bar.spare = [
            self.figures["updates"],
            self.folder_button,
            self.studio_button,
            self.clean_button,
            self.figures["outdated"],
            self.rebuild_button,
            self.figures["failed"],
            self.run_button,
        ]
        return bar

    # side panel

    @property
    def beside(self) -> QWidget:
        """What the side panel is docked to."""
        return self.main

    def focus_panel(self):
        self.list.setFocus()

    def focus_beside(self):
        self.pages.currentWidget().setFocus()

    def show_panel(self):
        """The panel belongs to the list, so a view without repositories has none."""
        shown = self.host.shows_builds() and self.stack.currentIndex() == 0
        if (self.host.build_panels.front is self) != shown:
            self.host.build_panels.show(self if shown else None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.host.build_panels.fit(self)

    # repositories

    def opened(self, root: str = ""):
        """The view comes to the front, for a certain repository if one is given."""
        if root:
            self.root = self._wished = str(root)
        self.builds.look(self.host.saved_repos(), again=True)
        self.look_for_news()
        # files may have changed while the view was away
        self._stamps.clear()
        self._fill_list(again=True)
        if QApplication.focusWidget() is None or not self.pages.isAncestorOf(
            QApplication.focusWidget()
        ):
            self.list.setFocus()

    def look_for_news(self):
        """Files may be newer than a build, and the server may have more. Asked when the view
        opens and when somebody comes back to the window."""
        listed = [root for root in self.host.saved_repos() if self.builds.shown(root)]
        now = time.monotonic()
        everything = now - self._asked > FRESH
        if everything:
            self._asked = now
        self.builds.look_for_newer(listed if everything else self.chosen())
        self.host.repos.check(listed)
        self._update_rows()

    def check_again(self):
        """Ask the servers of the chosen repositories now, and look at the files again."""
        roots = self.chosen()
        self.builds.look_for_newer(roots)
        self.host.repos.check(roots, asked=True)
        self.status.note("Checking for updates")

    def open_folder(self):
        if self.root:
            show_folder(self.root)

    def came_back(self):
        if self.host.shows_builds():
            self.look_for_news()

    def _solutions_found(self):
        if self.host.shows_builds():
            self._fill_list()
            self.look_for_news()

    def run(self, work, done) -> Job:
        job = Job(work, self)
        self._jobs.add(job)

        def finished():
            self._jobs.discard(job)
            job.deleteLater()
            if job.abandoned:
                return
            if job.error is not None:
                logging.getLogger("flowcodr").error("%s\n%s", job.error, job.trace)
            done(job.value if job.error is None else job.error)

        job.finished.connect(finished)
        job.start()
        return job

    def setup(self) -> Setup:
        return self.builds.plan(self.root)

    def _row(self, root: str) -> Row:
        name = self.names.get(root) or Path(root).name
        plan, ticket = self.builds.plan(root), self.builds.ticket(root)
        report, projects = self.builds.report(root), self.host.projects
        kind, favorite = KINDS[plan.kind][1], projects.is_favorite(root)
        # among the favorites no section says what builds them
        bare = favorite and (not projects.scope.favorites or self.sidebar.group != "kind")
        usual = Row(
            root,
            name,
            button="hammer",
            kind=kind,
            sign=SIGNS[kind] if bare else (),
            favorite=favorite,
            projects=tuple(projects.of(root)),
            when=report.started if report is not None else 0.0,
        )
        if self.host.repos.pulling(root) or path_key(root) in self._pull_first:
            return replace(
                usual, state=NEWS, words=(("Pulling", "signal"),), turning=True, ready=False
            )
        if ticket is not None:
            words = ticket_words(ticket)
            running = ticket.running
            tone = "signal" if running else "dim"
            return replace(usual, words=((words, tone),), turning=running, ready=False)
        behind = self.host.repos.behind(root)
        words, marks = [], set()
        if self.host.repos.can_pull(root):
            marks.add("updates")
        if report is None:
            words.append((mode_words(plan.modes) or "Nothing chosen", "dim"))
        elif report.stopped == "cancelled":
            words += [("Cancelled", "dim"), (ago(report.started), "dim")]
        elif report.ok:
            old = self.builds.outdated(root)
            if old:
                usual = replace(usual, state=LOOK)
                marks.add("outdated")
                words.append(("Outdated", "warn"))
            words += [(mode_words(report.modes), "dim"), (ago(report.started), "dim")]
        else:
            marks.add("failed")
            count = report.errors
            text = "Stopped" if report.stopped else f"{count} error{'s' if count != 1 else ''}"
            usual = replace(usual, state=ERROR)
            words += [(text, "error"), (ago(report.started), "dim")]
        if behind:
            words.insert(0, (f"{behind} behind", "signal"))
            if not marks & {"failed", "outdated"}:
                usual = replace(usual, state=NEWS)
        return replace(usual, words=tuple(words), marks=frozenset(marks))

    def tip(self, row: Row) -> str:
        report = self.builds.report(row.root)
        lines = [row.root, self.builds.plan(row.root).solution]
        if row.projects:
            lines.append(", ".join(project.name for project in row.projects))
        if report is not None:
            lines.append(f"{report.summary}, {exact(report.started)}")
        if newer := self.builds.outdated(row.root) and self.builds.newer[path_key(row.root)]:
            lines.append("1 file is newer" if newer == 1 else f"{newer:,} files are newer")
        return "\n".join(lines)

    def mouse_left(self):
        """The list never changes its order by itself."""

    # the list

    def _scope_roots(self) -> list[str]:
        return [row.root for row in self._known.values() if self.host.projects.shows(row.root)]

    def _parts(self, rows: list[Row]) -> list[tuple[Section, list[Row]]]:
        """The favorites are always at the top."""
        rows = sorted(rows, key=latest if self.sidebar.sort == "latest" else by_name)
        top, scope = [], self.host.projects.scope
        if not scope.favorites:
            top = [(Section(FAVORITES, "Favorites"), [row for row in rows if row.favorite])]
            rows = [row for row in rows if not row.favorite]
        if self.sidebar.group == "project" and not scope.single:
            return top + by_project(rows)
        if self.sidebar.group in ("none", "project"):
            return [*top, (Section(REST, "Others"), rows)]
        kinds = KINDS.values()
        return top + [
            (Section(f"kind:{kind}", text), [row for row in rows if row.kind == kind])
            for text, kind in kinds
        ]

    def sections(self) -> list[str]:
        return [row.key for row in self.list.listed() if isinstance(row, Section)]

    def _fill_list(self, again: bool = False):
        saved = self.host.saved_repos()
        roots = [root for root in saved if self.builds.shown(root)]
        self.names = names_of(roots)
        self._known = {path_key(root): self._row(root) for root in roots}
        searching = self.builds.looking
        self.stack.setCurrentIndex(0 if roots else 1)
        self.bar.setVisible(bool(roots))
        self.empty_text.setText("Looking for solutions" if searching else "Nothing to build")
        self.add_button.setVisible(not searching)
        chosen = self.chosen()
        wished = bool(self._wished) and path_key(self._wished) in self._known
        if wished:
            self.root, self._wished = self._wished, ""
            chosen = [self.root]
            self._show_everything(self.root)
        elif not searching:
            self._wished = ""
        scope, words = self._scope_roots(), self.sidebar.words
        rows = [self._known[path_key(root)] for root in scope]
        if self._figure:
            rows = [row for row in rows if self._figure in row.marks]
        if words:
            rows = [row for row in rows if finds(row, words)]
        parts = self._parts(rows)
        self._sections = {section.key: [r.root for r in found] for section, found in parts if found}
        if wished:
            own = (key for key, found in self._sections.items() if self.root in found)
            self.sidebar.closed.discard(next(own, ""))
        projects = self.host.projects
        self.list.name_projects(
            self.sidebar.group == "project", projects.scope, bool(projects.all())
        )
        self.list.nothing = self.sidebar.nothing(bool(self._figure))
        self.list.show_rows(arranged(parts, self.sidebar.shut(bool(self._figure))))
        self.sidebar.show_number(len(rows), len(roots))
        self._choose_from(chosen, again)
        self.show_panel()
        self._controls()

    def _choose_from(self, chosen: list[str], again: bool):
        """Keep what was chosen, as far as it still is on screen."""
        there = self.list.roots()
        self.main.setCurrentIndex(0 if there else 1)
        if not there:
            if self.root:
                self.root = ""
                self._shown_report = self._program = None
                self._startable = False
                self.status.set("Ready")
            return
        keys = {path_key(root): root for root in there}
        root = keys.get(path_key(self.root)) if self.root else None
        same = root is not None and self.root == root
        root = root or there[0]
        kept = [keys[path_key(r)] for r in chosen if path_key(r) in keys]
        self.list.select(kept if root in kept else [root], root)
        self.root = root
        if again or not same or self.setup_page.root != root:
            self._repo_picked()

    def _show_everything(self, root: str):
        """Whatever would hide this repository ends."""
        with QSignalBlocker(self.sidebar.search):
            self.sidebar.search.clear()
        self._end_figure()
        self.host.projects.reveal(root)

    def _scoped(self):
        """Another part of the repositories, chosen here or in another view."""
        if self.host.shows_builds():
            self._end_figure()
            self._fill_list()

    def _projects_changed(self):
        if self.host.shows_builds():
            self._fill_list()

    def fill_list_menu(self, menu: QMenu):
        """Nothing that only the builds have."""

    def chosen(self) -> list[str]:
        """The selected repositories. The pages show the one that was clicked last."""
        return self.list.selected_roots() or ([self.root] if self.root else [])

    def _update_rows(self):
        self._known = {key: self._row(row.root) for key, row in self._known.items()}
        for row in self.list.rows():
            self.list.put(self._known[path_key(row.root)])
        self._count_figures()

    def _dated(self):
        if self.host.shows_builds():
            self._update_rows()

    def _update_row(self, root: str):
        key = path_key(root)
        known = self._known.get(key)
        if known is not None:
            self._known[key] = self._row(known.root)
            self.list.put(self._known[key])

    def _facts_changed(self, root: str):
        """Its server was asked, or a pull goes on."""
        if self.host.shows_builds() and self.builds.shown(root):
            self._update_row(root)
            self._controls()

    # the numbers

    def _count_figures(self):
        rows = [self._known[path_key(root)] for root in self._scope_roots()]
        for name, figure in self.figures.items():
            figure.show_number(sum(name in row.marks for row in rows))
        if self._figure and not self.figures[self._figure].number:
            self._filter_list("")

    def _end_figure(self):
        self._figure = ""
        for figure in self.figures.values():
            figure.setChecked(False)

    def _filter_list(self, name: str):
        """Only the repositories a number stands for, all of them chosen, so one more click
        builds them."""
        self._figure = name
        for key, figure in self.figures.items():
            figure.setChecked(key == name)
            figure.setEnabled(bool(figure.number) or key == name)
        if not name and self.root:
            self.list.select([self.root])
        self._fill_list()
        if name:
            self.list.select(self.list.roots(), self.root)
            self._selected()

    def end_filter(self) -> bool:
        """Back to more of the list, one step at a time. Tells whether it was shorter."""
        if self.sidebar.end_search():
            return True
        if self._figure:
            self._filter_list("")
            return True
        if self.host.projects.scope:
            self.host.projects.show(Scope())
            return True
        return False

    def _left_out(self) -> list[str]:
        """Saved repositories that are not in the list."""
        roots = [r for r in self.host.saved_repos() if not self.builds.shown(r) and Path(r).name]
        return sorted(roots, key=lambda root: Path(root).name.casefold())

    def _show_more(self):
        """Those that are not on this list, or another folder."""
        others = self._left_out()
        if not others:
            self.add_requested.emit()
            return
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        for root in others:
            name = Path(root).name.replace("&", "&&")
            action = menu.addAction(name, lambda root=root: self._add(root))
            action.setToolTip(root)
        menu.addSeparator()
        menu.addAction(icons.icon("folder-plus"), "Another folder", self.add_requested.emit)
        menu.exec(self.add_row.mapToGlobal(QPoint(self.list.itemDelegate().left(), 0)))
        menu.deleteLater()

    def _add(self, root: str):
        """Put a repository on the list, also one that only has a solution of an example."""
        saved = self.builds.setup(root)
        if saved.solution:
            self.builds.save_setup(root, replace(saved, hidden=False))
            self._pick(root)
            return

        def work():
            names = solutions(Path(root))
            return setup_for(Path(root), names[0], saved) if names else None

        def done(found):
            if isinstance(found, Setup) and found.ready:
                self.builds.save_setup(root, found)
                self._pick(root)
                return
            # there is no solution, but it may have commands of its own
            self.builds.save_setup(root, replace(saved, solution=NO_PROJECT, hidden=False))
            self._pick(root)
            self.pages.setCurrentIndex(PAGE_SETUP)
            self.setup_page.commands.focus_first()

        self.run(work, done)

    def _pick(self, root: str):
        self.root = self._wished = root
        self._fill_list(again=True)

    def _section_menu(self, key: str, spot: QPoint):
        """What can be done with all repositories of a section."""
        roots = self._sections.get(key, [])
        menu = QMenu(self)
        free = [root for root in roots if self._is_free(root)]
        text = f"Build {counted(len(roots), 'repository')}"
        build = menu.addAction(icons.icon("hammer"), text, lambda: self._build_section(key, False))
        pull = menu.addAction(
            icons.icon("download"), "Pull and build", lambda: self._build_section(key, True)
        )
        for action in (build, pull):
            action.setEnabled(bool(free))
        menu.addAction(icons.icon("check"), "Choose all", lambda: self._choose_section(key))
        section_entries(menu, self.host, key)
        menu.exec(spot)
        menu.deleteLater()

    def _choose_section(self, key: str):
        """All of its repositories, so the bar is about them."""
        self.sidebar.open_section(key)
        roots = self._sections.get(key, [])
        self.list.select(roots, self.root)
        if roots and self.root not in roots:
            self._repo_picked()
        self._selected()

    def _build_section(self, key: str, pull: bool):
        self._choose_section(key)
        self.build_all(self._sections.get(key, []), pull=pull)

    def _repo_menu(self, point):
        item = self.list.itemAt(point)
        row = item.data(ROLE_INFO) if item is not None else None
        if not isinstance(row, Row):
            return
        menu = QMenu(self)
        # a click with the right button on another row has chosen it already
        self._fill_repo_menu(menu, self.chosen())
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _fill_repo_menu(self, menu: QMenu, roots: list[str]):
        root, single = roots[0], len(roots) == 1
        add = menu.addAction
        plans = [self.builds.plan(place) for place in roots]
        free = [place for place in roots if self._is_free(place)]
        python = all(plan.kind in ONLY_STEPS for plan in plans)
        word = "Run" if all(plan.only_steps or plan.python for plan in plans) else "Build"
        modes = mode_words(plans[0].modes) if single else ""
        entries = [
            add(
                icons.icon("hammer"),
                in_menu(f"{word} {modes}".strip(), "build"),
                lambda: self.build_all(roots),
            )
        ]
        solution = facts.solution if single and (facts := self._facts_of(root)) else None
        if single and solution is not None and len(solution.usable) > 1:
            only = menu.addMenu(icons.icon("target"), "Run only" if python else "Build only")
            only.setEnabled(bool(free))
            for mode in solution.usable:
                only.addAction(str(mode), lambda key=mode.key: self.build_all(roots, modes=(key,)))
        if not python:
            entries += [
                add(
                    icons.icon("refresh"),
                    in_menu("Rebuild", "rebuild"),
                    lambda: self.build_all(roots, "Rebuild"),
                ),
                add(icons.icon("trash"), "Clean", lambda: self.build_all(roots, "Clean")),
            ]
        entries.append(
            add(
                icons.icon("download"),
                f"Pull and {word.lower()}",
                lambda: self.build_all(roots, pull=True),
            )
        )
        for entry in entries:
            entry.setEnabled(bool(free))
        if len(free) < len(roots):
            stop = add(icons.icon("stop"), in_menu("Stop", "stop_build"), self.stop)
            stop.setEnabled(any(self.builds.ticket(place) for place in roots))
        if single:
            menu.addSeparator()
            program = self._program_of(root)
            if self.host.programs.active(root):
                add(icons.icon("stop"), "Stop the program", lambda: self.host.programs.stop(root))
            else:
                start = add(
                    icons.icon("play"),
                    f"Start {program.name}" if program else "Start the program",
                    lambda: self._start(root),
                )
                start.setEnabled(self._can_start(root))
            add(icons.icon("repo"), "Show in Repositories", lambda: self.host.show_repo(root))
            menu.addSeparator()
            add_places(menu, self.host, root)
        menu.addSeparator()
        add_project_entries(menu, self.host, roots)
        menu.addSeparator()
        hide = add(icons.icon("x"), "Remove from the list\tDel", lambda: self.remove(roots))
        hide.setEnabled(len(free) == len(roots))

    def _facts_of(self, root: str) -> Facts | None:
        return self._facts.get(path_key(root))

    def _is_free(self, root: str) -> bool:
        """No build and no pull is on its way."""
        busy = self.builds.ticket(root) is not None or self.host.repos.pulling(root)
        return not busy and path_key(root) not in self._pull_first

    def remove_chosen(self):
        self.remove(self.chosen())

    def remove(self, roots: list[str]):
        """Off this list, and back with Undo. The repositories stay in the other views."""
        roots = [root for root in roots if self._is_free(root)]
        before = {root: self.builds.setup(root) for root in roots}
        for root in roots:
            self.builds.save_setup(root, replace(self.builds.plan(root), hidden=True))
        if not roots:
            return
        self._fill_list()

        def undo():
            for root, setup in before.items():
                self.builds.save_setup(root, setup)
            self.root = roots[0]
            self._fill_list(again=True)

        name = Path(roots[0]).name if len(roots) == 1 else f"{len(roots)} repositories"
        self.offer_undo(f"{name} removed from the list", undo)

    def offer_undo(self, text: str, undo):
        def back():
            self.status.set("Ready")
            undo()

        self.status.set(text)
        self.status.offer("undo", "Undo", back)

    def _choose_solution(self, name: str):
        root, before = self.root, self.setup()

        def done(setup):
            if isinstance(setup, Setup):
                self.builds.save_setup(root, setup)
            if path_key(root) == path_key(self.root):
                self._fill_list(again=True)
                self._look_at(True)

        self.run(lambda: setup_for(Path(root), name, before), done)

    def _repo_picked(self, *_):
        item = self.list.currentItem()
        if item is None or not isinstance(item.data(ROLE_INFO), Row):
            return
        root = item.data(ROLE_INFO).root
        self.root = root
        if self.sender() is self.list:
            # the user went elsewhere meanwhile
            self._wished = ""
        self._show_last()
        self._look_at()
        if self.pages.currentIndex() in (PAGE_OUTPUT, PAGE_PROBLEMS):
            # what went wrong matters more than the output
            self.pages.setCurrentIndex(PAGE_PROBLEMS if self._went_wrong() else PAGE_OUTPUT)
        self._controls()

    def _went_wrong(self) -> bool:
        report = self._shown_report
        failed = report is not None and not report.ok and report.stopped != "cancelled"
        return failed and bool(report.problems)

    def _show_last(self):
        """The running build of the repository, or else its last one."""
        ticket = self.builds.ticket(self.root)
        if ticket is not None:
            self._show_lines(ticket.lines, state_words(ticket.state))
            self.problems.say(state_words(ticket.state), "hammer", "signal")
            self._shown_report = None
            self.name_pages()
            self._show_state(ticket)
            return
        self.show_report(self.builds.report(self.root))

    def show_report(self, report: Report | None):
        self._shown_report = report
        self._program = self._program_of(self.root)
        self._startable = bool(self.root) and self._can_start(self.root)
        if report is None:
            self._show_lines([], "No build yet")
            self.problems.say("No build yet")
            self.status.set("Ready")
        else:
            self._show_lines(report.lines, "No output")
            self.problems.show_report(report)
            tone = "ok" if report.ok else "info" if report.stopped == "cancelled" else "error"
            self._said = self._result_words(report)
            self.status.set(self._said, tone)
        self.status.set_background("")
        self.name_pages()

    def _result_words(self, report: Report) -> str:
        words = f"{report.summary}, {length(report.seconds)}"
        if len(self.chosen()) > 1:
            return f"{self.names.get(self.root, Path(self.root).name)}: {words}"
        return words

    def _selected(self):
        """One of several builds says which one it was."""
        report = self._shown_report
        if report is not None and self.status.label.text() == self._said:
            self._said = self._result_words(report)
            self.status.set(self._said, self.status.tone)
        self._controls()

    def _show_lines(self, lines: list[str], otherwise: str):
        self.output.show_lines(lines)
        self.quiet_text.setText(otherwise)
        self.output_page.setCurrentIndex(0 if lines else 1)

    def name_pages(self):
        report = self._shown_report
        count = self.problems.count if report else 0
        self.pages.setTabText(PAGE_PROBLEMS, f"Problems  {count}" if count else "Problems")
        for i in range(self.pages.count()):
            name = self.pages.tabText(i).split("  ")[0]
            self.pages.setTabToolTip(i, page_tip(name, i + 1))

    def _look_at(self, again: bool = False):
        """Read the solution of the repository in the background."""
        root, setup = self.root, self.setup()
        if not root:
            return
        facts = self._facts.get(path_key(root))
        if facts is not None:
            self._show_facts(facts)
            if not again and self.setup_page.root == root and facts.solution is not None:
                changed = self._facts_stamp(facts)
                if changed == self._stamps.get(path_key(root)):
                    return
        if self._look is not None:
            self._look.token.cancel()
        options = self.builds.options()

        def done(found):
            self._look = None
            if not isinstance(found, Facts):
                found = Facts((setup.solution,), problem=f"{setup.solution}: {found}")
            self._facts[path_key(root)] = found
            self._stamps[path_key(root)] = self._facts_stamp(found)
            if path_key(root) == path_key(self.root):
                self._show_facts(found)

        self._look = self.run(lambda: look_at(Path(root), setup, options), done)

    @staticmethod
    def _facts_stamp(facts: Facts):
        if facts.solution is None:
            return None
        stamp = []
        for path in (facts.solution.path, *(p.path for p in facts.solution.projects)):
            try:
                stamp.append(path.stat().st_mtime_ns)
            except OSError:
                stamp.append(0)
        return tuple(stamp)

    def _show_facts(self, facts: Facts):
        setup = self.setup()
        self.setup_page.show_setup(self.root, setup, facts)
        solution = facts.solution
        self.pages.setTabVisible(
            PAGE_PROJECT, solution is None or solution.native or solution.managed
        )
        modes = facts.solution.usable if facts.solution else ()
        self.modes.show_modes(modes, setup.modes)
        self.modes_field.name.setText(MODE_NAMES.get(setup.kind, "Configuration"))
        self.project_page.show_solution(self.root, facts, setup.modes[0] if setup.modes else "")
        self.investigator.show_root(self.root, facts)
        self._controls()

    def _setup_edited(self, setup: Setup):
        self.builds.save_setup(self.root, setup)
        self._startable = self._can_start(self.root)
        self._controls()

    # actions

    def primary(self):
        if self.pages.currentIndex() == PAGE_PROJECT and self.project_page.changes():
            self.review_changes()
        else:
            self.build()

    def row_button(self, root: str):
        self.build_all([root])

    def build(self, action: str = "Build", modes: tuple[str, ...] = ()):
        self.build_all(self.chosen(), action, modes)

    def rebuild(self):
        self.build("Rebuild")

    def pull_and_build(self):
        self.build_all(self.chosen(), pull=True)

    def build_all(
        self,
        roots: list[str],
        action: str = "Build",
        modes: tuple[str, ...] = (),
        pull: bool = False,
    ):
        """Build repositories one after the other. Those that want it get new commits first."""
        roots = [root for root in roots if self._is_free(root)]
        waiting, started = [], False
        for root in roots:
            plan = self.builds.plan(root)
            steps = plan.kind in ONLY_STEPS
            if steps and action == "Clean":
                continue
            if not (modes or plan.modes):
                if path_key(root) == path_key(self.root):
                    self.pages.setCurrentIndex(PAGE_SETUP)
                what = "command" if plan.kind == "own" else "configuration"
                self.status.set(f"No {what} chosen", "warn")
                continue
            # the steps of a Python project and own commands always run completely
            what = "Build" if steps else action
            if (pull or plan.pull) and action != "Clean":
                self._pull_first[path_key(root)] = root, what, modes
                waiting.append(root)
            else:
                self._start_build(root, what, modes)
                started = True
        if waiting and self.host.engine is None:
            self._pull_first.clear()
            self.status.set("Git not found, not built", "error")
            return
        if waiting:
            self.host.repos.pull(waiting)
            self._update_rows()
        shown = path_key(self.root) in map(path_key, roots)
        if (started or waiting) and shown:
            if self.pages.currentIndex() in (PAGE_SETUP, PAGE_PROJECT, PAGE_PROBLEMS):
                self.pages.setCurrentIndex(PAGE_OUTPUT)
        self._controls()

    def _start_build(self, root: str, action: str = "Build", modes: tuple[str, ...] = ()):
        if not self.builds.is_ready(root):
            self.builds.keep_plan(root)
        self.builds.start(root, action=action, modes=modes)

    def _pulled(self, results: list[Pulled]):
        """The builds that waited for new commits. Without them nothing old is built."""
        failed = []
        for result in results:
            wanted = self._pull_first.pop(path_key(result.root), None)
            if wanted is None:
                continue
            state = self.host.update_state(result.root)
            alone = state is not None and state.status == "untracked"
            if result.problem and not alone:
                failed.append((wanted, result.problem))
            else:
                self._start_build(*wanted)
        self._update_rows()
        self._controls()
        if not failed:
            return
        (root, action, modes), problem = failed[0]
        name = Path(root).name if len(failed) == 1 else f"{len(failed)} repositories"
        self.status.set(f"{name} not pulled, not built", "error")
        self.status.label.setToolTip(problem)

        def anyway():
            for wanted, _ in failed:
                self._start_build(*wanted)

        self.status.offer("hammer", "Build anyway", anyway, problem)

    def _pulls_dropped(self, roots: list[str]):
        """Somebody stopped the pulls that did not begin, so nothing is built."""
        for root in roots:
            self._pull_first.pop(path_key(root), None)
        self._update_rows()
        self._controls()

    def stop(self):
        """The chosen builds that run or wait. A pull that runs for one goes on without it."""
        for root in self.chosen():
            self._pull_first.pop(path_key(root), None)
            self.builds.cancel(self.builds.ticket(root))
        self._update_rows()
        self._controls()

    def _can_stop(self, roots: list[str]) -> bool:
        """Something is left that was not told to stop yet."""
        tickets = [ticket for root in roots if (ticket := self.builds.ticket(root)) is not None]
        waiting = any(path_key(root) in self._pull_first for root in roots)
        return waiting or any(not ticket.cancelled for ticket in tickets)

    def _modes_picked(self):
        self._setup_edited(replace(self.setup(), modes=self.modes.chosen()))
        self._look_at(True)

    # the result

    def _program_of(self, root: str) -> Path | None:
        """The program the last build made, if it still is there."""
        report = self.builds.report(root)
        if report is None or report.python:
            return None
        return program_in(report.outputs)

    def _can_start(self, root: str) -> bool:
        """A build made a program, or the setup names one."""
        if not self.host.programs.has_program(root):
            return False
        plan = self.builds.plan(root)
        return bool(plan.start.strip()) or plan.python or self._program_of(root) is not None

    def _start(self, root: str):
        report = self.builds.report(root)

        def failed(text: str):
            self.status.set(text, "error")

        self.host.programs.start(root, report.outputs if report else [], failed=failed)

    def run_result(self):
        if self.root:
            self._start(self.root)

    def stop_program(self):
        self.host.programs.stop(self.root)

    # programs

    def _program_changed(self, root: str):
        if self.root and path_key(root) == path_key(self.root):
            self._startable = self._can_start(self.root)
            running = self.host.programs.of(self.root)
            if running is not None and self.builds.ticket(self.root) is None:
                self._show_lines([], running.summary)
                self.status.set(running.summary, "info")
            self._controls()

    def _program_printed(self, running: Running, lines: list[str]):
        if running.tried or not self._is_for(running) or self.builds.ticket(self.root):
            return
        self.output.add(lines)
        self.output_page.setCurrentIndex(0)

    def _program_crashed(self, running: Running, report: Report):
        if not running.tried and self._is_for(running):
            self.show_crash(self.root)

    def _program_ended(self, running: Running):
        if running.tried or not self._is_for(running) or self.builds.ticket(self.root):
            return
        if running.crash is None:
            tone = "error" if running.failed else "info"
            self.status.set(running.summary, tone)

    def _is_for(self, running: Running) -> bool:
        return bool(self.root) and path_key(running.root) == path_key(self.root)

    def show_crash(self, root: str):
        report = self.host.programs.crash(root)
        if report is not None and path_key(root) == path_key(self.root):
            self.show_report(report)
            self.pages.setCurrentIndex(PAGE_PROBLEMS)
            self._controls()

    def review_changes(self):
        """The changed settings go the way of every other change: as a patch."""
        problem = self.project_page.renew()
        contents, message = self.project_page.contents(), self.project_page.message()
        if problem or not contents:
            self.status.set(problem or "No change left", "error" if problem else "info")
            return

        def opened(problem: str):
            if problem:
                self.status.set(problem, "error")
            else:
                self.project_page.discard()

        self.host.open_changes(self.root, contents, message, opened)

    def copy_for_agent(self):
        report = self._shown_report
        if report is None or (report.ok and not report.fresh):
            return
        self.host.copy_build_problem(self.root, report)

    def _fill_menu(self):
        """The output, the log and what was built before."""
        self.menu.clear()
        add, report = self.menu.addAction, self._shown_report
        action = add(icons.icon("file-code"), "Open the full log", self._open_log)
        action.setEnabled(bool(report and report.log and Path(report.log).is_file()))
        action = add(icons.icon("copy"), "Copy the output", self._copy_output)
        action.setEnabled(not self.output.document().isEmpty())
        earlier = reports(self.builds.logs, self.root) if self.root else []
        if earlier:
            self.menu.addSection("Earlier builds")
            for entry in earlier:
                words = f"{when_text(entry.started)}   {entry.summary}"
                icon = icons.icon("check" if entry.ok else "x", "ok" if entry.ok else "error")
                add(icon, words, lambda entry=entry: self._show_earlier(entry))

    def _show_earlier(self, report: Report):
        self.show_report(report)
        self.pages.setCurrentIndex(PAGE_OUTPUT if report.ok else PAGE_PROBLEMS)
        self._controls()

    def _reveal(self):
        from .desktop import reveal

        if self._shown_report and self._shown_report.outputs:
            reveal(Path(self._shown_report.outputs[-1]))

    def _open_log(self):
        if self._shown_report:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._shown_report.log))

    def _copy_output(self):
        QApplication.clipboard().setText(self.output.toPlainText())
        self.status.note("Output copied", "ok")

    # running builds

    def _is_shown(self, ticket: Ticket) -> bool:
        return bool(self.root) and path_key(ticket.root) == path_key(self.root)

    def _changed(self, root: str):
        self._update_row(root)
        if self.root and path_key(root) == path_key(self.root):
            ticket = self.builds.ticket(root)
            if ticket is not None and not self.status.working:
                self._show_lines(ticket.lines, state_words(ticket.state))
                self.problems.say(state_words(ticket.state), "hammer", "signal")
                self._shown_report = None
                self.name_pages()
                self._show_state(ticket)
        self._controls()

    def _progressed(self, ticket: Ticket):
        self._update_row(ticket.root)
        if self._is_shown(ticket):
            self._show_state(ticket)

    def _show_state(self, ticket: Ticket):
        state = ticket.state
        self.status.work(ticket_words(ticket), progress_words(state))
        self.problems.empty_text.setText(state.file or state_words(state))
        self.quiet_text.setText(state_words(state))
        self.meter.set_state(state)
        self.meter.setVisible(bool(state.limit))

    def _printed(self, ticket: Ticket, lines: list[str]):
        if self._is_shown(ticket):
            self.output.add(lines)
            self.output_page.setCurrentIndex(0)

    def _finished(self, ticket: Ticket, report: Report):
        if not self._is_shown(ticket):
            return
        if ticket.order is not None and ticket.order.commit:
            # of a search, which shows it itself
            self._show_last()
            return
        self.show_report(report)
        # somebody who went on to the settings meanwhile stays there
        if report.stopped != "cancelled" and self.pages.currentIndex() in (
            PAGE_PROBLEMS,
            PAGE_OUTPUT,
        ):
            self.pages.setCurrentIndex(PAGE_PROBLEMS if self._went_wrong() else PAGE_OUTPUT)

    def _spin(self, frame: int):
        if self.main_button.working:
            self.main_button.turn(frame)
        self.list.turn(frame)
        self.investigator.turn(frame)

    def _page_changed(self, index: int):
        self._controls()

    def focus_find(self):
        """The settings have their own field. Everywhere else the output is searched."""
        if self.pages.currentIndex() == PAGE_PROJECT:
            field = self.project_page.search
        else:
            self.pages.setCurrentIndex(PAGE_OUTPUT)
            field = self.find_text
        field.setFocus()
        field.selectAll()

    def _find(self, stay: bool = False):
        shift = Qt.KeyboardModifier.ShiftModifier
        back = not stay and bool(QApplication.keyboardModifiers() & shift)
        text = self.find_text.text()
        missing = not self.output.search(text, back, stay)
        self.find_text.setToolTip("No match" if missing else "")
        self.find_text.setProperty("missing", missing)
        self.find_text.style().unpolish(self.find_text)
        self.find_text.style().polish(self.find_text)

    def _controls(self):
        root, chosen = self.root, self.chosen()
        single = len(chosen) == 1
        plans = [self.builds.plan(place) for place in chosen]
        ticket = self.builds.ticket(root) if root else None
        free = [place for place in chosen if self._is_free(place)]
        page = self.pages.currentIndex()
        python = bool(plans) and all(plan.kind in ONLY_STEPS for plan in plans)
        runs = bool(plans) and all(plan.only_steps or plan.python for plan in plans)
        report = self._shown_report
        failed = bool(report and not report.ok and report.stopped != "cancelled" and ticket is None)
        # the corner of the pages
        changes = self.project_page.changes()
        reviewing = page == PAGE_PROJECT and bool(changes)
        warned = bool(report and report.ok and report.fresh and ticket is None)
        self.agent_button.setVisible((failed or warned) and page in (PAGE_OUTPUT, PAGE_PROBLEMS))
        self.discard_button.setVisible(reviewing)
        self.review_button.setVisible(reviewing)
        self.review_button.setText(f" Review {changes} {'change' if changes == 1 else 'changes'}")
        self.review_button.setToolTip(named("Open the changes as a patch", "apply"))
        self.find_text.setVisible(page == PAGE_OUTPUT and not self.output.document().isEmpty())
        self.meter.setVisible(
            ticket is not None and bool(ticket.state.limit) and page in (PAGE_OUTPUT, PAGE_PROBLEMS)
        )
        # the bar
        verb = "Run" if runs else "Build"
        behind = [place for place in chosen if self.host.repos.can_pull(place)]
        # the button that started a build is the one that stops it
        stops = len(free) < len(chosen)
        self.main_button.offer_stop(stops)
        self.main_button.say("Stop" if stops else verb, len(chosen) if len(chosen) > 1 else 0)
        self.main_button.set_working(stops)
        self.main_button.setEnabled(self._can_stop(chosen) if stops else bool(free))
        words = mode_words(plans[0].modes) if single and plans else ""
        if len(chosen) > 1:
            words = f"{len(chosen)} repositories"
        self.main_button.setToolTip(
            named("Stop", "stop_build") if stops else named(f"{verb} {words}".strip(), "build")
        )
        show = self.bar.show_part
        show(self.modes_field, single)
        show(self.pull_button, bool(behind))
        self.pull_button.setText(f"Pull, {verb.lower()}")
        number = self.host.repos.behind(behind[0]) if single and behind else len(behind)
        self.pull_button.say(self.pull_button.text(), number)
        self.pull_button.setToolTip(f"Get the new commits and {verb.lower()}")
        self.pull_button.setEnabled(bool(free))
        for button in (self.rebuild_button, self.clean_button):
            show(button, not python)
            button.setEnabled(bool(free))
        program, plan = self._program, plans[0] if plans else None
        runs_now = single and self.host.programs.active(root)
        show(self.run_button, single and (not python or self._startable))
        self.run_button.offer_stop(runs_now)
        self.run_button.say("Stop" if runs_now else "Run" if verb != "Run" else "Start")
        self.run_button.setEnabled(runs_now or (self._startable and ticket is None))
        name = program.name if program else plan.start if plan and plan.start else ""
        self.run_button.setToolTip(
            f"Stop {name}".strip()
            if runs_now
            else f"Start {name or 'the program'}"
            if self._startable
            else "No program built yet"
        )
        show(self.studio_button, single and not python)
        show(self.folder_button, single and not python)
        self.folder_button.setEnabled(bool(report and report.outputs))
        show(self.options_button, single)
        self._count_figures()
        self.bar.fit()
        if self._pull_first and ticket is None:
            names = [Path(entry[0]).name for entry in self._pull_first.values()]
            self.status.work(f"Pulling {names[0]}" if len(names) == 1 else "Pulling")
        elif ticket is None and self.status.working:
            self.show_report(self.builds.report(root) if root else None)

    def hotkeys_changed(self):
        self.name_pages()
        self._controls()

    def set_page(self, index: int):
        if index < self.pages.count():
            self.pages.setCurrentIndex(index)

    def set_code_font(self, size: int, family: str):
        self.problems.set_code_font(size, family)

    def repos_changed(self):
        """The list of repositories is another one."""
        if self.host.shows_builds():
            self.builds.look(self.host.saved_repos())
            self._fill_list()

    def settings_changed(self):
        """Visual Studio or MSBuild may be another one now."""
        self._facts.clear()
        if self.host.shows_builds():
            self._look_at(True)

    def repository_written(self, root: str):
        """Files changed, so the projects may be others now."""
        self._facts.pop(path_key(root), None)
        if self.root and path_key(root) == path_key(self.root) and self.host.shows_builds():
            self._look_at(True)

    def can_close(self) -> bool:
        pending = self.project_page.pending()
        if not pending:
            return True
        names = ", ".join(Path(root).name for root in pending)
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self,
            "Discard changed settings?",
            f"The changed project settings of {names} are not a patch yet. Discard them?",
            buttons.Discard | buttons.Cancel,
            buttons.Cancel,
        )
        return answer == buttons.Discard

    def close_jobs(self) -> list[Job]:
        self.problems.close_jobs()
        jobs = [*self._jobs, *self.investigator.close_jobs()]
        for job in jobs:
            job.token.cancel()
        return jobs


def length(seconds: float) -> str:
    seconds = max(1, round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02} min"
