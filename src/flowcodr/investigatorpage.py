"""The page that looks for the commit that broke something: the commits with what is known about
each one, and the question to the user when only eyes can tell."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .bisection import BROKEN, SKIPPED, WORKS
from .buildsetup import Dropdown
from .commitview import Head, head_of_day
from .components import ROLE_INFO, IconLabel, mono, paint_day
from .days import ago, day_name, exact
from .investigator import (
    ASKING,
    BUILDING,
    BY_HAND,
    FAILED,
    OVER,
    READING,
    Investigation,
    PastCommit,
)
from .patch import PatchError
from .storage import path_key
from .theme import C

SIGNS = {
    WORKS: ("check-circle", "ok", "Works"),
    BROKEN: ("x-circle", "error", "Broken"),
    SKIPPED: ("minus", "dim", "Skipped"),
}


class PastDelegate(QStyledItemDelegate):
    """What is known, the subject, who, when and the number of a commit."""

    HEIGHT = 32

    def __init__(self, page):
        super().__init__(page.list)
        self.page = page
        self.frame = 0
        self.small, self.code = QFont(page.font()), mono(8.75)
        self.small.setPointSizeF(9)
        self.strong = QFont(self.small)
        self.strong.setBold(True)

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter: QPainter, option, index):
        commit: PastCommit | Head = index.data(ROLE_INFO)
        search, rect = self.page.search, option.rect
        if isinstance(commit, Head):
            paint_day(painter, rect, commit, self.strong, self.small)
            return
        if commit is None or search is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = Qt.AlignmentFlag.AlignVCenter
        here, now = search.verdict(commit.oid), search.current == commit.oid
        guilty = commit in search.culprits
        if guilty:
            painter.fillRect(rect, QColor(C.REMOVED_SOFT))
        elif option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        place = QRect(rect.left() + 14, rect.center().y() - 7, 16, 16)
        good = self.page.good == commit.oid
        if now and search.state == BUILDING:
            painter.translate(place.center())
            painter.rotate(self.frame * 30)
            icons.icon("refresh", "signal").paint(painter, QRect(-8, -8, 16, 16))
            painter.resetTransform()
        elif now:
            icons.icon("eye", "signal").paint(painter, place)
        elif here in SIGNS:
            name, tone, _ = SIGNS[here]
            icons.icon(name, tone).paint(painter, place)
        elif good:
            icons.icon("check-circle", "ok").paint(painter, place)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.DIM if search.is_suspect(commit.oid) else C.LINE))
            painter.drawEllipse(place.center(), 3, 3)
        right = rect.right() - 14
        code = QFontMetrics(self.code).horizontalAdvance("0" * 8)
        painter.setFont(self.code)
        painter.setPen(QColor(C.DIM))
        painter.drawText(
            QRect(right - code, rect.top(), code, rect.height()), middle, commit.oid[:8]
        )
        right -= code + 18
        painter.setFont(self.small)
        metrics = QFontMetrics(self.small)
        when = ago(commit.when)
        if not when.endswith(("now", "min ago", "h ago")):
            # the day is above it already
            when = f"{datetime.fromtimestamp(commit.when):%H:%M}"
        for text, width in ((when, 84), (commit.author, 130)):
            if rect.width() < 520 and width > 100:
                continue
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)
            painter.drawText(QRect(right - width, rect.top(), width, rect.height()), middle, shown)
            right -= width + 14
        faded = not commit.matters or (
            search.search is not None and not search.is_suspect(commit.oid) and not guilty
        )
        painter.setFont(option.font)
        painter.setPen(QColor(C.DIM if faded else C.TEXT))
        left = rect.left() + 42
        subject = option.fontMetrics.elidedText(
            commit.subject, Qt.TextElideMode.ElideRight, max(40, right - left)
        )
        painter.drawText(QRect(left, rect.top(), right - left, rect.height()), middle, subject)
        painter.restore()


class InvestigatorPage(QWidget):
    problems_wanted = Signal(object)

    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.setObjectName("content")
        self.host = host
        self.root = ""
        # the commit that is known to work, by the repository
        self._goods: dict[str, str] = {}
        self._searches: dict[str, Investigation] = {}
        self._shown: tuple = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._build_bar())
        column.addWidget(self._build_answer())
        self.list = QListWidget()
        self.list.setObjectName("places")
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setAccessibleName("Commits")
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.delegate = PastDelegate(self)
        self.list.setItemDelegate(self.delegate)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.currentItemChanged.connect(lambda *_: self._controls())
        self.list.itemDoubleClicked.connect(lambda *_: self.show_commit())
        self.empty = QLabel()
        self.empty.setObjectName("dim")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list)
        self.stack.addWidget(self.empty)
        column.addWidget(self.stack, 1)

    def _build_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("fileBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        self.check = Dropdown()
        self.check.setAccessibleName("Check with")
        self.check.setToolTip("How to find out whether a commit works")
        self.check.setMinimumWidth(190)
        self.worked = QPushButton(icons.icon("check", "ok"), " Worked here")
        self.worked.setCheckable(True)
        self.worked.setToolTip("Mark a commit that still worked, so fewer have to be built")
        self.worked.clicked.connect(self._mark)
        self.button = QPushButton()
        self.button.setObjectName("batch")
        self.button.clicked.connect(self._clicked)
        self.progress = QLabel()
        self.progress.setObjectName("dim")
        row.addWidget(self.check)
        row.addWidget(self.button)
        row.addWidget(self.worked)
        row.addStretch()
        row.addWidget(self.progress)
        return bar

    def _build_answer(self) -> QWidget:
        """The result, or a question that only the user can answer."""
        self.answer = QWidget()
        self.answer.setObjectName("foundBar")
        row = QHBoxLayout(self.answer)
        row.setContentsMargins(14, 8, 12, 8)
        row.setSpacing(8)
        self.answer_icon = IconLabel("search", "signal", 18)
        self.answer_text = QLabel()
        self.answer_text.setObjectName("foundText")
        self.answer_text.setTextFormat(Qt.TextFormat.PlainText)
        self.answer_text.setMinimumWidth(60)
        row.addWidget(self.answer_icon)
        row.addWidget(self.answer_text, 1)

        def button(icon: str, tone: str, text: str, slot) -> QPushButton:
            made = QPushButton(icons.icon(icon, tone), f" {text}")
            made.clicked.connect(slot)
            row.addWidget(made)
            return made

        self.works_button = button("check-circle", "ok", "Works", lambda: self._answer(WORKS))
        self.broken_button = button("x-circle", "error", "Broken", lambda: self._answer(BROKEN))
        self.skip_button = button("minus", "dim", "Skip", lambda: self._answer(SKIPPED))
        self.skip_button.setToolTip("This commit cannot tell")
        self.commit_button = button("commit", "signal", "Show commit", self.show_commit)
        self.copy_button = button("robot", "signal", "Copy for Claude", self.copy_for_agent)
        self.copy_button.setToolTip("The commit, its changes and what fails")
        self.answer.hide()
        return self.answer

    # which repository

    @property
    def search(self) -> Investigation | None:
        return self._searches.get(path_key(self.root)) if self.root else None

    @property
    def good(self) -> str:
        return self._goods.get(path_key(self.root), "") if self.root else ""

    def show_root(self, root: str, facts=None):
        """The commits of a repository. They are read when somebody looks at the page."""
        self.root = root
        self._fill_checks(facts)
        search = self.search
        if search is None and root:
            search = Investigation(self.host, root)
            search.changed.connect(self._changed)
            self._searches[path_key(root)] = search
        if search is not None and self.isVisible():
            search.read()
        self._changed()

    def showEvent(self, event):
        super().showEvent(event)
        if self.search is not None:
            self.search.read()

    def _fill_checks(self, facts):
        before, solution = self.check.currentData(), facts.solution if facts else None
        plan = self.host.builds.plan(self.root)
        self.check.clear()
        for mode in solution.modes if solution is not None else ():
            self.check.addItem(str(mode), mode.key)
        if plan.start.strip() or plan.kind != "own":
            self.check.addItem("By hand", BY_HAND)
        wanted = before or next(iter(plan.wanted("test")), "")
        self.check.setCurrentIndex(max(0, self.check.findData(wanted)))

    def _changed(self):
        search = self.search
        commits = search.commits if search is not None else ()
        if (self.root, commits) != self._shown:
            self._shown = self.root, commits
            self.list.clear()
            today, last = date.today(), None
            for commit in commits:
                day = min(date.fromtimestamp(commit.when), today)
                if day != last:
                    last, head = day, QListWidgetItem()
                    head.setFlags(Qt.ItemFlag.NoItemFlags)
                    head.setData(ROLE_INFO, head_of_day(day, today))
                    head.setData(Qt.ItemDataRole.AccessibleTextRole, day_name(day, today))
                    self.list.addItem(head)
                item = QListWidgetItem()
                item.setData(ROLE_INFO, commit)
                item.setToolTip(f"{commit.subject}\n{commit.author}, {exact(commit.when)}")
                item.setData(Qt.ItemDataRole.AccessibleTextRole, commit.subject)
                self.list.addItem(item)
        self.list.viewport().update()
        self._controls()
        if search is not None and search.running and search.current:
            self._scroll_to(search.current)
        elif search is not None and search.culprits:
            self._scroll_to(search.culprits[0].oid)

    def _scroll_to(self, oid: str):
        item = self.item_of(oid)
        if item is not None:
            self.list.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)

    def item_of(self, oid: str) -> QListWidgetItem | None:
        items = (self.list.item(row) for row in range(self.list.count()))
        return next((i for i in items if getattr(i.data(ROLE_INFO), "oid", "") == oid), None)

    def chosen(self) -> PastCommit | None:
        item = self.list.currentItem()
        found = item.data(ROLE_INFO) if item is not None else None
        return found if isinstance(found, PastCommit) else None

    def _controls(self):
        search, chosen = self.search, self.chosen()
        running = search is not None and search.running
        commits = search.commits if search is not None else ()
        self.check.setEnabled(not running)
        self.button.setText(" Stop" if running else " Search")
        self.button.setIcon(
            icons.icon("stop" if running else "search", "error" if running else "signal")
        )
        self.button.setEnabled(running or (len(commits) > 1 and self.check.count() > 0))
        self.button.setToolTip(
            "" if running else "Build older commits until it is clear which one broke it"
        )
        # the newest one is the one that is broken
        older = chosen is not None and bool(commits) and chosen is not commits[0]
        self.worked.setEnabled(not running and (older or bool(self.good)))
        self.worked.setChecked(chosen is not None and chosen.oid == self.good)
        reading = search is not None and search.state == READING
        self.empty.setText("Reading commits" if reading else "No commits")
        self.stack.setCurrentIndex(0 if commits else 1)
        self._show_progress(search)
        self._show_answer(search)

    def _show_progress(self, search: Investigation | None):
        words = ""
        if search is not None and search.search is not None:
            done, left = len(search.reports), search.search.left
            words = f"{done} built" if done else ""
            if search.running and left:
                words += f"{', ' if words else ''}about {left} left"
        self.progress.setText(words)

    def _show_answer(self, search: Investigation | None):
        state = search.state if search is not None else ""
        asking, over = state == ASKING, state in (OVER, FAILED)
        self.answer.setVisible(asking or over)
        for button in (self.works_button, self.broken_button, self.skip_button):
            button.setVisible(asking)
        culprits = search.culprits if search is not None else ()
        self.commit_button.setVisible(over and len(culprits) == 1)
        self.copy_button.setVisible(over and bool(culprits))
        if asking:
            self.answer_icon.show_icon("eye", "signal")
            commit = search.commit(search.current)
            self.answer_text.setText(
                f"Does it work?  {commit.subject}" if commit else "Does it work?"
            )
        elif over and len(culprits) == 1:
            self.answer_icon.show_icon("bug", "error")
            self.answer_text.setText(culprits[0].subject)
        elif over:
            self.answer_icon.show_icon(
                "info" if state == OVER else "alert", "signal" if state == OVER else "warn"
            )
            self.answer_text.setText(search.note)

    # actions

    def _clicked(self):
        search = self.search
        if search is None:
            return
        if search.running:
            search.stop()
        else:
            search.start(self.check.currentData(), self.good)

    def _mark(self):
        chosen, key = self.chosen(), path_key(self.root)
        if chosen is None or self._goods.get(key) == chosen.oid:
            self._goods.pop(key, None)
        else:
            self._goods[key] = chosen.oid
        self.list.viewport().update()
        self._controls()

    def _answer(self, verdict: str):
        if self.search is not None:
            self.search.answer(verdict)

    def _about(self) -> PastCommit | None:
        """The result, or the row that somebody chose instead."""
        search, chosen = self.search, self.chosen()
        culprits = search.culprits if search is not None else ()
        return chosen if chosen in culprits or not culprits else culprits[0]

    def show_commit(self, commit: PastCommit | None = None):
        commit = commit or (self.chosen() if self.sender() is self.list else self._about())
        if commit is not None:
            self.host.show_repo(self.root)
            self.host.repo_view.show_commit(self.root, commit.oid)

    def copy_for_agent(self):
        """The commit that did it, its changes and what fails since then."""
        from .feedback import culprit_message

        search, engine = self.search, self.host.engine
        if search is None or engine is None or not search.culprits:
            return
        commits, root = search.culprits, Path(self.root)
        # the oldest build that fails says it most clearly
        broken = [c.oid for c in commits if search.verdict(c.oid) == BROKEN]
        report = search.reports.get(broken[-1] if broken else "")
        view = self.host.build_view

        def work():
            return culprit_message(engine, root, commits, report, search.by_hand)

        def done(text):
            if isinstance(text, str):
                QApplication.clipboard().setText(text)
                view.status.note("Message copied", "ok")
            else:
                known = isinstance(text, PatchError | OSError)
                view.status.note(str(text) if known else "The commit could not be read", "error")

        view.run(work, done)

    def _menu(self, point):
        item = self.list.itemAt(point)
        search = self.search
        commit = item.data(ROLE_INFO) if item is not None else None
        if not isinstance(commit, PastCommit) or search is None:
            return
        self.list.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction(icons.icon("commit"), "Show commit", lambda: self.show_commit(commit))
        report = search.reports.get(commit.oid)
        action = menu.addAction(
            icons.icon("alert"), "Show problems", lambda: self.problems_wanted.emit(report)
        )
        action.setEnabled(report is not None and not report.ok)
        menu.addSeparator()
        action = menu.addAction(icons.icon("check"), "Worked here", self._mark)
        action.setEnabled(self.worked.isEnabled())
        menu.addAction(
            icons.icon("copy"), "Copy ID", lambda: QApplication.clipboard().setText(commit.oid)
        )
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def turn(self, frame: int):
        """The build that runs turns its sign."""
        if self.isVisible() and self.search is not None and self.search.state == BUILDING:
            self.delegate.frame = frame
            self.list.viewport().update()

    def active(self) -> bool:
        return any(search.running for search in self._searches.values())

    def forget(self, paths):
        for path in paths:
            search = self._searches.pop(path_key(path), None)
            if search is not None:
                search.stop()
                search.deleteLater()

    def close_jobs(self) -> list:
        return [job for search in self._searches.values() for job in search.close()]
