"""The build view: every repository with a solution, its last build, its setup and projects."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import guard, icons
from .builder import Report, Setup, State, reports
from .builds import Ticket
from .buildsetup import Facts, ProjectPage, SetupPage, look_at
from .buildview import OutputView, ProblemsView
from .components import ROLE_INFO, IconLabel, SearchField, StatusBanner, mono
from .history import when_text
from .jobs import Job
from .keys import PAGE_KEY
from .solution import Mode
from .storage import path_key
from .theme import C

PAGE_PROBLEMS, PAGE_OUTPUT, PAGE_SETUP, PAGE_PROJECT = range(4)
SIDEBAR_WIDTH = 300


def mode_words(modes) -> str:
    """`Release x64`, or a count when there are several."""
    modes = [str(Mode.parse(key)) for key in modes]
    return modes[0] if len(modes) == 1 else f"{len(modes)} configurations"


def state_words(state: State) -> str:
    """The step of a running build in a few words."""
    words = (
        f"{state.phase} {state.mode}" if state.phase in ("Building", "Compiling") else state.phase
    )
    if state.steps > 1 and state.step:
        words += f" ({state.step} of {state.steps})"
    return words.strip()


def progress_words(state: State) -> str:
    parts = []
    if state.compiled:
        parts.append("1 file" if state.compiled == 1 else f"{state.compiled} files")
    if state.quiet >= 60:
        parts.append(f"no output for {state.quiet // 60} min")
    return ", ".join(parts)


@dataclass(frozen=True)
class Row:
    root: str
    icon: str
    tone: str
    line: str


class RepoDelegate(QStyledItemDelegate):
    """How the last build went, the name, and one quiet line."""

    def sizeHint(self, option, index):
        return QSize(200, 48)

    def paint(self, painter, option, index):
        row = index.data(ROLE_INFO)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        place = QRect(rect.left() + 12, rect.center().y() - 7, 16, 16)
        icons.icon(row.icon, row.tone).paint(painter, place)
        left, room = rect.left() + 40, rect.width() - 52
        middle = Qt.AlignmentFlag.AlignVCenter
        bold, small = mono(9.75, True), mono(8.75)
        painter.setFont(bold)
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        name = QFontMetrics(bold).elidedText(
            Path(row.root).name, Qt.TextElideMode.ElideMiddle, room
        )
        painter.drawText(QRect(left, rect.top() + 6, room, 20), middle, name)
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        line = QFontMetrics(small).elidedText(row.line, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRect(left, rect.top() + 25, room, 17), middle, line)
        painter.restore()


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
        self._facts: dict[str, Facts] = {}
        self._stamps: dict[str, tuple | None] = {}
        self._look: Job | None = None
        self._jobs: set[Job] = set()
        self._shown_report: Report | None = None
        self._build()
        self.builds.changed.connect(self._changed)
        self.builds.progressed.connect(self._progressed)
        self.builds.printed.connect(self._printed)
        self.builds.finished.connect(self._finished)
        self.builds.looked.connect(self._solutions_found)

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.stack.addWidget(self.splitter)
        self.stack.addWidget(self._build_empty())
        side = QWidget()
        side.setObjectName("sidebar")
        side.setMinimumWidth(220)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QLabel("Repositories")
        head.setObjectName("cardTitle")
        head.setContentsMargins(12, 14, 12, 8)
        column.addWidget(head)
        self.list = QListWidget()
        self.list.setObjectName("buildRepos")
        self.list.setItemDelegate(RepoDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setAccessibleName("Repositories")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._repo_picked)
        column.addWidget(self.list, 1)
        self.splitter.addWidget(side)
        self.pages = QTabWidget()
        self.pages.setObjectName("pages")
        self.pages.setIconSize(QSize(14, 14))
        self.problems = ProblemsView()
        self.problems.open_requested.connect(self.host.open_code)
        self.output = OutputView()
        self.setup_page = SetupPage()
        self.setup_page.edited.connect(self._setup_edited)
        self.setup_page.refresh_wanted.connect(lambda: self._look_at(True))
        self.project_page = ProjectPage()
        self.project_page.edited.connect(self._controls)
        for page, icon_name, name in (
            (self.problems, "alert", "Problems"),
            (self.output, "terminal", "Output"),
            (self.setup_page, "hammer", "Setup"),
            (self.project_page, "sliders", "Project"),
        ):
            self.pages.addTab(page, icons.icon(icon_name), name)
        self.find_text = SearchField("search", "Find in output")
        self.find_text.setFixedWidth(220)
        self.find_text.textChanged.connect(lambda text: self._find(stay=True))
        self.find_text.returnPressed.connect(self._find)
        corner = QWidget()
        place = QHBoxLayout(corner)
        place.setContentsMargins(0, 0, 12, 0)
        place.addWidget(self.find_text)
        self.find_text.hide()
        self.pages.setCornerWidget(corner)
        self.pages.currentChanged.connect(self._page_changed)
        self.splitter.addWidget(self.pages)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([SIDEBAR_WIDTH, 1140])
        layout.addWidget(self._build_dock())
        self.status = StatusBanner(self)
        self.status.ticked.connect(self._spin)
        layout.addWidget(self.status)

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

    def _build_dock(self) -> QWidget:
        keys = self.host.KEYS
        dock = QWidget()
        dock.setObjectName("dock")
        row = QHBoxLayout(dock)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)
        self.meter = MemoryMeter()
        self.meter.hide()
        row.addWidget(self.meter)
        self.agent_button = QPushButton(icons.icon("agent", "signal"), " Copy for Claude")
        self.agent_button.setObjectName("batch")
        self.agent_button.setToolTip(f"Copy the errors with their code ({keys['agent']})")
        self.agent_button.clicked.connect(self.copy_for_agent)
        row.addWidget(self.agent_button)
        row.addStretch()
        self.discard_button = QPushButton(icons.icon("undo"), " Discard")
        self.discard_button.clicked.connect(self.project_page.discard)
        row.addWidget(self.discard_button)
        self.stop_button = QPushButton(icons.icon("stop", "error"), " Stop")
        self.stop_button.setToolTip(f"Stop ({keys['stop_build']})")
        self.stop_button.clicked.connect(self.stop)
        row.addWidget(self.stop_button)
        self.main_button = QPushButton(icons.icon("hammer", "void"), " Build")
        self.main_button.setObjectName("primary")
        self.main_button.setIconSize(QSize(16, 16))
        self.main_button.setProperty("joined", True)
        self.main_button.clicked.connect(self.primary)
        joined = QHBoxLayout()
        joined.setSpacing(0)
        joined.addWidget(self.main_button)
        self.options_button = QToolButton()
        self.options_button.setObjectName("options")
        self.options_button.setIcon(icons.icon("chevron-down", "text"))
        self.options_button.setToolTip("More build actions")
        self.options_button.setAccessibleName("More build actions")
        self.options_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.options_button.setMenu(self.menu)
        joined.addWidget(self.options_button)
        row.addLayout(joined)
        self.dock = dock
        return dock

    # repositories

    def opened(self, root: str = ""):
        """The view comes to the front, for a certain repository if one is given."""
        if root:
            self.root = str(root)
        self.builds.look(self.host.saved_repos(), again=True)
        # files may have changed while the view was away
        self._fill_list(again=True)

    def _solutions_found(self):
        if self.host.shows_builds():
            self._fill_list()

    def run(self, work, done) -> Job:
        job = Job(work, self)
        self._jobs.add(job)

        def finished():
            self._jobs.discard(job)
            job.deleteLater()
            if job.abandoned:
                return
            if job.error is None:
                done(job.value)
            else:
                done(None)

        job.finished.connect(finished)
        job.start()
        return job

    def setup(self) -> Setup:
        return self.builds.plan(self.root)

    def _row(self, root: str) -> Row:
        ticket = self.builds.ticket(root)
        if ticket is not None:
            words = state_words(ticket.state)
            return Row(root, "play", "signal", f"Test: {words}" if ticket.test else words)
        report = self.builds.report(root)
        if report is None:
            return Row(root, "hammer", "dim", self.builds.plan(root).solution)
        if report.stopped == "cancelled":
            icon, tone, words = "ring", "dim", "Cancelled"
        elif report.ok:
            icon, tone, words = "check-circle", "ok", mode_words(report.modes)
        else:
            count = report.errors
            words = "Stopped" if report.stopped else f"{count} error{'s' if count != 1 else ''}"
            icon, tone = "x-circle", "error"
        return Row(root, icon, tone, f"{words}, {when_text(report.started)}")

    def _fill_list(self, again: bool = False):
        roots = [root for root in self.host.saved_repos() if self.builds.plan(root).solution]
        roots.sort(key=lambda root: Path(root).name.casefold())
        known = [self.list.item(i).data(ROLE_INFO).root for i in range(self.list.count())]
        if known != roots:
            with QSignalBlocker(self.list):
                self.list.clear()
                for root in roots:
                    item = QListWidgetItem()
                    item.setToolTip(root)
                    self.list.addItem(item)
                    item.setData(ROLE_INFO, self._row(root))
        for i, root in enumerate(roots):
            self.list.item(i).setData(ROLE_INFO, self._row(root))
        self.stack.setCurrentIndex(0 if roots else 1)
        searching = self.builds.looking
        self.empty_text.setText(
            "Looking for solutions" if searching else "No Visual Studio solution"
        )
        self.add_button.setVisible(not searching)
        keys = [path_key(root) for root in roots]
        wanted = keys.index(path_key(self.root)) if path_key(self.root) in keys else 0
        if roots:
            same = self.list.currentRow() == wanted and self.root == roots[wanted]
            with QSignalBlocker(self.list):
                self.list.setCurrentRow(wanted)
                # a view that gets the focus has a current row that is not selected
                self.list.item(wanted).setSelected(True)
            if again or not same or not self.setup_page.root:
                self._repo_picked()
        else:
            self.root = ""
        self._controls()

    def _repo_picked(self, *_):
        item = self.list.currentItem()
        if item is None:
            return
        root = item.data(ROLE_INFO).root
        self.root = root
        self._show_last()
        self._look_at()
        self._controls()

    def _show_last(self):
        """The running build of the repository, or else its last one."""
        ticket = self.builds.ticket(self.root)
        if ticket is not None:
            self.output.show_lines(ticket.lines)
            self.problems.say(state_words(ticket.state), "hammer", "signal")
            self._show_state(ticket)
            return
        self.show_report(self.builds.report(self.root))

    def show_report(self, report: Report | None):
        self._shown_report = report
        if report is None:
            self.output.show_lines([])
            self.problems.say("No build yet")
            self.status.set("Ready")
        else:
            self.output.show_lines(report.lines)
            self.problems.show_report(report)
            tone = "ok" if report.ok else "info" if report.stopped == "cancelled" else "error"
            self.status.set(f"{report.summary}, {length(report.seconds)}", tone)
        self.status.set_background("")
        self._name_pages()

    def _name_pages(self):
        report = self._shown_report
        count = len(report.problems) if report else 0
        self.pages.setTabText(PAGE_PROBLEMS, f"Problems  {count}" if count else "Problems")
        for i in range(self.pages.count()):
            name = self.pages.tabText(i).split("  ")[0]
            self.pages.setTabToolTip(i, f"{name} ({PAGE_KEY}+{i + 1})")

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
            if found is None:
                found = Facts(problem="The solution could not be read")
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

    def build(self, action: str = "Build", modes: tuple[str, ...] = ()):
        setup = self.setup()
        if not self.root or self.builds.ticket(self.root) is not None:
            return
        if not (modes or setup.modes):
            self.pages.setCurrentIndex(PAGE_SETUP)
            self.status.set("No configuration chosen", "warn")
            return
        if not self.builds.is_ready(self.root):
            self.builds.keep_plan(self.root)
        if self.pages.currentIndex() in (PAGE_SETUP, PAGE_PROJECT):
            self.pages.setCurrentIndex(PAGE_OUTPUT)
        self.builds.start(self.root, action=action, modes=modes)

    def rebuild(self):
        self.build("Rebuild")

    def stop(self):
        self.builds.cancel(self.builds.ticket(self.root))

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
        self.menu.clear()
        setup, keys = self.setup(), self.host.KEYS
        free = bool(self.root) and self.builds.ticket(self.root) is None
        add = self.menu.addAction
        for action in (
            add(icons.icon("refresh"), f"Rebuild\t{keys['rebuild']}", self.rebuild),
            add(icons.icon("trash"), "Clean", lambda: self.build("Clean")),
        ):
            action.setEnabled(free and bool(setup.modes))
        facts = self._facts.get(path_key(self.root)) if self.root else None
        modes = facts.solution.modes if facts and facts.solution else ()
        if modes:
            single = self.menu.addMenu(icons.icon("hammer"), "Build only")
            single.setEnabled(free)
            for mode in modes:
                single.addAction(str(mode), lambda key=mode.key: self.build(modes=(key,)))
        self.menu.addSeparator()
        report = self._shown_report
        result = Path(report.outputs[-1]) if report and report.outputs else None
        action = add(icons.icon("folder-search"), "Show the result in Explorer", self._reveal)
        action.setEnabled(result is not None and result.exists())
        action = add(icons.icon("file-code"), "Open the full log", self._open_log)
        action.setEnabled(bool(report and report.log and Path(report.log).is_file()))
        add(icons.icon("copy"), "Copy the output", self._copy_output)
        earlier = reports(self.builds.logs, self.root) if self.root else []
        if earlier:
            older = self.menu.addMenu(icons.icon("history"), "Earlier builds")
            for entry in earlier:
                words = f"{when_text(entry.started)}   {entry.summary}"
                icon = icons.icon("check" if entry.ok else "x", "ok" if entry.ok else "error")
                older.addAction(icon, words, lambda entry=entry: self.show_report(entry))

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
        for i in range(self.list.count()):
            item = self.list.item(i)
            if path_key(item.data(ROLE_INFO).root) == path_key(root):
                item.setData(ROLE_INFO, self._row(root))
        if self.root and path_key(root) == path_key(self.root):
            ticket = self.builds.ticket(root)
            if ticket is not None and not self.status.working:
                self.output.show_lines(ticket.lines)
                self.problems.say(state_words(ticket.state), "hammer", "signal")
                self._shown_report = None
                self._name_pages()
                self._show_state(ticket)
        self._controls()

    def _progressed(self, ticket: Ticket):
        for i in range(self.list.count()):
            item = self.list.item(i)
            if path_key(item.data(ROLE_INFO).root) == path_key(ticket.root):
                row = self._row(ticket.root)
                if row != item.data(ROLE_INFO):
                    item.setData(ROLE_INFO, row)
        if self._is_shown(ticket):
            self._show_state(ticket)

    def _show_state(self, ticket: Ticket):
        state = ticket.state
        what = "Test build: " if ticket.test else ""
        self.status.work(f"{what}{state_words(state)}", progress_words(state))
        self.problems.empty_text.setText(state.file or state_words(state))
        self.meter.set_state(state)
        self.meter.setVisible(bool(state.limit))

    def _printed(self, ticket: Ticket, lines: list[str]):
        if self._is_shown(ticket):
            self.output.add(lines)

    def _finished(self, ticket: Ticket, report: Report):
        if not self._is_shown(ticket):
            return
        self.show_report(report)
        if not report.ok and report.stopped != "cancelled":
            self.pages.setCurrentIndex(PAGE_PROBLEMS)

    def _spin(self, frame: int):
        ticket = self.builds.ticket(self.root) if self.root else None
        if ticket is not None:
            self.main_button.setIcon(
                icons.spinner_icon(frame, "signal", 16, self.devicePixelRatioF())
            )

    def _page_changed(self, index: int):
        self.find_text.setVisible(index == PAGE_OUTPUT)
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
        root, setup = self.root, self.setup() if self.root else Setup()
        ticket = self.builds.ticket(root) if root else None
        changes = self.project_page.changes()
        reviewing = self.pages.currentIndex() == PAGE_PROJECT and bool(changes)
        report = self._shown_report
        failed = bool(report and not report.ok and report.stopped != "cancelled" and ticket is None)
        self.dock.setVisible(bool(root))
        self.agent_button.setVisible(failed)
        self.discard_button.setVisible(reviewing)
        self.stop_button.setVisible(ticket is not None)
        self.meter.setVisible(ticket is not None and bool(ticket.state.limit))
        tip = f"Build ({self.host.KEYS['build']})"
        if ticket is not None:
            text, state, enabled = "Building…", "working", False
        elif reviewing:
            count = "1 change" if changes == 1 else f"{changes} changes"
            text, state, enabled = f"Review {count}", "", True
            tip = "Open the changes as a patch"
        else:
            text = f"Build {mode_words(setup.modes)}" if setup.modes else "Build"
            state, enabled = "", bool(root)
        self.main_button.setText(f" {text}")
        self.main_button.setToolTip(tip)
        self.main_button.setEnabled(enabled)
        if ticket is None:
            self.main_button.setIcon(icons.icon("eye" if reviewing else "hammer", "void"))
        if self.main_button.property("state") != state:
            self.main_button.setProperty("state", state)
            self.main_button.style().unpolish(self.main_button)
            self.main_button.style().polish(self.main_button)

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
