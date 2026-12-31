"""The view of the repositories: which ones have something new, what it is, and pulling it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QPoint,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QActionGroup,
    QColor,
    QDesktopServices,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildsetup import Dropdown, small_button
from .commits import Commit
from .commitview import (
    SHOWN,
    ChangesPage,
    CommitDetail,
    CommitList,
    Head,
    ago,
    commit_menu,
    with_heads,
)
from .components import (
    ROLE_INFO,
    IconLabel,
    SearchField,
    Splitter,
    StatusBanner,
    fit_chip,
    rule,
)
from .hints import Hint, hint
from .keys import named, page_tip
from .repolist import PROBLEMS, REST, UPDATES, RepoList, Row, counted, names_of, since
from .repos import Pulled
from .sidepanel import MIN_WIDTH, PanelHeader
from .storage import MAX_REPOSITORIES, path_key
from .theme import C

PAGE_COMMITS, PAGE_CHANGES = range(2)
ORDERS = (("updates", "Updates first"), ("name", "Name"), ("latest", "Latest commit"))
LIMITS = (10, 20, 30, 40, MAX_REPOSITORIES)
DETAIL_WIDTH = 380
EVERYTHING = ""


class RepositoriesView(QWidget):
    def __init__(self, host):
        super().__init__(host.stack)
        self.host = host
        self.repos = host.repos
        # none stands for all of them
        self.chosen: list[str] = []
        self._author = ""
        self._order = host.store.get("repo_order", "updates")
        if self._order not in dict(ORDERS):
            self._order = "updates"
        # repositories may have another place in the list, but not under the mouse
        self._arrange_wanted = False
        self._divided = False
        self.names: dict[str, str] = {}
        self._items: dict[str, QListWidgetItem] = {}
        self._result = ""
        self._undo = None
        self._finding = None
        # a commit whose files were asked for before they were read
        self._opening: Commit | None = None
        self._build()
        self.repos.changed.connect(self._changed)
        self.repos.progressed.connect(self._progressed)
        self.repos.settled.connect(self._settled)
        self.repos.pulled.connect(self._pulled)
        host.builds.looked.connect(self._solutions_found)

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.splitter = Splitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.stack.addWidget(self.splitter)
        self.stack.addWidget(self._build_empty())
        self.splitter.addWidget(self._build_side())
        self.parts = Splitter(Qt.Orientation.Horizontal)
        self.parts.setHandleWidth(1)
        self.parts.setChildrenCollapsible(False)
        self.parts.addWidget(self._build_pages())
        self.detail = CommitDetail(self.host, self.host.repo_panels)
        self.detail.file_picked.connect(self._file_picked)
        self.detail.ready.connect(self._commit_read)
        self.parts.addWidget(self.detail)
        self.parts.setStretchFactor(0, 1)
        self.parts.setStretchFactor(1, 0)
        self.parts.splitterMoved.connect(
            lambda *_: self.host.keep_place("commit_split", [self.parts.sizes()[1]])
        )
        self.splitter.addWidget(self.parts)
        self.splitter.setStretchFactor(1, 1)
        self.host.repo_panels.add(self)
        layout.addWidget(self._build_dock())
        self.status = StatusBanner(self)
        self.status.ticked.connect(self._spin)
        self.status.set("Ready")
        layout.addWidget(self.status)
        # many repositories answer within a moment, and what depends on all of them is built once
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._catch_up)
        # the commits on screen may be others
        self._stale = False
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(120)
        self._typed.timeout.connect(self._show_commits)
        # the times on screen go on
        self._clock = QTimer(self)
        self._clock.setInterval(60_000)
        self._clock.timeout.connect(self._tick)

    def _build_side(self) -> QWidget:
        side = self.sidebar = QWidget()
        side.setObjectName("sidebar")
        side.setMinimumWidth(MIN_WIDTH)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.panel_header = PanelHeader(self.host.repo_panels, self, "Repositories")
        self.check_button = small_button("refresh", "", self.check_chosen)
        hint(self.check_button, Hint("Check for updates", "check"))
        self.add_button = small_button("plus", "Add repositories", self.add)
        self.more_button = small_button("sliders", "List", None)
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.more_button)
        menu.aboutToShow.connect(lambda: self._fill_list_menu(menu))
        self.more_button.setMenu(menu)
        for button in (self.check_button, self.add_button, self.more_button):
            # the first buttons of the view would take the focus when it opens
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.panel_header.add_button(button)
        column.addWidget(self.panel_header)
        column.addWidget(rule())
        self.list = RepoList(self)
        self.list.itemSelectionChanged.connect(self._picked)
        self.list.customContextMenuRequested.connect(self._show_repo_menu)
        # Enter or a double click
        self.list.itemActivated.connect(lambda _: self.commits.setFocus())
        column.addWidget(self.list, 1)
        return side

    def _build_pages(self) -> QWidget:
        self.pages = QTabWidget()
        self.pages.setObjectName("pages")
        self.pages.setIconSize(QSize(14, 14))
        page = QWidget()
        page.setObjectName("content")
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.problem = QLabel()
        self.problem.setObjectName("repoProblem")
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setWordWrap(True)
        self.problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.problem.hide()
        column.addWidget(self.problem)
        self.commit_stack = QStackedWidget()
        self.commits = CommitList()
        self.commits.picked.connect(self._commit_picked)
        self.commits.opened.connect(lambda _: self._open_changes())
        self.commits.older_wanted.connect(self._older)
        self.commits.customContextMenuRequested.connect(self._show_commit_menu)
        self.commit_stack.addWidget(self.commits)
        nothing = QWidget()
        nothing.setObjectName("placeholder")
        middle = QVBoxLayout(nothing)
        middle.addStretch(3)
        self.nothing_icon = IconLabel("commit", "faint", 40)
        middle.addWidget(self.nothing_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        middle.addSpacing(8)
        self.nothing_text = QLabel()
        self.nothing_text.setObjectName("dim")
        middle.addWidget(self.nothing_text, 0, Qt.AlignmentFlag.AlignHCenter)
        middle.addStretch(4)
        self.commit_stack.addWidget(nothing)
        column.addWidget(self.commit_stack, 1)
        self.changes = ChangesPage(self.host)
        self.pages.addTab(page, icons.icon("commit"), "Commits")
        self.pages.addTab(self.changes, icons.icon("columns"), "Changes")
        self.pages.setTabEnabled(PAGE_CHANGES, False)
        self.pages.currentChanged.connect(self._page_changed)
        corner = QWidget()
        row = QHBoxLayout(corner)
        # on the line of the names of the pages
        row.setContentsMargins(0, 0, 12, 3)
        row.setSpacing(8)
        self.new_button = QToolButton()
        self.new_button.setObjectName("chip")
        self.new_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.new_button.setIconSize(QSize(14, 14))
        self.new_button.setIcon(icons.icon("dot", "signal"))
        self.new_button.setCheckable(True)
        self.new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_button.setToolTip("Only new commits")
        self.new_button.toggled.connect(self._show_commits)
        row.addWidget(self.new_button)
        self.seen_button = small_button("check", "Mark as seen", self._mark_seen)
        self.seen_button.setFixedSize(24, 24)
        row.addWidget(self.seen_button)
        self.people = Dropdown()
        self.people.setObjectName("people")
        self.people.setAccessibleName("Person")
        self.people.setToolTip("Commits of one person")
        self.people.activated.connect(self._person_picked)
        row.addWidget(self.people)
        self.search = SearchField("search", "Search commits")
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda *_: self._typed.start())
        self.search.installEventFilter(self)
        row.addWidget(self.search)
        self.pages.setCornerWidget(corner)
        self.pages.installEventFilter(self)
        self.filters = corner
        self._name_pages()
        return self.pages

    def _build_empty(self) -> QWidget:
        page = DropArea()
        column = QVBoxLayout(page)
        column.addStretch(3)
        column.addWidget(IconLabel("repo", "faint", 44), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(12)
        text = QLabel("No repositories")
        text.setObjectName("bigTitle")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(text)
        column.addSpacing(14)
        self.first_button = QPushButton(icons.icon("folder-plus", "void"), " Add repositories")
        self.first_button.setObjectName("primary")
        self.first_button.setToolTip("A repository or a folder with several")
        self.first_button.clicked.connect(self.add)
        column.addWidget(self.first_button, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(4)
        return page

    def _build_dock(self) -> QWidget:
        dock = self.dock = QWidget()
        dock.setObjectName("dock")
        row = QHBoxLayout(dock)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)
        self.folder_button = QPushButton(icons.icon("folder"), " Folder")
        hint(self.folder_button, Hint("Open folder", "reveal"))
        self.folder_button.clicked.connect(self.open_folder)
        self.build_button = QPushButton(icons.icon("hammer"), " Builds")
        self.build_button.setToolTip("Show the builds")
        self.build_button.clicked.connect(lambda: self.host.show_builds(self.chosen[0]))
        self.options_button = QPushButton(icons.icon("sliders"), " Options")
        self.options_button.setToolTip("Options of the repository")
        self.options_button.clicked.connect(self._show_options)
        for button in (self.folder_button, self.build_button, self.options_button):
            row.addWidget(button)
        row.addStretch()
        self.stop_button = QPushButton(icons.icon("stop", "error"), " Stop")
        self.stop_button.setToolTip("Leave out the repositories that wait")
        self.stop_button.clicked.connect(self._stop_pulls)
        row.addWidget(self.stop_button)
        self.all_button = QPushButton(icons.icon("download", "signal"), " Pull all")
        self.all_button.setObjectName("batch")
        self.all_button.clicked.connect(self.pull_all)
        row.addWidget(self.all_button)
        self.main_button = QPushButton(icons.icon("download", "void"), " Pull")
        self.main_button.setObjectName("primary")
        self.main_button.setIconSize(QSize(16, 16))
        self.main_button.clicked.connect(self.primary)
        row.addWidget(self.main_button)
        return dock

    # side panel

    @property
    def beside(self) -> QWidget:
        return self.parts

    def focus_panel(self):
        self.list.setFocus()

    def focus_beside(self):
        if self.pages.currentIndex() == PAGE_CHANGES:
            self.changes.diff.setFocus()
        else:
            self.commits.setFocus()

    def show_panel(self):
        shown = self.host.shows_repos() and self.stack.currentIndex() == 0
        if (self.host.repo_panels.front is self) != shown:
            self.host.repo_panels.show(self if shown else None)

    def divide(self):
        """The list of commits gets the room, the commit keeps the width the user gave it."""
        saved = self.host.place("commit_split", 1)
        room = self.parts.width() - self.parts.handleWidth()
        wide = saved[0] if saved else max(DETAIL_WIDTH, room * 30 // 100)
        wide = max(self.detail.minimumWidth(), min(wide, room * 55 // 100))
        self.parts.setSizes([room - wide, wide])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.host.repo_panels.fit(self)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._divided:
            self._divided = True
            QTimer.singleShot(0, self, self.divide)

    # view

    def opened(self):
        self.repos.start()
        self._arrange()
        self._show_commits()
        self._clock.start()
        self.list.setFocus()

    def engine_ready(self, message: str = "", tone: str = "info"):
        """Git was found, or it was not."""
        self.status.set("Ready" if tone == "info" or not message else message, tone)
        self._result = message if tone in ("warn", "error") else ""
        self.repos.refresh()
        self._show_commits()
        self._controls()

    def leave(self):
        self.repos.rest()
        self.detail.stop()
        self.changes.stop()
        for timer in (self._later, self._typed, self._clock):
            timer.stop()

    def _tick(self):
        self.commits.viewport().update()
        self._update_rows()
        self._say_state()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "commits"):
            self.list.viewport().update()
            self.commits.viewport().update()

    # the list

    def _row(self, root: str) -> Row:
        found, state = self.repos.look_of(root), self.repos.state_of(root)
        behind, ahead = self.repos.behind(root), self.repos.ahead(root)
        outcome, running = self.repos.outcomes.get(path_key(root)), self.repos.pulling(root)
        name = self.names.get(root) or Path(root).name
        row = Row(root, name, branch=found.branch if found is not None else "")
        if running:
            words = ("Pulling", "signal") if running == "running" else ("Waiting", "dim")
            return replace(
                row, icon="download", words=(words,), turning=running == "running", group=UPDATES
            )
        if found is None:
            return row
        if found.problem:
            words = "Folder missing" if found.missing else "Not readable"
            return replace(
                row, icon="x-circle", tone="error", words=((words, "error"),), group=PROBLEMS
            )
        words, icon, tone, group = [], "ring", "dim", REST
        if outcome is not None and outcome.problem:
            icon, tone, group = "alert", "warn", PROBLEMS
            words.append(("Not pulled", "warn"))
        elif outcome is not None and outcome.commits:
            words.append((f"{outcome.commits} pulled", "ok"))
        if behind and ahead:
            words += [(f"{behind} behind", "warn"), (f"{ahead} ahead", "warn")]
            icon, tone, group = "alert", "warn", PROBLEMS
        elif behind:
            if not self.repos.can_pull(root):
                words.append((f"{behind} behind", "signal"))
            if group != PROBLEMS:
                icon, tone, group = "download", "signal", UPDATES
        elif ahead:
            words.append((f"{ahead} not pushed", "warn"))
            icon, tone = "upload", "warn"
        elif state is not None and state.status == "failed":
            words.append(("Server not reached", "warn"))
            icon, tone, group = "alert", "warn", PROBLEMS
        elif state is not None and state.status == "current" and icon == "ring":
            icon, tone = "check-circle", "ok"
        if found.conflicts or found.unfinished:
            text = counted(found.conflicts, "conflict") if found.conflicts else ""
            words.insert(0, (text or f"{found.unfinished} not finished", "warn"))
            icon, tone, group = "alert", "warn", PROBLEMS
        elif not found.branch and found.head:
            words.insert(0, ("No branch", "dim"))
        elif not found.upstream and found.head:
            words.append(("Only here", "dim"))
        if found.changed:
            words.append((f"{found.changed} changed", "dim"))
        if len(words) < 2 and found.commits:
            words.append((ago(found.commits[0].when), "dim"))
        pull = behind if self.repos.can_pull(root) else 0
        return replace(row, icon=icon, tone=tone, words=tuple(words), pull=pull, group=group)

    def _all_row(self, rows: list[Row]) -> Row:
        updates = sum(bool(row.pull) for row in rows)
        problems = sum(row.group == PROBLEMS for row in rows)
        words = [(counted(updates, "update"), "signal")] if updates else []
        if problems:
            words.append((counted(problems, "problem"), "warn"))
        if not words:
            words = [(counted(len(rows), "repository"), "dim")]
        return Row(
            EVERYTHING, icon="layers", tone="signal" if updates else "dim", words=tuple(words)
        )

    def tip(self, row: Row) -> str:
        if not row.root:
            return ""
        found, state = self.repos.look_of(row.root), self.repos.state_of(row.root)
        lines = [row.root]
        if found is not None:
            if found.branch:
                lines.append(
                    f"{found.branch} → {found.upstream}" if found.upstream else found.branch
                )
            if found.names:
                more = found.changed - len(found.names)
                lines.append(
                    "Changed: " + ", ".join(found.names) + (f" and {more} more" if more > 0 else "")
                )
        when = self.host.update_age(row.root)
        if state is not None and when is not None:
            lines.append(f"Checked {since(when)}")
        elif not self.host.checks_updates(row.root):
            lines.append("No checks for updates")
        return "\n".join(lines)

    def _listed(self) -> list[Row | Head]:
        rows = [self._row(root) for root in self.host.saved_repos()]
        by_name = sorted(rows, key=lambda row: row.name.casefold())
        everything = [self._all_row(rows)] if len(rows) > 1 else []
        if self._order == "latest":

            def newest(row: Row) -> int:
                found = self.repos.look_of(row.root)
                return -found.commits[0].when if found is not None and found.commits else 0

            return everything + sorted(by_name, key=newest)
        groups = [
            (name, [r for r in by_name if r.group == name]) for name in (UPDATES, PROBLEMS, REST)
        ]
        if self._order == "name" or not any(members for _, members in groups[:2]):
            return everything + by_name
        listed: list[Row | Head] = everything
        for name, members in groups:
            if members:
                listed += [Head(name), *members]
        return listed

    def _arrange(self):
        """Put the repositories in their order. Not while the mouse is over them, because then
        a click would reach another one."""
        if self.list.count() and self.list.viewport().underMouse() and self._same_repos():
            self._arrange_wanted = True
            self._update_rows()
            return
        self._arrange_wanted = False
        self.names = names_of(self.host.saved_repos())
        self.commits.itemDelegate().names = self.names
        listed = self._listed()
        current, bar = self.list.currentItem(), self.list.verticalScrollBar()
        kept = current.data(ROLE_INFO).root if current is not None else None
        top = bar.value()

        def key(row):
            return row.root if isinstance(row, Row) else row

        known = [self.list.item(i).data(ROLE_INFO) for i in range(self.list.count())]
        if list(map(key, known)) != list(map(key, listed)):
            with QSignalBlocker(self.list):
                self.list.clear()
                self._items = {}
                for row in listed:
                    item = QListWidgetItem()
                    item.setData(ROLE_INFO, row)
                    if isinstance(row, Head):
                        item.setFlags(Qt.ItemFlag.NoItemFlags)
                    elif row.root:
                        self._items[path_key(row.root)] = item
                    self.list.addItem(item)
                self._select(self.chosen, kept)
            bar.setValue(top)
        self._update_rows()
        self.stack.setCurrentIndex(0 if self.host.saved_repos() else 1)
        self.dock.setVisible(self.stack.currentIndex() == 0)
        self.show_panel()
        self._controls()

    def _same_repos(self) -> bool:
        shown = {root for row in self._rows() if (root := row.root)}
        return shown == set(self.host.saved_repos())

    def _rows(self) -> list[Row]:
        found = [self.list.item(i).data(ROLE_INFO) for i in range(self.list.count())]
        return [row for row in found if isinstance(row, Row)]

    def mouse_left(self):
        if self._arrange_wanted:
            self._arrange()

    def _select(self, roots: list[str], current: str | None = None):
        """Choose repositories without telling anybody. None stands for all of them."""
        wanted = {path_key(root) for root in roots}
        first = None
        with QSignalBlocker(self.list):
            self.list.clearSelection()
            for i in range(self.list.count()):
                item = self.list.item(i)
                row = item.data(ROLE_INFO)
                if not isinstance(row, Row):
                    continue
                if (path_key(row.root) in wanted) if row.root else not wanted:
                    if first is None or row.root == current:
                        first = item
                    item.setSelected(True)
            if first is None and self.list.count():
                first = self.list.item(0)
                first.setSelected(True)
            if first is not None:
                self.list.setCurrentItem(first, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.chosen = self._selected_roots()

    def _selected_roots(self) -> list[str]:
        rows = [item.data(ROLE_INFO) for item in self.list.selectedItems()]
        rows = [row for row in rows if isinstance(row, Row)]
        if any(not row.root for row in rows):
            return []
        return [row.root for row in rows]

    def _update_rows(self):
        listed = {root: self._row(root) for root in self.host.saved_repos()}
        for i in range(self.list.count()):
            item = self.list.item(i)
            row = item.data(ROLE_INFO)
            if isinstance(row, Row):
                fresh = listed.get(row.root) if row.root else self._all_row(list(listed.values()))
                if fresh is not None and fresh != row:
                    item.setData(ROLE_INFO, fresh)

    def _changed(self, root: str):
        """Facts of a repository are new. Only its own row is painted again."""
        if not self.host.shows_repos():
            self.host.repos_counted()
            return
        key = path_key(root)
        item = self._items.get(key)
        if item is not None:
            fresh = self._row(item.data(ROLE_INFO).root)
            if fresh != item.data(ROLE_INFO):
                item.setData(ROLE_INFO, fresh)
        if not self.chosen or key in map(path_key, self.chosen):
            self._stale = True
        if not self._later.isActive():
            self._later.start(400 if self.repos.reading() else 60)

    def _catch_up(self):
        rows = self._rows()
        if rows and not rows[0].root:
            fresh = self._all_row(rows[1:])
            if fresh != rows[0]:
                self.list.item(0).setData(ROLE_INFO, fresh)
        if self._stale:
            self._show_commits()
        self._controls()

    def _picked(self):
        before = self.chosen
        if self.list.selectedItems():
            self.chosen = self._selected_roots()
        else:
            # a click beside the rows chooses everything
            self._select([])
        if self.chosen == before:
            return
        self._result, self._undo = "", None
        self.commits.touched = False
        self.pages.setCurrentIndex(PAGE_COMMITS)
        self._show_commits()
        self._controls()
        self._say_state()

    # commits

    def _found(self) -> list[Commit]:
        """The commits of the chosen repositories, the latest first. The same repository can be
        there twice, in two folders."""
        roots = self.chosen or self.host.saved_repos()
        looks = [found for root in roots if (found := self.repos.look_of(root)) is not None]
        if len(looks) == 1:
            return list(looks[0].commits)
        once: dict[str, Commit] = {}
        for found in looks:
            for commit in found.commits:
                once.setdefault(commit.oid, commit)
        return sorted(once.values(), key=lambda commit: (-commit.when, not commit.incoming))

    def _show_commits(self, *_):
        self._stale = False
        self._typed.stop()
        found = self._found()
        fresh = sum(commit.new for commit in found)
        self._fill_people(found)
        self.new_button.setText(f"New {fresh:,}")
        fit_chip(self.new_button)
        if not fresh and self.new_button.isChecked():
            with QSignalBlocker(self.new_button):
                self.new_button.setChecked(False)
        self.new_button.setVisible(bool(fresh))
        self.seen_button.setVisible(any(c.new and not c.incoming for c in found))
        words = self.search.text().casefold().split()
        shown = found
        if self.new_button.isChecked():
            shown = [commit for commit in shown if commit.new]
        if self._author:
            shown = [commit for commit in shown if commit.author == self._author]
        if words:
            shown = [commit for commit in shown if commit.matches(words)]
        filtered = shown is not found
        single = len(self.chosen or self.host.saved_repos()) == 1
        root = (self.chosen or self.host.saved_repos() or [""])[0]
        look = self.repos.look_of(root) if single else None
        older = root if look is not None and look.more and not self.new_button.isChecked() else ""
        self.commits.show_rows(with_heads(shown[:SHOWN], single, older), not single)
        if not shown and not older:
            self._say_nothing(filtered, single)
        self.commit_stack.setCurrentIndex(0 if shown or older else 1)
        self._fit_filters()
        self.search.set_note(f"{len(shown):,}" if words else "")
        self._show_problem()

    def _fit_filters(self):
        """The names of the pages stay readable, so the search and the people give way."""
        tabs = self.pages.tabBar().sizeHint().width() + 24
        others = [self.new_button, self.seen_button]
        used = sum(b.sizeHint().width() + 8 for b in others if not b.isHidden())
        room = self.pages.width() - tabs - used - 20
        people = self.people.count() > 2
        self.people.setVisible(people and room >= 240)
        if not self.people.isHidden():
            wide = min(170, room - 128)
            self.people.setFixedWidth(wide)
            room -= wide + 8
        self.search.setFixedWidth(max(80, min(220, room)))

    def _say_nothing(self, filtered: bool, single: bool):
        roots = self.chosen or self.host.saved_repos()
        reading = any(self.repos.look_of(root) is None for root in roots)
        text, icon = "No commits", "commit"
        if filtered:
            text, icon = "No match", "search"
        elif reading and self.host.git_missing():
            text, icon = "Git not found", "alert"
        elif reading:
            text = "Reading commits"
        elif single and (found := self.repos.look_of(roots[0])) is not None and found.missing:
            text, icon = "Folder missing", "folder"
        self.nothing_text.setText(text)
        self.nothing_icon.show_icon(icon, "faint")
        self.detail.show_commit(None)

    def _fill_people(self, found: list[Commit]):
        count: dict[str, int] = {}
        for commit in found:
            count[commit.author] = count.get(commit.author, 0) + 1
        people = sorted(count, key=lambda name: (-count[name], name.casefold()))
        entries = [("Everyone", ""), *((f"{name}   {count[name]:,}", name) for name in people)]
        known = [
            (self.people.itemText(i), self.people.itemData(i)) for i in range(self.people.count())
        ]
        if entries != known:
            self.people.clear()
            for text, name in entries:
                self.people.addItem(text, name)
        at = self.people.findData(self._author)
        if at < 0:
            self._author, at = "", 0
        self.people.setCurrentIndex(at)

    def _person_picked(self, *_):
        self._author = self.people.currentData() or ""
        self._show_commits()

    def _show_problem(self):
        """Why a repository was not pulled or read, above its commits."""
        text = ""
        if len(self.chosen) == 1:
            root = self.chosen[0]
            found, state = self.repos.look_of(root), self.repos.state_of(root)
            outcome = self.repos.outcomes.get(path_key(root))
            if found is not None and found.problem:
                # the page says it already
                text = "" if found.missing else found.problem
            elif outcome is not None and outcome.problem:
                text = outcome.problem
            elif state is not None and state.status == "failed":
                text = state.problem
            elif found is not None and found.unfinished:
                text = f"{found.unfinished} not finished. Complete it in your Git program first."
            elif self.repos.behind(root) and self.repos.ahead(root):
                text = (
                    "Own commits and new ones on the server. FlowCodr does not merge them, "
                    "so pull in your Git program."
                )
            elif outcome is not None and outcome.submodules:
                text = "Submodules with a new version were not updated: " + ", ".join(
                    outcome.submodules
                )
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def _commit_picked(self, commit: Commit | None):
        before = self.changes.commit
        self.detail.show_commit(commit)
        if before is not None and (commit is None or commit.oid != before.oid):
            self.changes.clear()
            self.pages.setTabEnabled(PAGE_CHANGES, False)

    def _file_picked(self, index: int, chosen: bool):
        """A click opens the file. The arrow keys only change what is on screen already."""
        found = self.detail.details
        if found is None or not (chosen or self.pages.currentIndex() == PAGE_CHANGES):
            return
        self.pages.setTabEnabled(PAGE_CHANGES, True)
        self.changes.show_file(found.commit, found.files[index])
        self.pages.setCurrentIndex(PAGE_CHANGES)

    def _open_changes(self):
        """Enter or a double click on a commit: its first file."""
        if self.detail.details is None:
            # it opens as soon as it was read
            self._opening = self.detail.commit
            return
        if self.detail.files.currentRow() < 0:
            self.detail.files.setCurrentRow(0)
        self._file_picked(max(0, self.detail.files.currentRow()), True)
        self.changes.diff.setFocus()

    def _commit_read(self):
        wanted, self._opening = self._opening, None
        if wanted is not None and wanted == self.detail.commit:
            self._open_changes()

    def _older(self, root: str):
        self.repos.look_back(root)
        self.status.note("Reading older commits")

    def _show_commit_menu(self, point: QPoint):
        commit = self.commits.indexAt(point).data(ROLE_INFO)
        if isinstance(commit, Commit):
            place = self.commits.viewport().mapToGlobal(point)
            commit_menu(self, commit, self.detail.details, place)

    def _mark_seen(self):
        self.repos.mark_seen(self.chosen or self.host.saved_repos())
        self._show_commits()

    # pages, keys and search

    def _page_changed(self, index: int):
        self.filters.setVisible(index == PAGE_COMMITS)
        self._controls()

    def _name_pages(self):
        for i in range(self.pages.count()):
            self.pages.setTabToolTip(i, page_tip(self.pages.tabText(i), i + 1))

    def hotkeys_changed(self):
        self._name_pages()
        self._controls()

    def set_page(self, index: int):
        if index == PAGE_CHANGES and not self.pages.isTabEnabled(index):
            self._open_changes()
        elif index < self.pages.count():
            self.pages.setCurrentIndex(index)

    def focus_find(self):
        self.pages.setCurrentIndex(PAGE_COMMITS)
        self.search.setFocus()
        self.search.selectAll()

    def step_change(self, direction: int):
        if self.pages.currentIndex() == PAGE_CHANGES:
            self.changes.step_change(direction)
        else:
            self._open_changes()

    def step_file(self, direction: int):
        if self.pages.currentIndex() != PAGE_CHANGES:
            self._open_changes()
            return
        state = self.detail.step(direction)
        if state == "only":
            self.host.notice.say("Only file")
        elif state == "wrap":
            self.host.notice.say("First file" if direction > 0 else "Last file", "wrap")

    def eventFilter(self, watched, event):
        if watched is self.pages and event.type() == QEvent.Type.Resize:
            self._fit_filters()
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._show_commits()
                self.commits.setFocus()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.search.clear()
                self.commits.setFocus()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.pages.currentIndex() == PAGE_CHANGES:
            self.pages.setCurrentIndex(PAGE_COMMITS)
            self.commits.setFocus()
            return
        super().keyPressEvent(event)

    def set_code_font(self, size: int, family: str):
        self.changes.set_code_font(size, family)

    # pulls

    def pullable(self, roots=None) -> list[str]:
        roots = self.host.saved_repos() if roots is None else roots
        return [root for root in roots if self.repos.can_pull(root)]

    def primary(self):
        self.pull(self.pullable(self.chosen or None))

    def pull_all(self):
        self.pull(self.pullable())

    def pull(self, roots: list[str]):
        if self.host.engine is None:
            self.status.note("Git not found", "warn")
            return
        if not roots:
            self.status.note("Nothing to pull")
            return
        self._result, self._undo = "", None
        self.repos.pull(roots)
        self._controls()

    def _stop_pulls(self):
        self.repos.cancel_waiting()
        self._controls()

    def _spin(self, frame: int):
        self.list.itemDelegate().frame = frame
        for i in range(self.list.count()):
            row = self.list.item(i).data(ROLE_INFO)
            if isinstance(row, Row) and row.turning:
                self.list.viewport().update(self.list.visualItemRect(self.list.item(i)))

    def _pulled(self, results: list[Pulled]):
        good = [result for result in results if not result.problem]
        bad = [result for result in results if result.problem]
        commits = sum(result.commits for result in good)
        if len(results) == 1:
            name = Path(results[0].root).name
            text = f"{name} not pulled" if bad else f"{name} pulled, {counted(commits, 'commit')}"
            if good and not commits:
                text = f"{name} is up to date"
        else:
            text = f"Pulled {counted(len(good), 'repository')}, {counted(commits, 'commit')}"
            if bad:
                names = ", ".join(Path(result.root).name for result in bad[:3])
                more = f" and {len(bad) - 3} more" if len(bad) > 3 else ""
                text += f", not pulled: {names}{more}"
        if not good:
            tone = "error"
        else:
            tone = "warn" if bad else "ok"
        self._result = text
        self.status.set(text, tone)
        if bad:
            self.status.label.setToolTip(
                "\n".join(f"{Path(result.root).name}: {result.problem}" for result in bad)
            )
            root = bad[0].root
            self.status.offer("arrow-right", "Show", lambda: self.show_repo(root))
        self.host.repos_counted()
        self._controls()

    def show_repo(self, root: str):
        self._select([root], root)
        self.commits.touched = False
        self.pages.setCurrentIndex(PAGE_COMMITS)
        self.list.scrollToItem(self.list.currentItem())
        self._show_commits()
        self._controls()

    # states

    def _progressed(self):
        done, total = self.repos.progress()
        self.status.set_background(f"Checking {done} of {total}" if total else "")
        self.check_button.setEnabled(not total)

    def _settled(self):
        self._arrange()
        self._say_state()

    def _say_state(self):
        """The status bar at rest: a result until something else is chosen, then the sum."""
        if self.repos.pulls_running() or self._result or self._undo is not None:
            return
        if self.status.tone == "error" and self.host.git_missing():
            return
        listed = self.host.saved_repos()
        states = [self.repos.state_of(root) for root in listed if self.host.checks_updates(root)]
        ages = [age for root in listed if (age := self.host.update_age(root)) is not None]
        fine = ("current", "untracked")
        if states and all(s is not None and s.status in fine for s in states):
            text, tone = "Everything up to date", "ok"
        else:
            text, tone = f"Checked {since(max(ages))}" if ages else "Ready", "info"
        if (text, tone) != (self.status.label.text(), self.status.tone):
            self.status.set(text, tone)

    def _controls(self):
        chosen, single = self.chosen, len(self.chosen) == 1
        waiting = self.repos.pulls_running()
        due = self.pullable(chosen or None)
        everything = self.pullable()
        self.folder_button.setVisible(single)
        if single:
            # whether there is something to build is found out in the background
            self.host.builds.look(chosen)
        found = self.repos.look_of(chosen[0]) if single else None
        there = found is None or not found.missing
        self.folder_button.setEnabled(there)
        self.build_button.setVisible(single and self.host.builds.shown(chosen[0]))
        self.options_button.setVisible(bool(chosen))
        others = bool(chosen) and len(everything) > len(due)
        self.all_button.setVisible(others and not waiting)
        self.all_button.setText(f" Pull all  {len(everything)}")
        self.all_button.setToolTip(named("Pull every repository with an update", "apply_all"))
        self.stop_button.setVisible(
            any(self.repos.pulling(r) == "waiting" for r in self.host.saved_repos())
        )
        if waiting:
            text = "Pulling…"
        elif not chosen:
            text = f"Pull all  {len(due)}" if due else "Pull all"
        elif single:
            commits = self.repos.behind(chosen[0]) if due else 0
            text = f"Pull {counted(commits, 'commit')}" if commits else "Pull"
        else:
            text = f"Pull {counted(len(due), 'repository')}" if due else "Pull"
        self.main_button.setText(f" {text}")
        self.main_button.setEnabled(bool(due) and not waiting)
        self.main_button.setToolTip(
            named("Pull", "apply") if due and not waiting else self._why_not(waiting)
        )
        if waiting:
            left = sum(bool(self.repos.pulling(root)) for root in self.host.saved_repos())
            self.status.work("Pulling", counted(left, "repository") + " left" if left > 1 else "")
        elif self.status.working:
            self.status.set("Ready")

    def _solutions_found(self):
        if self.host.shows_repos():
            self._controls()

    def _why_not(self, waiting: bool) -> str:
        if waiting:
            return "A pull is running"
        if len(self.chosen) == 1:
            root = self.chosen[0]
            found = self.repos.look_of(root)
            if found is not None and found.unfinished:
                return f"{found.unfinished} not finished"
            if self.repos.behind(root) and self.repos.ahead(root):
                return "Has to be merged in your Git program"
            state = self.repos.state_of(root)
            if state is None:
                return "Not checked yet"
            if state.status == "failed":
                return "The server was not reached"
        return "Nothing to pull"

    def check_chosen(self):
        """Ask the server now, also for repositories without automatic checks."""
        if self.host.engine is None:
            self.status.note("Git not found", "warn")
            return
        self._result, self._undo = "", None
        roots = self.chosen or filter(self.host.checks_updates, self.host.saved_repos())
        self.repos.refresh(True, roots)

    # changing the list

    def add(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a repository or a folder with several")
        if folder:
            self.add_folders([Path(folder)])

    def add_folders(self, folders: list[Path], otherwise=None):
        """Add every repository in some folders. `otherwise` is for folders without any."""
        if self._finding is not None:
            return
        if self.host.engine is None:
            self.status.set("Git not found", "warn")
            return
        name = folders[0].name or str(folders[0])
        self.status.set_background(f"Looking in {name}" if len(folders) == 1 else "Looking")

        def done(found: list[Path], error):
            self._finding = None
            self.status.set_background("")
            self._result = "added"
            if error is None and not found and otherwise is not None:
                self._result = ""
                otherwise()
                return
            if error is not None or not found:
                problem = "" if error is None else str(error).splitlines()[0]
                self.status.set(f"No repository in {name}", "warn")
                self.status.label.setToolTip(problem or str(folders[0]))
                return
            self._take(found)

        self._finding = self.repos.find(folders, done)

    def _take(self, found: list[Path]):
        """Put repositories on the list, as many as there is room for."""
        known = {path_key(root) for root in self.host.saved_repos()}
        new = [place for place in found if path_key(place) not in known]
        left = self.host.remember_repos(new)
        added = [place for place in new if place not in left]
        if left:
            limit = self.host.store.repository_limit()
            text = f"Limit of {limit} repositories reached, {len(left)} not added"
            self.status.set(text, "warn")
            if limit < MAX_REPOSITORIES:
                self.status.offer("plus", "Raise limit", lambda: self._raise_limit(left))
        elif not added:
            self.status.set("Already in the list" if len(found) == 1 else "All in the list already")
        elif len(added) == 1:
            self.status.set(f"{added[0].name} added", "ok")
        else:
            self.status.set(f"{counted(len(added), 'repository')} added", "ok")
        self.host.repos_changed()
        if len(found) == 1 and not left:
            self.show_repo(
                next(r for r in self.host.saved_repos() if path_key(r) == path_key(found[0]))
            )

    def _raise_limit(self, left: list[Path]):
        self.host.make_room(len(left))
        self._take(left)

    def remove_chosen(self):
        if self.chosen:
            self.remove(self.chosen)

    def remove(self, roots: list[str]):
        """Off the list at once, and back with Undo. The folders are never touched."""
        roots = [root for root in roots if not self.repos.pulling(root)]
        restore = self.host.forget_repos(roots) if roots else None
        if restore is None:
            return

        def undo():
            restore()
            self._undo = None
            self.status.set("Ready")
            self.chosen = list(roots)
            self._select(roots)
            self._show_commits()
            self._controls()

        self._result, self._undo = "", undo
        name = Path(roots[0]).name if len(roots) == 1 else counted(len(roots), "repository")
        self.status.set(f"{name} removed from the list")
        self.status.offer("undo", "Undo", undo)

    def remove_missing(self):
        gone = [
            root
            for root in self.host.saved_repos()
            if (found := self.repos.look_of(root)) is not None and found.missing
        ]
        self.remove(gone)

    def repos_changed(self):
        """The list of repositories is another one."""
        listed = set(self.host.saved_repos())
        self.chosen = [root for root in self.chosen if root in listed]
        if self.host.shows_repos():
            self._arrange_wanted = False
            self._rebuild()
            unknown = [root for root in listed if self.repos.look_of(root) is None]
            self.repos.refresh(roots=unknown)

    def _rebuild(self):
        with QSignalBlocker(self.list):
            self.list.clear()
            self._items = {}
        self._arrange()
        self._show_commits()

    def _fill_list_menu(self, menu: QMenu):
        menu.clear()
        group = QActionGroup(menu)
        for name, text in ORDERS:
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == self._order)
            action.triggered.connect(lambda _=False, name=name: self._sort(name))
            group.addAction(action)
        menu.addSeparator()
        limits = menu.addMenu(icons.icon("gauge"), "Limit")
        limit, used = self.host.store.repository_limit(), len(self.host.saved_repos())
        group = QActionGroup(limits)
        for number in sorted({*LIMITS, limit}):
            action = limits.addAction(counted(number, "repository"))
            action.setCheckable(True)
            action.setChecked(number == limit)
            action.setEnabled(number >= used)
            action.triggered.connect(lambda _=False, n=number: self.host.set_repository_limit(n))
            group.addAction(action)
        missing = menu.addAction(icons.icon("x-circle"), "Remove missing", self.remove_missing)
        looks = [self.repos.look_of(root) for root in self.host.saved_repos()]
        missing.setEnabled(any(found is not None and found.missing for found in looks))

    def _sort(self, order: str):
        self._order = order
        self.host.save_later(lambda: self.host.store.set("repo_order", order))
        self._arrange()

    # one or several repositories

    def open_folder(self):
        if len(self.chosen) == 1:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.chosen[0]))

    def _fill_repo_menu(self, menu: QMenu, roots: list[str]):
        def switch(text: str, tip: str, on: bool, change):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(on)
            action.setToolTip(tip)
            action.triggered.connect(lambda checked: change(roots, checked))

        host = self.host
        menu.setToolTipsVisible(True)
        switch(
            "Check for updates",
            "Look for new commits on the server by itself, here and before a patch is applied",
            all(map(host.checks_updates, roots)),
            host.set_checks_updates,
        )
        switch(
            "Only apply",
            "You commit and push in another program",
            all(map(host.commits_elsewhere, roots)),
            host.set_commits_elsewhere,
        )

    def _show_options(self):
        menu = QMenu(self)
        self._fill_repo_menu(menu, self.chosen)
        menu.addSeparator()
        self._add_remove(menu, self.chosen)
        height = menu.sizeHint().height()
        menu.exec(self.options_button.mapToGlobal(QPoint(0, -height - 2)))
        menu.deleteLater()

    def _add_remove(self, menu: QMenu, roots: list[str]):
        keys = "\tDel"
        action = menu.addAction(
            icons.icon("trash", "error"), f"Remove{keys}", lambda: self.remove(roots)
        )
        action.setToolTip("Take it off this list. The folder stays.")

    def _show_repo_menu(self, point: QPoint):
        item = self.list.itemAt(point)
        row = item.data(ROLE_INFO) if item is not None else None
        if not isinstance(row, Row) or not row.root:
            return
        # a click with the right button on another row has chosen it already
        roots = self.chosen or [row.root]
        menu = QMenu(self)
        due = self.pullable(roots)
        pull = menu.addAction(icons.icon("download"), "Pull", lambda: self.pull(due))
        pull.setEnabled(bool(due))
        menu.addAction(icons.icon("refresh"), "Check now", lambda: self.repos.refresh(True, roots))
        menu.addSeparator()
        if len(roots) == 1:
            path = roots[0]
            menu.addAction(icons.icon("folder"), "Open folder", self.open_folder)
            menu.addAction(
                icons.icon("copy"), "Copy path", lambda: QApplication.clipboard().setText(path)
            )
            menu.addSeparator()
        self._fill_repo_menu(menu, roots)
        menu.addSeparator()
        self._add_remove(menu, roots)
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()


class DropArea(QWidget):
    """The page without repositories. Its border shows that folders can be dropped."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.CODE))
        painter.setPen(QPen(QColor(C.LINE_STRONG), 1, Qt.PenStyle.DashLine))
        painter.drawRect(self.rect().adjusted(16, 16, -17, -17))
