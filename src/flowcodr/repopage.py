"""The view of the repositories: which ones have something new, what it is, and pulling it."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .actionbar import DAYS, ActionBar, Activity, BarButton, Figure
from .buildpage import mode_words
from .buildsetup import Dropdown, small_button
from .commits import WORK, Commit
from .commitview import (
    SHOWN,
    ChangesPage,
    CommitDetail,
    CommitList,
    ago,
    commit_menu,
    with_heads,
)
from .components import (
    ROLE_INFO,
    CountDelegate,
    IconLabel,
    SearchField,
    Splitter,
    StatusBanner,
    fit_chip,
)
from .days import day_begins
from .hints import Hint
from .keys import in_menu, named, page_tip
from .merge import Tallies, Tally, newest, people
from .projects import NONE, Scope
from .repolist import (
    ERROR,
    FAVORITES,
    LOOK,
    NEWS,
    PROBLEMS,
    REST,
    UPDATES,
    Row,
    Section,
    arranged,
    by_name,
    by_project,
    by_state,
    counted,
    finds,
    latest,
    names_of,
    since,
)
from .repomenu import (
    add_places,
    service_of,
    show_folder,
    show_history,
    show_page,
    show_solution,
    show_terminal,
    solution_of,
)
from .repopanel import RepoPanel
from .repos import Pulled, Pushed
from .scopes import add_project_entries, section_entries
from .storage import MAX_REPOSITORIES, path_key
from .theme import C

PAGE_COMMITS, PAGE_CHANGES = range(2)
GROUPS = (("none", "Nothing"), ("status", "Status"), ("project", "Project"))
SORTS = (("state", "Updates first"), ("name", "Name"), ("latest", "Latest commit"))
ORDERS = {"state": by_state, "name": by_name, "latest": latest}
DETAIL_WIDTH = 440
EVERYTHING = ""
GROUP_NAMES = {UPDATES: "Updates", PROBLEMS: "Problems", REST: "No updates"}
# the numbers in the bar: what they count, their color, tooltip and icon
FIGURES = (
    ("updates", "Updates", "signal", "Repositories with new commits on the server", "download"),
    ("unpushed", "Not pushed", "warn", "Repositories with commits that are only here", "upload"),
    ("changed", "Changed", "signal", "Repositories with files that are not committed", "edit"),
    ("problems", "Problems", "error", "Repositories that need you", "alert"),
)
# what a number shows in the list of commits
COUNTED = {
    "updates": lambda commit: commit.incoming,
    "unpushed": lambda commit: commit.outgoing,
    "changed": lambda commit: False,
}


class RepositoriesView(QWidget):
    def __init__(self, host):
        super().__init__(host.stack)
        self.host = host
        self.repos = host.repos
        # none stands for all of them
        self.chosen: list[str] = []
        self._author = ""
        # the number whose repositories are on the list, nothing for all of them
        self._figure = ""
        # commits of others since the last visit, and those the user can mark as seen
        self._fresh: frozenset[str] = frozenset()
        self._unseen: frozenset[str] = frozenset()
        self._today = date.today()
        # what is known of every repository, also of those that are not on screen
        self._facts: dict[str, Row] = {}
        # those that the scope, the numbers and the search leave over
        self._sight: list[str] = []
        self._sections: dict[str, list[str]] = {}
        self._tallies = Tallies()
        # repositories may have another place in the list, but not under the mouse
        self._arrange_wanted = False
        self._divided = False
        self.names: dict[str, str] = {}
        self._result = ""
        self._undo = None
        self._finding = None
        self._more_folders: list[tuple] = []
        # a commit whose files were asked for before they were read
        self._opening: Commit | None = None
        self._push_problems: dict[str, str] = {}
        # a commit that somebody wants to see before it is on the list
        self._wished: tuple[str, str] | None = None
        self._build()
        self.repos.changed.connect(self._changed)
        self.repos.progressed.connect(self._progressed)
        self.repos.settled.connect(self._settled)
        self.repos.pulled.connect(self._pulled)
        self.repos.pushed.connect(self._pushed)
        host.builds.looked.connect(self._solutions_found)
        host.projects.changed.connect(self._projects_changed)
        host.projects.scoped.connect(self._scoped)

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
            lambda *_: self.host.keep_place("commit_width", [self.parts.sizes()[1]])
        )
        self.splitter.addWidget(self.parts)
        self.splitter.setStretchFactor(1, 1)
        self.host.repo_panels.add(self)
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
        side = self.sidebar = RepoPanel(
            self, self.host.repo_panels, "repo", GROUPS, SORTS, "Add repositories", self.add
        )
        side.searched.connect(self._searched)
        side.rearranged.connect(self._rearranged)
        self.panel_header, self.list = side.header, side.list
        self.add_button = side.add_button
        self.list.itemSelectionChanged.connect(self._picked)
        self.list.customContextMenuRequested.connect(self._show_repo_menu)
        self.list.section_menu.connect(self._show_section_menu)
        # Enter or a double click
        self.list.itemActivated.connect(lambda _: self.commits.setFocus())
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
        self.commits = CommitList(self.host.avatars)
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
        self.people.setItemDelegate(CountDelegate(self.people))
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

    def _build_bar(self) -> QWidget:
        """What can be done with the chosen repositories, and how all of them are doing."""
        bar = self.bar = ActionBar()
        self.main_button = BarButton(
            "download", "Pull all", self.primary, main=True, stop=self._stop_pulls
        )
        self.all_button = BarButton("download", "Pull all", self.pull_all)
        self.push_button = BarButton("upload", "Push", self.push)
        self.check_button = BarButton(
            "refresh", "Check", self.check_chosen, Hint("Check for updates", "check")
        )
        bar.add(self.main_button, self.all_button, self.push_button, self.check_button)
        bar.add_divider()
        self.folder_button = BarButton(
            "folder", "Folder", self.open_folder, Hint("Open folder", "reveal")
        )
        one = self._with_one
        self.terminal_button = BarButton(
            "terminal", "Terminal", one(show_terminal, self.host), "Open terminal"
        )
        self.studio_button = BarButton(
            "studio", "Solution", one(show_solution, self.host), "Open in Visual Studio"
        )
        self.web_button = BarButton(
            "external", "Website", one(show_page, self.host), "Open in browser"
        )
        self.build_button = BarButton("hammer", "Build", one(self.build))
        self.history_button = BarButton(
            "history", "History", one(show_history, self.host), "Applied patches"
        )
        self.places = (
            self.folder_button,
            self.terminal_button,
            self.studio_button,
            self.web_button,
            self.build_button,
            self.history_button,
        )
        bar.add(*self.places)
        bar.add_stretch()
        self.activity = Activity()
        self.activity.picked.connect(self._show_day)
        bar.add(self.activity)
        self.figures = {}
        for name, text, tone, tip, icon in FIGURES:
            figure = self.figures[name] = Figure(text, tone, tip, icon)
            figure.clicked.connect(lambda on, name=name: self._filter_list(name if on else ""))
            bar.add(figure)
        bar.spare = [
            self.activity,
            self.terminal_button,
            self.history_button,
            self.web_button,
            self.figures["changed"],
            self.studio_button,
            self.figures["unpushed"],
            self.build_button,
            self.folder_button,
            self.figures["problems"],
        ]
        return bar

    def build(self, root: str):
        """Build it, and show how that goes."""
        self.host.show_builds(root)
        self.host.build_view.build_all([root])

    def _with_one(self, show, *before):
        """A button that needs exactly one repository."""

        def call():
            if len(self.chosen) == 1:
                show(*before, self.chosen[0])

        return call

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
        """The commit has as much to read as the list, and keeps the width the user gave it."""
        saved = self.host.place("commit_width", 1)
        room = self.parts.width() - self.parts.handleWidth()
        wide = saved[0] if saved else max(DETAIL_WIDTH, room * 46 // 100)
        wide = max(self.detail.minimumWidth(), min(wide, room * 70 // 100))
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
        # with nothing to read this round ends at once, and the list is arranged right after it
        with QSignalBlocker(self.repos):
            self.repos.start()
        self._progressed()
        self._arrange()
        self._show_commits()
        if not self.repos.busy():
            self._say_state()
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
        if self._today != date.today():
            # after midnight today is yesterday
            self._show_commits()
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
        pull = running in ("running", "waiting") or self.repos.can_pull(root)
        marks = frozenset(self._marks(found, pull, ahead))
        projects = self.host.projects
        row = Row(
            root,
            name,
            branch=found.branch if found is not None else "",
            marks=marks,
            favorite=projects.is_favorite(root),
            projects=tuple(projects.of(root)),
            when=found.commits[0].when if found is not None and found.commits else 0.0,
        )
        if running:
            words = {
                "running": ("Pulling", "signal"),
                "pushing": ("Pushing", "signal"),
                "waiting": ("Waiting", "dim"),
            }[running]
            group = REST if running == "pushing" else UPDATES
            turning = running != "waiting"
            return replace(row, state=NEWS, words=(words,), turning=turning, group=group)
        if found is None:
            return row
        if found.problem:
            words = "Folder missing" if found.missing else "Not readable"
            return replace(
                row,
                state=ERROR,
                words=((words, "error"),),
                group=PROBLEMS,
                marks=marks | {"problems"},
            )
        words, mark, group = [], "", REST
        if outcome is not None and outcome.problem:
            mark, group = LOOK, PROBLEMS
            words.append(("Not pulled", "warn"))
        elif outcome is not None and outcome.commits:
            words.append((f"{outcome.commits} pulled", "ok"))
        if behind and ahead:
            words += [(f"{behind} behind", "warn"), (f"{ahead} ahead", "warn")]
            mark, group = LOOK, PROBLEMS
        elif behind:
            if not self.repos.can_pull(root):
                words.append((f"{behind} behind", "signal"))
            if group != PROBLEMS:
                mark, group = NEWS, UPDATES
        elif ahead:
            words.append((f"{ahead} not pushed", "warn"))
            mark = LOOK
        elif state is not None and state.status == "failed":
            words.append(("Server not reached", "warn"))
            mark, group = LOOK, PROBLEMS
        if found.conflicts or found.unfinished:
            text = counted(found.conflicts, "conflict") if found.conflicts else ""
            words.insert(0, (text or f"{found.unfinished} not finished", "warn"))
            mark, group = LOOK, PROBLEMS
        elif not found.branch and found.head:
            words.insert(0, ("No branch", "dim"))
        elif not found.upstream and found.head:
            words.append(("Only here", "dim"))
        if found.changed:
            words.append((f"{found.changed} changed", "dim"))
        if len(words) < 2 and found.commits:
            words.append((ago(found.commits[0].when), "dim"))
        pull = behind if self.repos.can_pull(root) else 0
        if group == PROBLEMS:
            marks |= {"problems"}
        return replace(row, state=mark, words=tuple(words), pull=pull, group=group, marks=marks)

    @staticmethod
    def _marks(found, pull: bool, ahead: int) -> set[str]:
        """The numbers above the list that count a repository."""
        marks = {"updates"} if pull else set()
        if ahead:
            marks.add("unpushed")
        if found is not None and found.changed:
            marks.add("changed")
        return marks

    def _all_row(self) -> Row:
        """Everything the list has at the moment."""
        return Row(EVERYTHING, self.host.projects.scope_name())

    def tip(self, row: Row) -> str:
        if not row.root:
            return ""
        found, state = self.repos.look_of(row.root), self.repos.state_of(row.root)
        lines = [row.root]
        if row.projects:
            lines.append(", ".join(project.name for project in row.projects))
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

    def _scope_roots(self) -> list[str]:
        """The repositories of the scope, which the numbers and the big buttons are about."""
        return [root for root in self.host.saved_repos() if self.host.projects.shows(root)]

    def _fact(self, root: str) -> Row:
        key = path_key(root)
        found = self._facts.get(key)
        if found is None:
            found = self._facts[key] = self._row(root)
        return found

    def _parts(self, rows: list[Row]) -> list[tuple[Section, list[Row]]]:
        """The favorites are always at the top."""
        rows = sorted(rows, key=ORDERS[self.sidebar.sort])
        top = []
        if not self.host.projects.scope.favorites:
            top = [(Section(FAVORITES, "Favorites"), [row for row in rows if row.favorite])]
            rows = [row for row in rows if not row.favorite]
        scope = self.host.projects.scope
        if self.sidebar.group == "project" and not scope.single:
            return top + by_project(rows)
        if self.sidebar.group in ("none", "project"):
            return [*top, (Section(REST, "Others"), rows)]
        groups = {name: [row for row in rows if row.group == name] for name in GROUP_NAMES}
        if not (groups[UPDATES] or groups[PROBLEMS]):
            return [*top, (Section(REST, "Others"), rows)]
        return top + [(Section(key, GROUP_NAMES[key]), found) for key, found in groups.items()]

    def _arrange(self, background: bool = False) -> bool:
        """Put the repositories in their order. In the background not while the mouse is over
        them, because then a click would reach another one. Tells whether the commits are those
        of other repositories now."""
        saved = self.host.saved_repos()
        self._arrange_wanted = (
            background and self.list.viewport().underMouse() and self._same_repos()
        )
        self.names = names_of(saved)
        self._facts = {path_key(root): self._row(root) for root in saved}
        self._tallies.keep(set(saved))
        self._show_projects()
        if self._arrange_wanted:
            self._update_rows(False)
            return False
        scope, words = self._scope_roots(), self.sidebar.words
        rows = [self._fact(root) for root in scope]
        if self._figure:
            rows = [row for row in rows if self._figure in row.marks]
        if words:
            rows = [row for row in rows if finds(row, words)]
        sight, self._sight = set(self._sight), [row.root for row in rows]
        parts = self._parts(rows)
        self._sections = {section.key: [r.root for r in found] for section, found in parts if found}
        listed = arranged(parts, self.sidebar.shut(bool(self._figure)))
        # with a number the first row stands for what it counted, also in a single repository
        if len(rows) > 1 or len(listed) > len(rows) or (rows and self._figure):
            listed.insert(0, self._all_row())
        before, current = self.chosen, self.list.currentItem()
        front = current.data(ROLE_INFO).root if current is not None else None
        projects = self.host.projects
        self.list.name_projects(
            self.sidebar.group == "project", projects.scope, bool(projects.all())
        )
        self.list.nothing = self.sidebar.nothing(bool(self._figure))
        if self.list.show_rows(listed) or before != self._selected_roots():
            self._select(before, front)
        self.sidebar.show_number(len(rows), len(saved))
        self.stack.setCurrentIndex(0 if saved else 1)
        self.bar.setVisible(bool(saved))
        self.show_panel()
        self._controls()
        return self.chosen != before or (not self.chosen and sight != set(self._sight))

    def _show_projects(self):
        """The commits have the color of the project too."""
        delegate = self.commits.itemDelegate()
        delegate.names = self.names
        found = self._facts.values() if not self.host.projects.scope.single else ()
        delegate.colors = {row.root: row.projects[0].color for row in found if row.projects}
        self.detail.names = self.names
        self.detail.show_place()

    def _same_repos(self) -> bool:
        return self._facts.keys() == {path_key(root) for root in self.host.saved_repos()}

    def _rows(self) -> list[Row]:
        return self.list.rows()

    def sections(self) -> list[str]:
        return [row.key for row in self.list.listed() if isinstance(row, Section)]

    def _follow(self, others: bool):
        """After the list changed by the hand of the user, everything beside it follows."""
        if others or not self.chosen:
            self.commits.touched = False
            self.pages.setCurrentIndex(PAGE_COMMITS)
            self._show_commits()
        self._controls()
        self._say_state()

    def _searched(self):
        self._follow(self._arrange())

    def _rearranged(self):
        self._follow(self._arrange())

    def _scoped(self):
        """Another part of the repositories, chosen here or in another view."""
        if not self.host.shows_repos():
            return
        self._result, self._undo = "", None
        self._end_figure()
        self._follow(self._arrange())

    def _projects_changed(self):
        if self.host.shows_repos():
            if self._arrange():
                self._show_commits()
            self.commits.viewport().update()
            self._say_state()

    def mouse_left(self):
        if self._arrange_wanted and self._arrange():
            self._show_commits()

    def _select(self, roots: list[str], current: str | None = None):
        """Choose repositories without telling anybody. None stands for all of them."""
        if not self.list.select(roots, current) and self.list.count():
            first = next((row.root for row in self._rows()), None)
            if first is not None:
                self.list.select([first])
        self.chosen = self._selected_roots()

    def _selected_roots(self) -> list[str]:
        roots = self.list.selected_roots()
        return [] if EVERYTHING in roots else roots

    def _update_rows(self, renew: bool = True):
        """New facts in the rows on screen. Their order stays."""
        if renew:
            self._facts = {path_key(r): self._row(r) for r in self.host.saved_repos()}
        for row in self._rows():
            self.list.put(self._fact(row.root) if row.root else self._all_row())

    def _changed(self, root: str):
        """Facts of a repository are new. Only its own row is painted again."""
        if not self.host.shows_repos():
            self.host.repos_counted()
            return
        key = path_key(root)
        if key in self._facts:
            row = self._facts[key] = self._row(root)
            self.list.put(row)
        if key in (map(path_key, self.chosen) if self.chosen else map(path_key, self._sight)):
            self._stale = True
        if not self._later.isActive():
            self._later.start(400 if self.repos.reading() else 60)

    def _catch_up(self):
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

    def _looks(self) -> list:
        looks = (self.repos.look_of(root) for root in self._roots())
        return [look for look in looks if look is not None]

    def _show_commits(self, *_):
        self._stale = False
        self._today = date.today()
        self._typed.stop()
        roots, looks = self._roots(), self._looks()
        tallies = self._tallies.all(looks)
        self._fresh = frozenset().union(*(tally.fresh for tally in tallies))
        self._unseen = frozenset().union(*(tally.unseen for tally in tallies))
        self._fill_people(tallies)
        self._count_new()
        words = self.search.text().casefold().split()
        only_new, author = self.new_button.isChecked(), self._author
        filtered = bool(only_new or author or words)
        single = len(roots) == 1
        look = self.repos.look_of(roots[0]) if single else None
        counted_only = "" if self.chosen else self._figure
        counts = COUNTED.get(counted_only)

        def wanted(commit: Commit) -> bool:
            return (
                (not only_new or commit.new)
                and (not author or commit.author == author)
                and (not words or commit.matches(words))
                and (counts is None or counts(commit))
            )

        if single and look is not None:
            # in the order of Git
            chosen = [c for c in look.commits if wanted(c)] if filtered or counts else look.commits
            shown, number = list(chosen[:SHOWN]), len(chosen)
        else:
            shown, number = newest(tallies, wanted if filtered or counts else None, SHOWN)
        older = roots[0] if look is not None and look.more else ""
        if only_new or counted_only:
            older = ""
        work = ()
        if not filtered and (single or counted_only == "changed"):
            work = [own for found in looks if (own := found.work) is not None]
        self._show_activity(tallies, looks)
        self.commits.itemDelegate().pages = {found.root: found.server for found in looks}
        rows = with_heads(shown, single, older, work, self._today)
        self.commits.show_rows(rows, not single)
        if not rows:
            self._say_nothing(filtered, single)
        self.commit_stack.setCurrentIndex(0 if rows else 1)
        self._fit_filters()
        self.search.set_note(f"{number:,}" if words else "")
        self._show_problem()
        self._show_wished()

    def _count_new(self):
        """A commit is not new any more once it was looked at. While only the new ones are listed
        they all count, so the list does not end under the mouse."""
        only = self.new_button.isChecked()
        read = frozenset() if only else self.commits.itemDelegate().read
        fresh = len(self._fresh - read)
        self.new_button.setText(f"New {fresh:,}")
        fit_chip(self.new_button)
        if not fresh and only:
            with QSignalBlocker(self.new_button):
                self.new_button.setChecked(False)
        self.new_button.setVisible(bool(fresh))
        self.seen_button.setVisible(bool(self._unseen - read))

    def _show_activity(self, tallies: list[Tally], looks: list):
        """The commits of each of the last days, before any filter."""
        first = self._today - timedelta(days=DAYS - 1)
        begins = tuple(day_begins(first + timedelta(days=i)) for i in range(DAYS))
        counts = [sum(day) for day in zip(*(t.days(begins) for t in tallies), strict=True)]
        ends = [f.commits[-1].when for f in looks if f.more and f.commits]
        since = datetime.fromtimestamp(max(ends)).date() if ends else None
        self.activity.show_days(counts or [0] * DAYS, self._today, since)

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
        roots = self._roots()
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

    def _fill_people(self, tallies: list[Tally]):
        count = people(tallies)
        names = sorted(count, key=lambda name: (-count[name], name.casefold()))
        entries = [("All", "", sum(count.values())), *((name, name, count[name]) for name in names)]
        box = self.people
        known = [
            (box.itemText(i), box.itemData(i), box.itemData(i, ROLE_INFO))
            for i in range(box.count())
        ]
        if entries != known:
            box.clear()
            for at, (text, name, number) in enumerate(entries):
                box.addItem(text, name)
                box.setItemData(at, number, ROLE_INFO)
            # the list may be wider than the field, so a name has room beside its number
            box.view().setMinimumWidth(min(320, max(180, box.view().sizeHintForColumn(0) + 26)))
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
            elif self.repos.ahead(root) and path_key(root) in self._push_problems:
                text = self._push_problems[path_key(root)]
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
        read = self.commits.itemDelegate().read
        if commit is not None and commit.new and self.commits.touched and commit.oid not in read:
            read.add(commit.oid)
            self._count_new()
            self._fit_filters()
        if before is None or commit == before:
            return
        if commit is None or (commit.root, commit.oid) != (before.root, before.oid):
            self.changes.clear()
            self.pages.setTabEnabled(PAGE_CHANGES, False)

    def _file_picked(self, index: int, chosen: bool):
        """Both versions beside each other. The arrow keys only change what is on screen."""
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
        at = max(0, self.detail.current_file())
        self.detail.choose_file(at)
        self._file_picked(at, True)
        self.changes.diff.setFocus()

    def _commit_read(self):
        wanted, self._opening = self._opening, None
        if wanted is not None and wanted == self.detail.commit:
            self._open_changes()
        elif self.changes.commit is not None and self.changes.commit.oid == WORK:
            # the files changed while one of them is on screen
            self._follow_file(self.changes.file.path)

    def _follow_file(self, path: str):
        files = self.detail.details.files
        at = next((i for i, file in enumerate(files) if file.path == path), None)
        if at is None:
            self.pages.setCurrentIndex(PAGE_COMMITS)
            self.changes.clear()
            self.pages.setTabEnabled(PAGE_CHANGES, False)
            return
        with QSignalBlocker(self.detail):
            self.detail.choose_file(at)
        self.changes.show_file(self.detail.commit, files[at])

    def _older(self, root: str):
        self.repos.look_back(root)
        self.status.note("Reading older commits")

    def _show_commit_menu(self, point: QPoint):
        commit = self.commits.indexAt(point).data(ROLE_INFO)
        if isinstance(commit, Commit):
            place = self.commits.viewport().mapToGlobal(point)
            commit_menu(self, commit, self.detail.details, place)

    def _mark_seen(self):
        self.repos.mark_seen(self._roots())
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
        self.detail.set_code_font(size, family)

    # pulls

    def pullable(self, roots=None) -> list[str]:
        """Those with something to pull, of the scope if nothing else is said."""
        roots = self._scope_roots() if roots is None else roots
        return [root for root in roots if self.repos.can_pull(root)]

    def row_button(self, root: str):
        self.pull([root])

    def primary(self):
        self.pull(self.pullable(self._roots()))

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

    def push(self):
        """The chosen repositories, each after its secret check."""
        roots = [root for root in self.chosen if self.repos.can_push(root)]
        if self.host.engine is None or not roots:
            self.status.note("Nothing to push" if self.host.engine else "Git not found")
            return
        self._result, self._undo = "", None
        self.repos.push(roots)
        self._controls()

    def _pushed(self, result: Pushed):
        name = Path(result.root).name
        if result.cancelled:
            text, tone = f"{name} not pushed", "info"
        elif result.problem:
            text, tone = f"{name} not pushed", "error"
        else:
            text, tone = f"{name} pushed, {counted(result.commits, 'commit')}", "ok"
        self._controls()
        self._result = text
        self.status.set(text, tone)
        if result.problem:
            self.status.label.setToolTip(result.problem)
            self._push_problems[path_key(result.root)] = result.problem
        else:
            self._push_problems.pop(path_key(result.root), None)
        self._show_problem()

    def _stop_pulls(self):
        self.repos.cancel_waiting()
        self._controls()

    def _spin(self, frame: int):
        self.list.turn(frame)
        for button in (self.main_button, self.push_button):
            if button.working:
                button.turn(frame)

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
        """Bring one repository on screen, whatever hides it."""
        self.host.projects.reveal(root)
        self.sidebar.search.clear()
        self._end_figure()
        self.chosen = [root]
        self._arrange()
        key = next((key for key, found in self._sections.items() if root in found), "")
        self.sidebar.open_section(key)
        self._select([root], root)
        self.commits.touched = False
        self.pages.setCurrentIndex(PAGE_COMMITS)
        self.list.scrollToItem(self.list.currentItem())
        self._show_commits()
        self._controls()

    def show_commit(self, root: str, oid: str):
        """A commit of this repository, as soon as it is on the list."""
        self._wished = root, oid
        self._show_wished()

    def _show_wished(self):
        if self._wished is None or self.chosen != [self._wished[0]]:
            return
        if self.commits.show_commit(self._wished[1]):
            self._wished = None

    # states

    def _progressed(self):
        done, total = self.repos.progress()
        self.status.set_background(f"Checking {done} of {total}" if total else "")
        self.check_button.setEnabled(not total)

    def _settled(self):
        if self._arrange(True):
            self._show_commits()
        self._say_state()

    def _say_state(self):
        """The status bar at rest: a result until something else is chosen, then the sum."""
        if self.repos.pulls_running() or self._result or self._undo is not None:
            return
        if self.status.tone == "error" and self.host.git_missing():
            return
        listed = self._scope_roots()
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
        due = self.pullable(self._roots())
        everything = self.pullable()
        if single:
            # whether there is something to build is found out in the background
            self.host.builds.look(chosen)
        found = self.repos.look_of(chosen[0]) if single else None
        there = found is None or not found.missing
        bar, show = self.bar, self.bar.show_part
        for button in self.places:
            show(button, single)
            button.setEnabled(there)
        show(self.studio_button, single and solution_of(self.host, chosen[0]) is not None)
        show(self.build_button, single and self.host.builds.shown(chosen[0]))
        if single:
            words = mode_words(self.host.builds.plan(chosen[0]).modes)
            self.build_button.setToolTip(named(f"Build {words}".strip(), "build"))
        page = found.page if found is not None else ""
        show(self.web_button, bool(page))
        self.web_button.say(service_of(page) or "Website")
        # the other ones, while something was chosen
        show(self.all_button, bool(chosen))
        others = len(everything) if len(everything) > len(due) or not due else 0
        self.all_button.say("Pull all", others)
        self.all_button.setEnabled(bool(others) and not waiting)
        self.all_button.setToolTip(named("Pull every repository with an update", "apply_all"))
        count = self.repos.behind(chosen[0]) if single and due else len(due)
        # those that did not begin yet can still be left out
        stops = self.repos.doing("waiting") > 0
        self.main_button.offer_stop(stops)
        self.main_button.say("Stop" if stops else "Pull" if chosen else "Pull all", count)
        self.main_button.set_working(self.repos.doing("running", "waiting") > 0)
        self.main_button.setEnabled(stops or (bool(due) and not waiting))
        noun = "commit" if single else "repository"
        self.main_button.setToolTip(
            "Leave out the repositories that wait"
            if stops
            else named(f"Pull {counted(count, noun)}", "apply")
            if due and not waiting
            else self._why_not(waiting)
        )
        ready = [root for root in chosen if self.repos.can_push(root)]
        self.push_button.say("Push", sum(map(self.repos.ahead, ready)))
        self.push_button.set_working(self.repos.doing("pushing") > 0)
        self.push_button.setEnabled(bool(ready) and not waiting)
        self.push_button.setToolTip(self._push_tip(ready))
        self._count_figures()
        bar.fit()
        if waiting:
            pushing = self.repos.doing("pushing")
            left = self.repos.doing("running", "waiting")
            word = "Pushing" if pushing and not left else "Pulling"
            total = left or pushing
            self.status.work(word, counted(total, "repository") + " left" if total > 1 else "")
        elif self.status.working:
            self.status.set("Ready")

    def _push_tip(self, ready: list[str]) -> str:
        if ready:
            return f"Push {counted(sum(map(self.repos.ahead, ready)), 'commit')}"
        if not self.chosen:
            return "Choose a repository to push"
        if len(self.chosen) == 1:
            root = self.chosen[0]
            found = self.repos.look_of(root)
            if found is not None and found.branch and not found.upstream:
                return "The branch is not on a server yet"
            if self.repos.ahead(root) and self.repos.behind(root):
                return "Has to be merged in your Git program"
        return "Nothing to push"

    # the numbers

    def _count_figures(self):
        rows = [self._fact(root) for root in self._scope_roots()]
        for name, figure in self.figures.items():
            figure.show_number(sum(name in row.marks for row in rows))
        if self._figure and not self.figures[self._figure].number:
            # the last one is done
            self._filter_list("")

    def _filter_list(self, name: str):
        """Only the repositories a number stands for, and what it counted in them."""
        self._figure = name
        for key, figure in self.figures.items():
            figure.setChecked(key == name)
            figure.setEnabled(bool(figure.number) or key == name)
        self._result, self._undo = "", None
        self.chosen = []
        self._arrange()
        self._follow(True)

    def _end_figure(self):
        """The whole list again, for something else that is shown now."""
        if self._figure:
            self._figure = ""
            for figure in self.figures.values():
                figure.setChecked(False)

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

    def _roots(self) -> list[str]:
        """The chosen repositories, or all of them that are in sight."""
        return self.chosen or self._sight

    def _show_day(self, day: date):
        if not self.commits.show_day(day):
            self.status.note("Not in this list")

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
        self._push_problems.clear()
        roots = self.chosen or filter(self.host.checks_updates, self._scope_roots())
        self.repos.refresh(True, roots)

    # changing the list

    def add(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a repository or a folder with several")
        if folder:
            self.add_folders([Path(folder)])

    def add_folders(self, folders: list[Path], otherwise=None):
        """Add every repository in some folders. `otherwise` is for folders without any."""
        if self._finding is not None:
            # dropped while the folder before it is still searched
            self._more_folders.append((folders, otherwise))
            return
        if self.host.engine is None:
            self.status.set("Git not found", "warn")
            return
        name = folders[0].name or str(folders[0])
        self.status.set_background(f"Looking in {name}" if len(folders) == 1 else "Looking")

        def done(found: list[Path], error):
            self._finding = None
            self.status.set_background("")
            if self._more_folders:
                QTimer.singleShot(0, self, lambda: self.add_folders(*self._more_folders.pop(0)))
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
        if left is None:
            return
        added = [place for place in new if place not in left]
        self._put_in_project(added)
        for place in added:
            # a filter does not hide what was just added
            self.host.projects.reveal(place)
        if left:
            text = f"Limit of {MAX_REPOSITORIES:,} repositories reached, {len(left)} not added"
            self.status.set(text, "warn")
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

    def _put_in_project(self, added: list[Path]):
        """What is added while the list shows one project belongs to it."""
        chosen = self.host.projects.scope.projects
        if added and len(chosen) == 1 and NONE not in chosen:
            self.host.projects.assign(next(iter(chosen)), list(map(str, added)), True)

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
            self._arrange()
            self._show_commits()
            self._controls()

        name = Path(roots[0]).name if len(roots) == 1 else counted(len(roots), "repository")
        self._show_undo(f"{name} removed from the list", undo)

    def _show_undo(self, text: str, undo):
        self._result, self._undo = "", undo
        self.status.set(text)
        self.status.offer("undo", "Undo", undo)

    def offer_undo(self, text: str, undo):
        """For what was done with a project."""

        def back():
            self._undo = None
            self.status.set("Ready")
            undo()

        self._show_undo(text, back)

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
            self._rebuild()
            unknown = [root for root in listed if self.repos.look_of(root) is None]
            self.repos.refresh(roots=unknown)

    def _rebuild(self):
        self._arrange()
        self._show_commits()

    def fill_list_menu(self, menu: QMenu):
        missing = menu.addAction(icons.icon("x-circle"), "Remove missing", self.remove_missing)
        looks = [self.repos.look_of(root) for root in self.host.saved_repos()]
        missing.setEnabled(any(found is not None and found.missing for found in looks))

    # one or several repositories

    def open_folder(self):
        if len(self.chosen) == 1:
            show_folder(self.chosen[0])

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
        if host.notifier.wishes.on:
            switch(
                "Mute notifications",
                "Nothing is shown about what happens here",
                all(map(host.notifier.is_muted, roots)),
                host.notifier.mute,
            )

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
        ready = [root for root in roots if self.repos.can_push(root)]
        push = menu.addAction(icons.icon("upload"), "Push", self.push)
        push.setEnabled(bool(ready) and not self.repos.pulls_running())
        menu.addAction(icons.icon("refresh"), "Check now", lambda: self.repos.refresh(True, roots))
        menu.addSeparator()
        if len(roots) == 1:
            if self.host.builds.shown(roots[0]):
                show = self.host.show_builds
                add = menu.addAction
                add(icons.icon("hammer"), in_menu("Build", "build"), lambda: self.build(roots[0]))
                add(icons.icon("arrow-right"), "Show in Builds", lambda: show(roots[0]))
                menu.addSeparator()
            add_places(menu, self.host, roots[0])
            menu.addSeparator()
        add_project_entries(menu, self.host, roots)
        menu.addSeparator()
        self._fill_repo_menu(menu, roots)
        menu.addSeparator()
        self._add_remove(menu, roots)
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _show_section_menu(self, key: str, spot: QPoint):
        """What can be done with all repositories of a section."""
        roots = self._sections.get(key, [])
        menu, due = QMenu(self), self.pullable(roots)
        text = f"Pull {counted(len(due), 'repository')}" if due else "Pull all"
        pull = menu.addAction(icons.icon("download"), text, lambda: self.pull(due))
        pull.setEnabled(bool(due) and not self.repos.pulls_running())
        menu.addAction(icons.icon("refresh"), "Check now", lambda: self.repos.refresh(True, roots))
        menu.addAction(icons.icon("check"), "Choose all", lambda: self._choose_section(key))
        section_entries(menu, self.host, key)
        menu.exec(spot)
        menu.deleteLater()

    def _choose_section(self, key: str):
        self.sidebar.open_section(key)
        self.chosen = []
        self._select(self._sections.get(key, []))
        self._follow(True)


class DropArea(QWidget):
    """The page without repositories. Its border shows that folders can be dropped."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.CODE))
        painter.setPen(QPen(QColor(C.LINE_STRONG), 1, Qt.PenStyle.DashLine))
        painter.drawRect(self.rect().adjusted(16, 16, -17, -17))
