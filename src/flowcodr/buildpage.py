"""The build view: every repository with a solution, its last build, its setup and projects."""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QRectF, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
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
from .builder import reports, setup_for, solutions
from .buildmodel import Report, Setup, State
from .builds import Ticket
from .buildsetup import Facts, ModePicker, SetupPage, look_at, small_button
from .buildview import OutputView, ProblemsView
from .commitview import Head
from .components import (
    ROLE_INFO,
    IconLabel,
    SearchField,
    Splitter,
    StatusBanner,
    mono,
    rule,
)
from .days import ago, exact
from .desktop import open_with_system
from .hints import Hint, hint
from .history import when_text
from .jobs import Job
from .keys import in_menu, named, page_tip
from .projectpage import ProjectPage
from .repolist import RepoList, Row, names_of
from .repomenu import add_places, show_folder, show_solution
from .repos import Pulled
from .sidepanel import MIN_WIDTH, PanelHeader
from .solution import Mode
from .storage import path_key
from .theme import C

PAGE_OUTPUT, PAGE_PROBLEMS, PAGE_PROJECT, PAGE_SETUP = range(4)
# seconds until all builds are compared with their files again. The chosen ones always are
FRESH = 30.0
# the numbers in the bar: what they count, their color and their tooltip
FIGURES = (
    ("updates", "Updates", "signal", "Repositories with new commits on the server"),
    ("outdated", "Outdated", "warn", "Files are newer than the build"),
    ("failed", "Failed", "error", "The last build failed"),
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
        self._stamps: dict[str, tuple | None] = {}
        self._look: Job | None = None
        self._jobs: set[Job] = set()
        self._shown_report: Report | None = None
        self.names: dict[str, str] = {}
        self._figure = ""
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
        self.host.repos.pulled.connect(self._pulled)
        self.host.repos.dropped.connect(self._pulls_dropped)
        self.builds.changed.connect(self._changed)
        self.builds.progressed.connect(self._progressed)
        self.builds.printed.connect(self._printed)
        self.builds.finished.connect(self._finished)
        self.builds.looked.connect(self._solutions_found)
        self.builds.dated.connect(self._dated)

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
        side = QWidget()
        side.setObjectName("sidebar")
        side.setMinimumWidth(MIN_WIDTH)
        self.sidebar = side
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.panel_header = PanelHeader(self.host.build_panels, self, "Repositories")
        self.list_title = self.panel_header.title
        self.more_button = small_button("plus", "Add to the list", self._show_more)
        # it is the first button of the view and would take the focus when the view opens
        self.more_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.panel_header.add_button(self.more_button)
        column.addWidget(self.panel_header)
        column.addWidget(rule())
        self.list = RepoList(self)
        self.list.currentItemChanged.connect(self._repo_picked)
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.customContextMenuRequested.connect(self._repo_menu)
        column.addWidget(self.list, 1)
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
        self.setup_page = SetupPage(self.builds)
        self.setup_page.edited.connect(self._setup_edited)
        self.setup_page.refresh_wanted.connect(lambda: self._look_at(True))
        self.setup_page.solution_wanted.connect(self._choose_solution)
        self.project_page = ProjectPage()
        self.project_page.edited.connect(self._controls)
        self.project_page.refresh_wanted.connect(lambda: self._look_at(True))
        for page, icon_name, name in (
            (self.output_page, "terminal", "Output"),
            (self.problems, "alert", "Problems"),
            (self.project_page, "sliders", "Project"),
            (self.setup_page, "hammer", "Setup"),
        ):
            self.pages.addTab(page, icons.icon(icon_name), name)
        self.pages.setCornerWidget(self._build_corner())
        self.pages.currentChanged.connect(self._page_changed)
        self.splitter.addWidget(self.pages)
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
        hint(self.agent_button, Hint("Copy the errors with their code", "agent"))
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
        self.main_button = BarButton("hammer", "Build", lambda: self.build(), main=True)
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
        self.stop_button = BarButton("stop", "Stop", self.stop, Hint("Stop", "stop_build"))
        bar.add(self.main_button, self.modes_field, self.stop_button, self.pull_button)
        bar.add(self.rebuild_button, self.clean_button)
        bar.add_divider()
        self.run_button = BarButton("play", "Run", self.run_result)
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
        for name, text, tone, tip in FIGURES:
            figure = self.figures[name] = Figure(text, tone, tip)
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
        return self.pages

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
        usual = Row(root, name, icon="code" if plan.python else "hammer", button="hammer")
        if self.host.repos.pulling(root) or path_key(root) in self._pull_first:
            return replace(
                usual, icon="download", words=(("Pulling", "signal"),), turning=True, ready=False
            )
        if ticket is not None:
            words = state_words(ticket.state)
            words = f"Test: {words}" if ticket.test else words
            running = ticket.running
            tone = "signal" if running else "dim"
            return replace(usual, words=((words, tone),), turning=running, ready=False)
        behind = self.host.repos.behind(root)
        report, words, marks = self.builds.report(root), [], set()
        if self.host.repos.can_pull(root):
            marks.add("updates")
        if report is None:
            words.append((mode_words(plan.modes) or plan.solution, "dim"))
        elif report.stopped == "cancelled":
            usual = replace(usual, icon="ring")
            words += [("Cancelled", "dim"), (ago(report.started), "dim")]
        elif report.ok:
            old = self.builds.outdated(root)
            usual = replace(
                usual, icon="outdated" if old else "check-circle", tone="warn" if old else "ok"
            )
            if old:
                marks.add("outdated")
                words.append(("Outdated", "warn"))
            words += [(mode_words(report.modes), "dim"), (ago(report.started), "dim")]
        else:
            marks.add("failed")
            count = report.errors
            text = "Stopped" if report.stopped else f"{count} error{'s' if count != 1 else ''}"
            usual = replace(usual, icon="x-circle", tone="error")
            words += [(text, "error"), (ago(report.started), "dim")]
        if behind:
            words.insert(0, (f"{behind} behind", "signal"))
        return replace(usual, words=tuple(words), marks=frozenset(marks))

    def tip(self, row: Row) -> str:
        report = self.builds.report(row.root)
        lines = [row.root, self.builds.plan(row.root).solution]
        if report is not None:
            lines.append(f"{report.summary}, {exact(report.started)}")
        if newer := self.builds.outdated(row.root) and self.builds.newer[path_key(row.root)]:
            lines.append("1 file is newer" if newer == 1 else f"{newer:,} files are newer")
        return "\n".join(lines)

    def mouse_left(self):
        """The list never changes its order by itself."""

    def _rows(self) -> list[Row | Head]:
        """The repositories by kind. The title of the list names the first one."""
        roots = [root for root in self.host.saved_repos() if self.builds.shown(root)]
        self.names = names_of(roots)
        roots.sort(key=lambda root: self.names[root].casefold())
        kinds = {"Visual Studio": [], "Python": []}
        for root in roots:
            kinds["Python" if self.builds.plan(root).python else "Visual Studio"].append(root)
        used = [name for name, members in kinds.items() if members]
        self.list_title.setText(used[0] if len(used) > 1 else "Repositories")
        rows = []
        for name in used:
            if rows:
                rows.append(Head(name))
            rows += [self._row(root) for root in kinds[name]]
        return rows

    def _fill_list(self, again: bool = False):
        rows = self._rows()

        def key(row):
            return row.root if isinstance(row, Row) else row

        known = [self.list.item(i).data(ROLE_INFO) for i in range(self.list.count())]
        chosen = self.chosen()
        with QSignalBlocker(self.list):
            if list(map(key, known)) != list(map(key, rows)):
                self.list.clear()
                for row in rows:
                    item = QListWidgetItem()
                    item.setData(ROLE_INFO, row)
                    if isinstance(row, Head):
                        item.setFlags(Qt.ItemFlag.NoItemFlags)
                    self.list.addItem(item)
            for i, row in enumerate(rows):
                self.list.item(i).setData(ROLE_INFO, row)
        places = {path_key(row.root): i for i, row in enumerate(rows) if isinstance(row, Row)}
        self.stack.setCurrentIndex(0 if places else 1)
        self.bar.setVisible(bool(places))
        searching = self.builds.looking
        self.empty_text.setText("Looking for solutions" if searching else "Nothing to build")
        self.add_button.setVisible(not searching)
        self.more_button.setVisible(bool(self._left_out()))
        if self._wished and path_key(self._wished) in places:
            self.root, self._wished = self._wished, ""
            chosen = []
            self._figure = ""
        elif not searching:
            self._wished = ""
        if places:
            wanted = places.get(path_key(self.root), min(places.values()))
            root = rows[wanted].root
            same = self.list.currentRow() == wanted and self.root == root
            kept = [at for r in chosen if (at := places.get(path_key(r))) is not None]
            with QSignalBlocker(self.list):
                if wanted not in kept:
                    self.list.clearSelection()
                if not (same and kept):
                    keep = QItemSelectionModel.SelectionFlag.NoUpdate
                    self.list.setCurrentItem(self.list.item(wanted), keep)
                # a view that gets the focus has a current row that is not selected
                for at in kept if wanted in kept else [wanted]:
                    self.list.item(at).setSelected(True)
            if again or not same or not self.setup_page.root:
                self._repo_picked()
        else:
            self.root = ""
        self._hide_rows()
        self.show_panel()
        self._controls()

    def chosen(self) -> list[str]:
        """The selected repositories. The pages show the one that was clicked last."""
        rows = [item.data(ROLE_INFO) for item in self.list.selectedItems()]
        found = [row.root for row in rows if isinstance(row, Row)]
        return found or ([self.root] if self.root else [])

    def _update_rows(self):
        for i in range(self.list.count()):
            item = self.list.item(i)
            row = item.data(ROLE_INFO)
            if isinstance(row, Row) and (fresh := self._row(row.root)) != row:
                item.setData(ROLE_INFO, fresh)
        self._count_figures()

    def _dated(self):
        if self.host.shows_builds():
            self._update_rows()

    def _update_row(self, root: str):
        for i in range(self.list.count()):
            item = self.list.item(i)
            row = item.data(ROLE_INFO)
            if isinstance(row, Row) and path_key(row.root) == path_key(root):
                if (fresh := self._row(row.root)) != row:
                    item.setData(ROLE_INFO, fresh)

    def _facts_changed(self, root: str):
        """Its server was asked, or a pull goes on."""
        if self.host.shows_builds() and self.builds.shown(root):
            self._update_row(root)
            self._controls()

    # the numbers

    def _count_figures(self):
        rows = [self.list.item(i).data(ROLE_INFO) for i in range(self.list.count())]
        rows = [row for row in rows if isinstance(row, Row)]
        for name, figure in self.figures.items():
            figure.show_number(sum(name in row.marks for row in rows))
        if self._figure and not self.figures[self._figure].number:
            self._filter_list("")

    def _filter_list(self, name: str):
        """Only the repositories a number stands for, all of them chosen, so one more click
        builds them."""
        self._figure = name
        for key, figure in self.figures.items():
            figure.setChecked(key == name)
            figure.setEnabled(bool(figure.number) or key == name)
        self._hide_rows()
        first = None
        with QSignalBlocker(self.list):
            self.list.clearSelection()
            for i in range(self.list.count()):
                item = self.list.item(i)
                row = item.data(ROLE_INFO)
                own = isinstance(row, Row) and path_key(row.root) == path_key(self.root)
                if isinstance(row, Row) and (name in row.marks if name else own):
                    item.setSelected(True)
                    first = item if first is None or own else first
            if first is not None:
                self.list.setCurrentItem(first, QItemSelectionModel.SelectionFlag.NoUpdate)
        if first is not None and path_key(first.data(ROLE_INFO).root) != path_key(self.root):
            self._repo_picked()
        self._controls()

    def end_filter(self) -> bool:
        """Back to the whole list. Tells whether it was shorter."""
        shorter = bool(self._figure)
        if shorter:
            self._filter_list("")
        return shorter

    def _hide_rows(self):
        for i in range(self.list.count()):
            row = self.list.item(i).data(ROLE_INFO)
            marks = row.marks if isinstance(row, Row) else ()
            self.list.item(i).setHidden(bool(self._figure and self._figure not in marks))

    def _left_out(self) -> list[str]:
        """Saved repositories that are not in the list."""
        roots = [r for r in self.host.saved_repos() if not self.builds.shown(r) and Path(r).name]
        return sorted(roots, key=lambda root: Path(root).name.casefold())

    def _show_more(self):
        menu = QMenu(self)
        for root in self._left_out():
            action = menu.addAction(Path(root).name, lambda root=root: self._add(root))
            action.setToolTip(root)
        menu.exec(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))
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
            return setup_for(Path(root), names[0], Setup()) if names else None

        def done(found):
            if isinstance(found, Setup) and found.ready:
                self.builds.save_setup(root, found)
                self._pick(root)
            else:
                self.status.note(f"Nothing to build in {Path(root).name}", "warn")

        self.run(work, done)

    def _pick(self, root: str):
        self.root = root
        with QSignalBlocker(self.list):
            self.list.clearSelection()
        self._fill_list(again=True)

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
        python = all(plan.python for plan in plans)
        word = "Run" if python else "Build"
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
            if not python:
                start = add(
                    icons.icon("play"),
                    f"Start {program.name}" if program else "Start the program",
                    lambda: self._start(program),
                )
                start.setEnabled(program is not None)
            add(icons.icon("repo"), "Show in Repositories", lambda: self.host.show_repo(root))
            menu.addSeparator()
            add_places(menu, self.host, root)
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
        self.status.set(f"{name} removed from the list")
        self.status.offer("undo", "Undo", undo)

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
            self._name_pages()
            self._show_state(ticket)
            return
        self.show_report(self.builds.report(self.root))

    def show_report(self, report: Report | None):
        self._shown_report = report
        self._program = self._program_of(self.root)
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
        self._name_pages()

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

    def _name_pages(self):
        report = self._shown_report
        count = len(report.problems) if report else 0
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
        self.pages.setTabVisible(PAGE_PROJECT, not setup.python)
        modes = facts.solution.usable if facts.solution else ()
        self.modes.show_modes(modes, setup.modes)
        self.modes_field.name.setText("Steps" if setup.python else "Configuration")
        self.project_page.show_solution(self.root, facts, setup.modes[0] if setup.modes else "")
        self._controls()

    def _setup_edited(self, setup: Setup):
        self.builds.save_setup(self.root, setup)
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
            if plan.python and action == "Clean":
                continue
            if not (modes or plan.modes):
                if path_key(root) == path_key(self.root):
                    self.pages.setCurrentIndex(PAGE_SETUP)
                self.status.set("No configuration chosen", "warn")
                continue
            # the steps of a Python project always run completely
            what = "Build" if plan.python else action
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
        """The chosen builds that run or wait."""
        for root in self.chosen():
            self.builds.cancel(self.builds.ticket(root))

    def _modes_picked(self):
        self._setup_edited(replace(self.setup(), modes=self.modes.chosen()))
        self._look_at(True)

    # the result

    def _program_of(self, root: str) -> Path | None:
        """The program the last build made, if it still is there."""
        report = self.builds.report(root)
        if report is None or report.python:
            return None
        made = [Path(path) for path in reversed(report.outputs)]
        found = (path for path in made if path.suffix.casefold() == ".exe" and path.is_file())
        return next(found, None)

    def _start(self, program: Path | None):
        if program is not None:
            self.host.launch(lambda: open_with_system(program))

    def run_result(self):
        self._start(self._program_of(self.root))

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
        if report is None or report.ok:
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
                self._name_pages()
                self._show_state(ticket)
        self._controls()

    def _progressed(self, ticket: Ticket):
        self._update_row(ticket.root)
        if self._is_shown(ticket):
            self._show_state(ticket)

    def _show_state(self, ticket: Ticket):
        state = ticket.state
        what = "Test: " if ticket.test else ""
        self.status.work(f"{what}{state_words(state)}", progress_words(state))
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
        self.list.itemDelegate().frame = frame
        for i in range(self.list.count()):
            row = self.list.item(i).data(ROLE_INFO)
            if isinstance(row, Row) and row.turning:
                self.list.viewport().update(self.list.visualItemRect(self.list.item(i)))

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
        python = bool(plans) and all(plan.python for plan in plans)
        report = self._shown_report
        failed = bool(report and not report.ok and report.stopped != "cancelled" and ticket is None)
        # the corner of the pages
        changes = self.project_page.changes()
        reviewing = page == PAGE_PROJECT and bool(changes)
        self.agent_button.setVisible(failed and page in (PAGE_OUTPUT, PAGE_PROBLEMS))
        self.discard_button.setVisible(reviewing)
        self.review_button.setVisible(reviewing)
        self.review_button.setText(f" Review {changes} {'change' if changes == 1 else 'changes'}")
        self.review_button.setToolTip(named("Open the changes as a patch", "apply"))
        self.find_text.setVisible(page == PAGE_OUTPUT and not self.output.document().isEmpty())
        self.meter.setVisible(
            ticket is not None and bool(ticket.state.limit) and page in (PAGE_OUTPUT, PAGE_PROBLEMS)
        )
        # the bar
        verb = "Run" if python else "Build"
        behind = [place for place in chosen if self.host.repos.can_pull(place)]
        working = len(free) < len(chosen)
        self.main_button.say(verb, len(chosen) if len(chosen) > 1 else 0)
        self.main_button.set_working(working and not free)
        self.main_button.setEnabled(bool(free))
        words = mode_words(plans[0].modes) if single and plans else ""
        if len(chosen) > 1:
            words = f"{len(chosen)} repositories"
        self.main_button.setToolTip(named(f"{verb} {words}".strip(), "build"))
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
        show(self.stop_button, any(self.builds.ticket(place) for place in chosen))
        program = self._program
        show(self.run_button, single and not python)
        self.run_button.setEnabled(program is not None and ticket is None)
        self.run_button.setToolTip(f"Start {program.name}" if program else "No program built yet")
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
        self._name_pages()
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
        jobs = list(self._jobs)
        for job in jobs:
            job.token.cancel()
        return jobs


def length(seconds: float) -> str:
    seconds = max(1, round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02} min"
