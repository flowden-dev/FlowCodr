"""The main window: a tab per patch, shared settings, batch apply and commit."""

from __future__ import annotations

import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from functools import partial
from itertools import count
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSignalBlocker, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons, keyboard, rules, schedule, study, words
from .avatars import Avatars
from .batchview import BatchView
from .buildmodel import Report
from .buildpage import PAGE_INVESTIGATOR, BuildView, state_words
from .builds import Builds, Ticket
from .components import DropOverlay, EmptyState, Notice, ToolButton, linked_options
from .engine import AlreadyUndone, Engine, read_recovery
from .exchange import Places
from .git import Git, GitError
from .hints import Hint, hint, refresh_hints
from .history import HistoryView
from .integration import (
    install_menu,
    installed_kinds,
    menu_state,
    normalize_kinds,
    prune_installations,
    uninstall_menu,
    update_menu,
)
from .investigator import Investigation
from .jobs import Job, Writer
from .keys import KEYS, in_menu, named, sequences
from .moved import Moves
from .news import Wishes
from .notes import Notes
from .notifications import SETTING as NOTIFICATIONS
from .notifications import Notifier
from .patch import Patch, PatchError
from .projects import Projects
from .protection import Protection
from .repopage import RepositoriesView
from .repos import Pull, Repos
from .review import (
    TAB_BUILD,
    TAB_COMMIT,
    TAB_COMPARE,
    TAB_LOG,
    TAB_NOTES,
    TAB_SOURCE,
    ReviewTab,
)
from .runs import Programs
from .schedule import same_root
from .selfupdate import SelfUpdate
from .sidepanel import SidePanels
from .sources import Expanded, Source, expand, is_patch_name, natural_key
from .storage import (
    MAX_REPOSITORIES,
    HistoryEntry,
    Store,
    path_key,
)
from .theme import FONT_SIZES, RESOURCES, code_family
from .triage import Order
from .updates import UpdateState
from .updates import check as check_updates

__all__ = [
    "KEYS",
    "MAX_TABS",
    "MainWindow",
    "TAB_COMMIT",
    "TAB_COMPARE",
    "TAB_LOG",
    "TAB_NOTES",
    "TAB_SOURCE",
    "natural_key",
]

MAX_TABS = 30
APP_NAME = "FlowCodr"

READY = "Ready"
STILL_WORKING = "Writing in progress, closing not possible yet"
WATCH_INTERVAL = 1500
UPDATE_MEMORY = 30.0
UPDATE_RECHECK = 120.0
OPTIONS = (
    ("confirm_when_reviewed", "Confirm review after viewing all changes", False),
    ("commit_after_apply", "Commit after apply", False),
    ("push_after_commit", "Push after commit", False),
    ("close_after_apply", "Close the tab when done", False),
)
# milliseconds for the mouse, the keyboard and the first patch between two new tabs
OPEN_PAUSE = 10
# patches of Patch all that run at the same time
BATCH_LANES = 8
RAIL_WIDTH = 48
# only in the settings
MORE_OPTIONS = (
    ("use_reports", True),
    ("stay_for_notes", True),
    ("close_after_all", True),
    ("use_changed_files", True),
    ("check_secrets", True),
    ("check_words", True),
    ("profile_pictures", True),
)
IGNORED_SECRETS = 2000


@dataclass
class HistoryNote:
    """A line of the history. Its number is known once it is saved."""

    id: int = 0


def short_name(name: str) -> str:
    stem = Path(name).stem
    return stem if stem and is_patch_name(name) else name


class PatchTabs(QTabBar):
    """The open patches. The name of the overview is never cut."""

    def minimumTabSizeHint(self, index: int):
        if isinstance(self.tabData(index), BatchView):
            return self.tabSizeHint(index)
        return super().minimumTabSizeHint(index)


class MainWindow(QMainWindow):
    KEYS = KEYS

    def __init__(self, store: Store, initial: str | list[str] | None = None):
        super().__init__()
        self.store = store
        self.engine: Engine | None = None
        self.git_version = ""
        self._result = "", "", "ok"
        self._git_searched = False
        self.writer = Writer(self)
        self._job: Job | None = None
        self._job_vital = False
        self._retired: dict[Job, tuple[str, str]] = {}
        self._known_states: dict[str, dict[str, tuple[str, int]]] = {}
        self._loader: Job | None = None
        self._loads: deque[str] = deque()
        self._batch: dict | None = None
        # the page of Patch all, in a tab of its own
        self.overview: BatchView | None = None
        # another program was in front, so files may have changed
        self._was_away = True
        self.raw_markdown = False
        self.find_in_all = store.get("find_in_all", False) is True
        self.annotation_format = store.get("annotation_format", "")
        self._closing_done = False
        # the view that was in front when the first patch came, to go back to after the last one
        self._before = ""
        self._options = {key: store.get(key, default) is True for key, _, default in OPTIONS}
        self._options |= {key: store.get(key, default) is True for key, default in MORE_OPTIONS}
        self.ignored_secrets = self._read_ignored()
        self.private_words = words.load(self.store.get("private_words"))
        self.own_rules = rules.load(self.store.get("own_rules"))
        self.review_order = Order.load(self.store.get("review_order"))
        self.moved_code = Moves.load(self.store.get("moved_code"))
        self._places = places if isinstance(places := store.get("places", {}), dict) else {}
        self._elsewhere = self._read_paths("commit_elsewhere")
        self._unchecked = self._read_paths("skip_update_check")
        self._update_states: dict[str, tuple[UpdateState, float]] = {}
        self._update_jobs: dict[str, Job] = {}
        self._tickets = count(1)
        self.asking = False
        self._close_warned = False
        self._waived: dict[tuple[str, str], str] = {}
        self.projects = Projects(self)
        self.builds = Builds(self)
        self.programs = Programs(self)
        self.programs.launcher.changed.connect(self._program_changed)
        self.programs.changed.connect(self._programs_changed)
        self.programs.crashed.connect(self._program_crashed)
        # of the button for the builds, when one runs or failed
        self._build_tone = ""
        self.repos = Repos(self)
        self._counting = QTimer(self)
        self._counting.setSingleShot(True)
        self._counting.setInterval(60)
        self._counting.timeout.connect(self._count_repos)
        self.avatars = Avatars(store.folder / "people", self)
        self.avatars.switch(self._options["profile_pictures"])
        # the program ends, also when closing the window usually leaves it running
        self._leaving = False
        self.notifier = Notifier(self)
        self.updater = SelfUpdate(self)
        # every view has its own side panel, only the history has none
        self.panels = SidePanels(self)
        self.build_panels = SidePanels(self, "build_panel")
        self.repo_panels = SidePanels(self, "repo_panel")
        for panels in (self.panels, self.build_panels, self.repo_panels):
            panels.changed.connect(self._panel_changed)
        KEYS.use(store.get("hotkeys", {}), keyboard.detect())
        QGuiApplication.inputMethod().localeChanged.connect(self._keyboard_changed)
        # the last patch is through and only a build keeps the window open
        self._close_when_built = False
        self.setWindowTitle(APP_NAME)
        icon = QIcon(str(RESOURCES / "app.ico"))
        icon.addFile(str(RESOURCES / "app.svg"))
        self.setWindowIcon(icon)
        self.resize(1440, 900)
        self.setMinimumSize(980, 640)
        self.setAcceptDrops(True)
        self._build()
        self._apply_code_font()
        geometry = self.store.get("geometry")
        if isinstance(geometry, str):
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        self._update_chrome()
        self._watch = QTimer(self)
        self._watch.setInterval(WATCH_INTERVAL)
        self._watch.timeout.connect(self._look_outside)
        self._watch.start()
        QApplication.instance().applicationStateChanged.connect(self._application_state)
        # Windows shuts down, so nothing stays behind
        QApplication.instance().commitDataRequest.connect(self._session_ends)
        QTimer.singleShot(0, lambda: self._initialize(initial))

    # construction

    def _build(self):
        self.options_menu = QMenu(self)
        self._through_action = QAction(
            icons.icon("upload", "signal"), "Apply, commit and push", self
        )
        self._through_action.triggered.connect(self._on_tab("go_through"))
        self.options_menu.addAction(self._through_action)
        self.options_menu.addSeparator()
        self._option_actions = {}
        for key, label, _ in OPTIONS:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(self._options[key])
            action.toggled.connect(lambda checked, key=key: self.set_option(key, checked))
            self.options_menu.addAction(action)
            self._option_actions[key] = action
        self.options_menu.addSeparator()
        self._updates_action = QAction("Check for updates before applying", self)
        self._updates_action.setCheckable(True)
        self._updates_action.triggered.connect(self._toggle_updates)
        self.options_menu.addAction(self._updates_action)
        self._elsewhere_action = QAction("Only apply, no commit and push", self)
        self._elsewhere_action.setCheckable(True)
        self._elsewhere_action.triggered.connect(self._toggle_elsewhere)
        self.options_menu.addAction(self._elsewhere_action)
        self.options_menu.aboutToShow.connect(self._update_repo_actions)
        self.options_menu.addSeparator()
        more = self.options_menu.addAction(icons.icon("gears"), "Settings")
        more.triggered.connect(lambda: self.settings("Commit"))
        root = QWidget()
        self.setCentralWidget(root)
        columns = QHBoxLayout(root)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        columns.addWidget(self._build_rail())
        layout = QVBoxLayout()
        layout.setSpacing(0)
        columns.addLayout(layout, 1)
        layout.addWidget(self._build_header())
        self.stack = QStackedWidget()
        self.empty = EmptyState()
        self.empty.open_requested.connect(self.open_dialog)
        self.empty.folder_requested.connect(self.open_folder_dialog)
        self.stack.addWidget(self.empty)
        layout.addWidget(self.stack, 1)
        self.build_view = BuildView(self)
        self.build_view.add_requested.connect(self.add_repo)
        self.projects.changed.connect(self._projects_changed)
        self.stack.addWidget(self.build_view)
        # made when they are wanted
        self.history_view: HistoryView | None = None
        self.repo_view: RepositoriesView | None = None
        self.builds.changed.connect(self._builds_changed)
        self.builds.progressed.connect(self._build_progressed)
        self.builds.looked.connect(self._solutions_found)
        self.overlay = DropOverlay(root)
        self.notice = Notice(root)
        # otherwise the first button of the header gets it
        root.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        root.setFocus()
        self._build_actions()

    def _build_header(self):
        header = QWidget()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 8, 0)
        row.setSpacing(8)
        self.tab_bar = PatchTabs()
        self.tab_bar.setObjectName("patches")
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tab_bar.setIconSize(QSize(14, 14))
        self.tab_bar.setDrawBase(False)
        self.tab_bar.currentChanged.connect(self._current_changed)
        self.tab_bar.tabBarClicked.connect(self._tab_clicked)
        self.tab_bar.tabCloseRequested.connect(self._close_requested)
        row.addWidget(self.tab_bar, 1, Qt.AlignmentFlag.AlignBottom)
        self.patch_all_button = QPushButton(icons.icon("bolt", "ink", None), " Patch all")
        self.patch_all_button.setObjectName("patchAll")
        self.patch_all_button.clicked.connect(self.patch_all)
        self.commit_all_button = QPushButton(icons.icon("commit", "signal"), " Commit all")
        self.commit_all_button.setObjectName("batch")
        self.commit_all_button.clicked.connect(self.commit_all)
        self.push_all_button = QPushButton(icons.icon("upload", "signal"), " Push all")
        self.push_all_button.setObjectName("batch")
        self.push_all_button.clicked.connect(self.push_all)
        row.addWidget(self.patch_all_button)
        row.addWidget(self.commit_all_button)
        row.addWidget(self.push_all_button)
        header.setFixedHeight(40)
        self.header = header
        return header

    def _build_rail(self):
        """The menu, the code tools of the patch in front and the history."""
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(RAIL_WIDTH)
        column = QVBoxLayout(rail)
        column.setContentsMargins(8, 4, 7, 8)
        column.setSpacing(4)
        self.menu_button = ToolButton("menu", "Menu")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.rail_tools = QStackedWidget()
        self.rail_tools.addWidget(QWidget())
        self.repos_button = ToolButton("repo", Hint("Repositories", "repositories"), "dim")
        self.repos_button.clicked.connect(self.show_repos)
        self.patches_button = ToolButton("patch", Hint("Patches", "patches"), "dim")
        self.patches_button.clicked.connect(self.show_patches)
        self.build_button = ToolButton("hammer", Hint("Builds", "builds"), "dim")
        self.build_button.clicked.connect(lambda: self.show_builds())
        self.history_button = ToolButton("history", Hint("History", "history"), "dim")
        self.history_button.clicked.connect(self.show_history)
        # one of them is always pressed, and pressing it again changes nothing
        self.modes = QButtonGroup(self)
        buttons = self.repos_button, self.patches_button, self.build_button, self.history_button
        for button in buttons:
            button.setCheckable(True)
            button.toggled.connect(self._tint_modes)
            self.modes.addButton(button)
        self.patches_button.setChecked(True)
        self.panel_button = ToolButton("panel-left", Hint("Hide side panel", "panel"))
        self.panel_button.clicked.connect(self.toggle_panel)
        self.panel_button.hide()
        self.settings_button = ToolButton("gears", Hint("Settings", "settings"), "dim")
        self.settings_button.setIconSize(QSize(20, 20))
        self.settings_button.clicked.connect(lambda: self.settings())
        self.rail_buttons = (
            self.menu_button,
            self.panel_button,
            self.repos_button,
            self.patches_button,
            self.build_button,
            self.history_button,
            self.settings_button,
        )
        column.addWidget(self.menu_button)
        column.addSpacing(12)
        column.addWidget(self.panel_button)
        column.addSpacing(8)
        column.addWidget(self.rail_tools, 1)
        column.addWidget(self.repos_button)
        column.addWidget(self.patches_button)
        column.addWidget(self.build_button)
        column.addWidget(self.history_button)
        column.addSpacing(8)
        column.addWidget(self.settings_button)
        return rail

    def _tint_modes(self, *_):
        """The icon of the view on screen has the accent. A build that failed or runs shows
        that on its own button."""
        for button, name in (
            (self.repos_button, "repo"),
            (self.patches_button, "patch"),
            (self.build_button, "hammer"),
            (self.history_button, "history"),
        ):
            tone = "signal" if button.isChecked() else "dim"
            if button is self.build_button:
                tone = self._build_tone or tone
            button.setIcon(icons.icon(name, tone))

    def _panel_changed(self):
        """The button shows what a click does, on the side where the panel is."""
        panels = self.front_panels()
        self.panel_button.setVisible(panels is not None)
        if panels is None:
            return
        layout = panels.layout
        self.panel_button.setIcon(
            icons.icon("panel-float" if layout.floating else f"panel-{layout.side}")
        )
        name = f"{'Show' if layout.hidden else 'Hide'} side panel"
        hint(self.panel_button, Hint(name, "panel"))

    def front_panels(self) -> SidePanels | None:
        """The side panel of the view on screen, if it has one."""
        found = self.panels
        if self.shows_builds():
            found = self.build_panels
        elif self.shows_repos():
            found = self.repo_panels
        return found if found.front is not None else None

    def toggle_panel(self):
        panels = self.front_panels()
        if panels is not None:
            panels.toggle()

    def reset_layout(self):
        """The side panels and the small windows as in a new installation."""
        self._places = {}
        self.save_later(lambda: self.store.set("places", {}))
        self.panels.reset()
        self.build_panels.reset()
        self.repo_panels.reset()
        for view in (self.history_view, self.repo_view):
            if view is not None:
                view.divide()
        for tab in self.tabs():
            for page in tab.tools.inspectors.pages:
                page.divide()

    def _action(self, menu, label, name, slot, icon_name=None, number: int = 0):
        """`name` is the action in keys.py whose hotkey starts this."""
        action = QAction(label, self)
        if name:
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            self._hotkeys.append((action, name, number))
        if icon_name:
            action.setIcon(icons.icon(icon_name))
        action.triggered.connect(slot)
        self.addAction(action)
        if menu is not None:
            menu.addAction(action)
        return action

    def _on_tab(self, name, *args):
        def call():
            tab = self.shown_tab()
            if tab is not None:
                getattr(tab, name)(*args)

        return call

    def _on_tools(self, name):
        def call():
            tab = self.shown_tab()
            if tab is not None:
                getattr(tab.tools, name)()

        return call

    def _ask_code(self, what: str, other: bool = False):
        tab = self.shown_tab()
        if tab is not None:
            tab.tools.ask(what, other)

    def _build_actions(self):
        """The menu holds what has no button of its own. Everything else is a hotkey only."""
        menu = QMenu(self)
        add = self._action
        self._hotkeys: list[tuple[QAction, str, int]] = []
        add(menu, "Open patches or ZIP…", "open", self.open_dialog, "folder-open")
        add(menu, "Open folder…", "open_folder", self.open_folder_dialog, "folder")
        menu.addSeparator()
        add(menu, "Apply all reviewed patches", None, self.apply_all, "layers")
        report = add(
            menu,
            "Copy a problem for Claude",
            "agent",
            self.copy_for_agent,
            "robot",
        )

        def opened():
            # the status bar has the button while a patch does not fit
            tab = self.shown_tab()
            report.setVisible(bool(tab and tab.target() and not tab.status.action.isVisible()))

        menu.aboutToShow.connect(opened)
        # a hidden action would lose its hotkey
        menu.aboutToHide.connect(lambda: report.setVisible(True))
        menu.addSeparator()
        add(menu, "Reset layout", None, self.reset_layout, "layout")
        add(None, "Settings", "settings", lambda: self.settings())
        add(menu, "About", None, self.about, "info")
        menu.addSeparator()
        add(menu, "Exit", None, self.close, "power")
        self.menu_button.setMenu(menu)
        on_tab, on_tools = self._on_tab, self._on_tools
        for name, keys, slot in (
            ("Save patch copy", "save_copy", on_tab("_save_copy")),
            ("Close patch or inspector", "close_tab", self.close_front),
            ("Check again", "check", self.check_again),
            ("Scan all repositories", "scan", on_tab("detect")),
            ("Previous patch", "prev_patch", lambda: self.step_patch(-1)),
            ("Next patch", "next_patch", lambda: self.step_patch(1)),
            ("Previous change", "prev_change", lambda: self.step_change(-1)),
            ("Next change", "next_change", lambda: self.step_change(1)),
            ("Previous file", "prev_file", lambda: self.step_file(-1)),
            ("Next file", "next_file", lambda: self.step_file(1)),
            ("Previous change in all files", "prev_step", on_tab("_step_change", -1)),
            ("Next change in all files", "next_step", on_tab("_step_change", 1)),
            ("Next finding", "next_finding", on_tab("next_finding")),
            ("Mark file reviewed", "mark", on_tab("_toggle_mark")),
            ("Find in code", "find", self.focus_find),
            ("Find in all files", "find_all", on_tab("switch_find_scope")),
            ("Filter files", "goto_file", self.focus_filter),
            (
                "Show spaces and tabs",
                "whitespace",
                lambda: self.set_whitespace(not self.store.get("show_whitespace", False)),
            ),
            (
                "Raw text",
                "raw_text",
                self.switch_raw_text,
            ),
            ("Edit the result", "edit_result", on_tab("edit_result")),
            ("Save the edit", "save_edit", on_tab("save_edit")),
            ("Show declaration", "declaration", lambda: self._ask_code("declaration")),
            ("Find references", "references", lambda: self._ask_code("references")),
            (
                "Declaration in other tab",
                "declaration_other",
                lambda: self._ask_code("declaration", True),
            ),
            (
                "References in other tab",
                "references_other",
                lambda: self._ask_code("references", True),
            ),
            ("Compare or inspector", "inspector", on_tab("switch_inspector")),
            ("Annotate", "remark", on_tools("ask_remark")),
            ("Copy annotations", "copy_remarks", on_tools("copy_remarks")),
            ("Remove all new code comments", "cleanup", on_tab("remove_comments")),
            (
                "Remove new code comments in this file",
                "cleanup_file",
                on_tab("remove_file_comments"),
            ),
            ("Side panel", "panel", self.toggle_panel),
            ("Favorite", "favorite", self.toggle_favorite),
            ("Open in editor", "editor", self.open_in_editor),
            ("Open folder", "reveal", self.open_place),
            ("Copy commit message", "copy_commit", on_tab("_copy_commit")),
            ("Confirm review", "confirm", on_tab("toggle_ack")),
            ("Next step", "apply", self.primary),
            ("Apply, commit and push", "through", self.patch_one),
            ("Undo apply", "undo", on_tab("undo_apply")),
            ("All patches", "apply_all", self.do_all),
            ("Repositories", "repositories", self.show_repos),
            ("History", "history", self.show_history),
            ("Patches", "patches", self.show_patches),
            ("Builds", "builds", lambda: self.show_builds()),
            ("Build", "build", lambda: self.build()),
            ("Rebuild", "rebuild", lambda: self.build("Rebuild")),
            ("Stop the build", "stop_build", self.stop_build),
            ("Try or start", "try", self.start_program),
            ("Close patch or window", "finish", lambda: self.finish()),
        ):
            add(None, name, keys, slot)
        for i in range(1, 10):
            add(None, f"Patch {i}", "patch_number", partial(self.show_patch, i - 1), number=i)
            add(None, f"Page {i}", "page_number", partial(self.show_page, i - 1), number=i)
        self._set_hotkeys()

    def _set_hotkeys(self):
        for action, name, number in self._hotkeys:
            action.setShortcuts([QKeySequence(keys) for keys in sequences(name, number)])

    def hotkeys_changed(self):
        """Other hotkeys or another keyboard: the keys themselves and every tooltip."""
        self._set_hotkeys()
        refresh_hints(self)
        for tab in self.tabs():
            tab.name_pages()
            tab._controls()
        self.build_view.hotkeys_changed()
        if self.repo_view is not None:
            self.repo_view.hotkeys_changed()
        self._builds_changed()

    def _keyboard_changed(self):
        if KEYS.use(keyboard=keyboard.detect()):
            self.hotkeys_changed()

    # tabs

    def bring_to_front(self):
        """Show the window for a new request without undoing a maximized state."""
        hidden = not self.isVisible()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        if not self.isVisible():
            self.showMaximized()
        self.raise_()
        self.activateWindow()
        if hidden and self.shows_repos():
            self.repos.start()

    def tabs(self) -> list[ReviewTab]:
        """The open patches. The overview has a tab too, but it is no patch."""
        found = map(self.tab_bar.tabData, range(self.tab_bar.count()))
        return [tab for tab in found if isinstance(tab, ReviewTab)]

    def tab_count(self) -> int:
        return len(self.tabs())

    def _tab_at(self, index: int) -> ReviewTab | None:
        found = self.tab_bar.tabData(index) if 0 <= index < self.tab_bar.count() else None
        return found if isinstance(found, ReviewTab) else None

    def _index_of(self, tab) -> int:
        return next((i for i in range(self.tab_bar.count()) if self.tab_bar.tabData(i) is tab), -1)

    def current_tab(self) -> ReviewTab | None:
        return self._tab_at(self.tab_bar.currentIndex())

    def shown_tab(self) -> ReviewTab | None:
        """The patch on screen, or None while another view is in front of it."""
        return self.current_tab() if self.shows_patches() else None

    def select_tab(self, tab):
        index = self._index_of(tab)
        if index >= 0:
            self.show_patches()
            self.tab_bar.setCurrentIndex(index)

    def step_patch(self, direction: int):
        """The patch beside this one. Says so when it starts over at the other end."""
        count, index = self.tab_bar.count(), self.tab_bar.currentIndex()
        if not count:
            return
        if not self.shows_patches():
            self.show_patches()
            return
        self.tab_bar.setCurrentIndex((index + direction) % count)
        if count == 1:
            self.notice.say("Only patch")
        elif not 0 <= index + direction < count:
            self.notice.say("First patch" if direction > 0 else "Last patch", "wrap")

    def show_patch(self, index: int):
        tabs = self.tabs()
        if index < len(tabs):
            self.select_tab(tabs[index])

    def show_page(self, index: int):
        front = self.other_view() or self.shown_tab()
        if front is not None and front is not self.history_view:
            front.set_page(index)

    def step_change(self, direction: int):
        """The changes of a file, or the problems of a build."""
        front = self.repo_view if self.shows_repos() else self.shown_tab()
        if self.shows_builds():
            self.build_view.problems.step(direction)
        elif front is not None:
            front.step_change(direction)

    def step_file(self, direction: int):
        front = self.repo_view if self.shows_repos() else self.shown_tab()
        if front is not None:
            front.step_file(direction)

    def check_again(self):
        """The patch, or the repositories with their servers."""
        tab = self.shown_tab()
        if self.shows_repos():
            self.repo_view.check_chosen()
        elif self.shows_builds():
            self.build_view.check_again()
        elif tab is not None:
            tab.check()

    def do_all(self):
        if self.shows_repos():
            self.repo_view.pull_all()
        else:
            self.next_batch_step()

    def open_place(self):
        tab = self.shown_tab()
        front = self.other_view()
        if front is not None:
            front.open_folder()
        elif tab is not None:
            tab._reveal_file()

    def focus_find(self):
        front = self.other_view() or self.current_tab()
        if front is not None:
            front.focus_find()

    def focus_filter(self):
        """The filter of the side panel: files, or repositories."""
        tab = self.shown_tab()
        if self.shows_repos() or self.shows_builds():
            self.other_view().sidebar.find()
        elif tab is not None:
            tab.focus_filter()

    def open_in_editor(self):
        tab = self.shown_tab()
        if self.shows_builds():
            self.build_view.problems.open_current()
        elif self.shows_repos():
            self.repo_view.changes.open_in_editor()
        elif tab is not None:
            tab._open_in_editor()

    def _tab_clicked(self, index: int):
        if index >= 0:
            self.show_patches()

    def _current_changed(self, index: int):
        if not self.shows_patches():
            self._update_chrome()
            self._resume_waiting()
            return
        self._show_front(self._tab_at(index))

    def _show_front(self, tab: ReviewTab | None):
        behind = self.overview if self.overview_in_front() else self.empty
        self.stack.setCurrentWidget(tab if tab is not None else behind)
        self.rail_tools.setCurrentWidget(tab.palette_bar if tab else self.rail_tools.widget(0))
        self.panels.show(tab)
        if tab is not None:
            tab.came_to_front()
            tab.show_way_out()
            tab.take_focus()
        self._update_chrome()
        self._resume_waiting()

    def _add_tab(self, source) -> ReviewTab:
        self._close_when_built = False
        if not self.tabs() and self.overview is None:
            self._before = self._front_name()
        tab = ReviewTab(self, source)
        self.stack.addWidget(tab)
        self.rail_tools.addWidget(tab.palette_bar)
        self.panels.add(tab)
        with QSignalBlocker(self.tab_bar):
            index = self.tab_bar.addTab(short_name(source.name))
            self.tab_bar.setTabData(index, tab)
        if self.tab_bar.currentIndex() == index:
            self._current_changed(index)
        tab.changed.connect(lambda tab=tab: self._tab_changed(tab))
        tab.chain_finished.connect(lambda success, tab=tab: self._chain_finished(tab, success))
        tab.repository_written.connect(lambda root, tab=tab: self._repository_written(tab, root))
        self._tab_changed(tab)
        return tab

    def _tab_changed(self, tab):
        index = self._index_of(tab)
        if index < 0:
            return
        state, title, target = tab.state(), short_name(tab.title()), tab.target()
        if tab.shown_on_tab != (state, title, target):
            # the bar works out its layout again with every text and icon
            tab.shown_on_tab = state, title, target
            name, tone, words = state
            self.tab_bar.setTabIcon(index, icons.icon(name, tone, None))
            self.tab_bar.setTabText(index, title)
            self.tab_bar.setTabToolTip(
                index,
                f"{tab.source.name}\n{words[:1].upper()}{words[1:]}\n{tab.source.location}"
                + (f"\nRepository: {target}" if target else ""),
            )
        for other in self.tabs():
            if other is not tab:
                other.refresh_waiting()
        if tab is self.current_tab():
            self._update_chrome()
        else:
            self._update_batch_buttons()
            current = self.current_tab()
            if current is not None:
                current.update_next_label()
        if self.overview is not None and self.overview.over:
            # a failed patch may be repaired by hand
            self.overview.refresh()

    def _update_chrome(self):
        tab = self.current_tab()
        title = tab.title() if tab else ""
        if self.shows_builds():
            title = "Builds"
        elif self.shows_history():
            title = "History"
        elif self.shows_repos():
            title = "Repositories"
        if not title and self.overview_in_front():
            title = "Patch all"
        self.setWindowTitle(f"{title} - {APP_NAME}" if title else APP_NAME)
        has_tabs = self.tab_bar.count() > 0
        self.tab_bar.setVisible(has_tabs)
        # the row of patches belongs to their view
        self.header.setVisible(has_tabs and self.shows_patches())
        loading = self._job is not None or self._loader is not None
        self.empty.status.set_background("Loading…" if loading else "")
        for tab in self.tabs():
            tab.status.set_result(*(("",) if tab._applied else self._result))
            asking = tab.shows_updates() and self.update_running(tab.target())
            tab.status.set_background(
                "Loading…"
                if loading
                else self._batch_progress()
                if self._batch
                else "Checking for updates…"
                if asking
                else self._build_words(tab)
            )
        if not loading and self.empty.status.working:
            self.empty.show_status(READY)
        for control in (self.empty.open_button, self.empty.folder_button):
            control.setEnabled(self._job is None)
        self._update_batch_buttons()

    def _update_batch_buttons(self):
        tabs = self.tabs()
        several = len(tabs) > 1
        commits = sum(t.offers_commit() for t in tabs)
        pushes = [t.title() for t in tabs if t.can_push()]
        running = self._batch is not None or self._job is not None
        self.patch_all_button.setVisible(several and any(t.stage == "review" for t in tabs))
        busy = running or self._loader is not None or any(t.busy() for t in tabs)
        self.patch_all_button.setEnabled(not busy and bool(self._patchable()))
        self.patch_all_button.setToolTip(
            named("Apply, commit and push every open patch", "apply_all")
        )
        self.commit_all_button.setVisible(several and bool(commits))
        self.push_all_button.setVisible(several and bool(pushes))
        self.push_all_button.setText(f" Push all  {len(pushes)}")
        self.push_all_button.setEnabled(bool(pushes) and not running)
        self.push_all_button.setToolTip(
            named("Push every committed patch", "apply_all") + "\n" + "\n".join(pushes[:10])
        )
        self.commit_all_button.setText(f" Commit all  {commits}" if commits else " Commit all")
        self.commit_all_button.setEnabled(bool(commits) and not running)
        self.commit_all_button.setToolTip(
            named("Commit every applied patch with its message", "apply_all")
        )

    def close_front(self):
        """The inspector in front, otherwise the patch."""
        if not self.shows_patches():
            return
        tab = self.current_tab()
        page = tab.tools.inspectors.current() if tab is not None else None
        if page is not None:
            tab.tools.inspectors.close(page)
        elif self.overview_in_front():
            self.close_overview()
        else:
            self.close_current()

    def close_current(self):
        tab = self.current_tab()
        if tab is not None:
            self.close_tab(tab)

    def close_tab(self, tab, done: bool = False) -> bool:
        if tab is None:
            return False
        if tab.must_finish():
            tab._status(STILL_WORKING, "warn")
            return False
        if not done and not tab.can_close():
            return False
        back = self.way_back(tab)
        if back and tab is self.shown_tab() and self._batch is None:
            # first, so no other patch comes to the front for a moment
            self._go_back(back)
        self._retire(tab.abandon())
        if self._batch and tab in self._batch["queue"]:
            self._batch["queue"].remove(tab)
        if self._batch and tab in self._batch["active"]:
            self._batch["active"].remove(tab)
            QTimer.singleShot(0, self._batch_next)
        index = self._index_of(tab)
        if index >= 0:
            if tab is self.current_tab() and tab._applied and self._batch is None and not back:
                if self.overview is not None and done:
                    self.tab_bar.setCurrentIndex(self._index_of(self.overview))
                else:
                    self._continue_after(index)
            self.tab_bar.removeTab(index)
        self.stack.removeWidget(tab)
        self.rail_tools.removeWidget(tab.palette_bar)
        self.panels.remove(tab)
        tab.palette_bar.deleteLater()
        tab.deleteLater()
        for other in self.tabs():
            other.refresh_waiting()
            other.show_way_out()
        self.job_finished()
        if done and self.nothing_open() and not back:
            if self.overview is not None:
                # it shows the end and counts down
                self.overview.settle()
            elif self.builds.active():
                # it closes after a build without errors, and shows the errors of another one
                self._close_when_built = True
                self.show_builds()
            else:
                self._closing_done = True
                QTimer.singleShot(0, self.close)
        return True

    def way_back(self, tab=None) -> str:
        """The view that closing a patch leads to: the one it was opened from to be looked at,
        or after the last patch the one that was in front before the first."""
        origin = tab.opened_from if tab is not None else ""
        if origin == "overview" and self.overview is None:
            origin = ""
        if origin:
            return origin
        others = [other for other in self.tabs() if other is not tab]
        if others or self._loads or self._loader is not None or self.overview is not None:
            return ""
        return self._before

    @property
    def returns(self) -> bool:
        """The window was open for something else before the first patch came."""
        return bool(self._before)

    def _go_back(self, view: str):
        if view == "overview":
            self.tab_bar.setCurrentIndex(self._index_of(self.overview))
        elif view == "history":
            self.show_history()
        elif view == "builds":
            self.show_builds()
        else:
            self.show_repos()

    def _front_name(self) -> str:
        """The view in front, nothing for the patches."""
        if self.shows_repos():
            return "repositories"
        return "builds" if self.shows_builds() else "history" if self.shows_history() else ""

    def _continue_after(self, index: int):
        """Go on with a patch that fits, not just with the neighbor of the closed tab."""
        tabs = self.tabs()
        for tab in tabs[index + 1 :] + tabs[:index]:
            if tab.review is not None and not tab._applied:
                self.select_tab(tab)
                return

    def show_result(self, text: str, tip: str = "", tone: str = "ok"):
        if (text, tip, tone) != self._result:
            self._result = text, tip, tone
            self._update_chrome()

    def finish(self, tab=None):
        """The Close button: done with this patch, and with the window if it was the last one."""
        if tab is None and not self.shows_patches() and self.tab_bar.count():
            # the first press only leads back to them
            self.show_patches()
            return
        tab = tab or self.current_tab()
        if tab is None and self.overview_in_front():
            self._overview_closed()
            return
        if tab is None:
            self.close()
            return
        back = self.way_back(tab)
        if self.close_tab(tab) and not self.tab_count() and not back:
            if self._loads or self._loader is not None:
                return
            if self.builds.active():
                self._close_when_built = True
                self.show_builds()
            else:
                self.close()

    # history

    def record_apply(self, tab, review, backup) -> HistoryNote:
        patch = review.patch
        subject = tab.subject()
        entry = HistoryEntry(
            time.time(),
            patch.name,
            str(review.repo.root),
            title=subject.title,
            branch=subject.branch,
            files=tuple(change.path for change in patch.files),
            added=sum(change.added for change in patch.files),
            removed=sum(change.removed for change in patch.files),
            backup=str(backup),
        )
        note = HistoryNote()

        def save():
            note.id = self.store.add_history(entry)

        self.writer.add(save, lambda error: self._history_failed(tab, error))
        return note

    def recorded_applies(self, root, patch) -> list[tuple[int, Path]]:
        """Recovery copies that may belong to a patch that was opened again, newest first.
        Reads the whole history, so call it from a job."""
        try:
            self.writer.settle()
            entries = self.store.history()
        except Exception as exc:
            logging.getLogger("flowcodr").warning("History: %s", exc)
            return []
        return [
            (entry.id, Path(entry.backup))
            for entry in entries
            if entry.patch == patch.name and not entry.undone and same_root(entry.repository, root)
        ][:5]

    def update_history(self, note: HistoryNote | int, **changes):
        if not note:
            return

        def save():
            number = note.id if isinstance(note, HistoryNote) else note
            if number:
                self.store.update_history(number, **changes)

        self.writer.add(save, lambda error: self._history_failed(self.current_tab(), error))

    @staticmethod
    def _history_failed(tab, error):
        logging.getLogger("flowcodr").warning("History: %s", error)
        if tab is not None:
            tab.diagnostics.appendPlainText(f"The history could not be saved: {error}")

    def open_entry(self, entry: HistoryEntry) -> str:
        """Open a patch from the history. Returns what went wrong, or nothing."""
        if not self.can_accept():
            return f"At most {MAX_TABS} patches can be open at once."
        try:
            patch = Patch.parse(read_recovery(Path(entry.backup)).patch, entry.patch)
        except (PatchError, OSError) as exc:
            return str(exc).splitlines()[0]
        source = Source(patch, None, f"history::{entry.id}", f"History › {entry.patch}")
        tab = next((t for t in self.tabs() if t.source.key == source.key), None)
        tab = tab or self._add_tab(source)
        tab.opened_from = "history"
        self.select_tab(tab)
        tab._controls()
        return ""

    def undo_entry(self, entry: HistoryEntry, finished):
        """Undo an apply from the history. `finished` gets the problem, or an empty text."""
        backup = Path(entry.backup)
        tab = next((t for t in self.tabs() if t._last_backup == backup and t.can_undo()), None)
        if tab is not None:

            def ended(root):
                tab.repository_written.disconnect(ended)
                finished("")

            tab.repository_written.connect(ended)
            tab.undo_apply()
            if tab._job is not None:
                job = tab._job
                job.finished.connect(lambda: job.error and finished(str(job.error)))
            return
        working = self._job is not None or any(t.busy() for t in self.tabs())
        if self.engine is None or working or self.builds.holds(entry.repository):
            finished("Wait until the running work is done.")
            return
        engine, root = self.engine, Path(entry.repository)

        def done(saved):
            self.forget_states(root, saved.paths)
            self.update_history(entry.id, undone=1)
            self._repository_written(None, str(root))
            finished("")

        def failed(error):
            if isinstance(error, AlreadyUndone):
                self.update_history(entry.id, undone=1)
            finished(str(error).splitlines()[0])

        self.stop_code_tools(str(root))
        self._run(f"Undoing {entry.patch}…", lambda: engine.undo(backup), done, failed)

    def changes_files(self, root) -> bool:
        """Something writes files of this repository right now. Commits and pushes do not."""
        if self.repos.pulling(root) in ("running", "pushing"):
            return True
        return (self._job is not None and self._job_vital) or any(
            tab.changes_files() and same_root(tab.target(), root) for tab in self.tabs()
        )

    def stop_code_tools(self, root: str):
        """Nothing may hold a file open while Git writes to the same repository."""
        for tab in self.tabs():
            if same_root(tab.target(), root):
                tab.tools.stop()

    # shared state for tabs

    def option(self, key: str) -> bool:
        return self._options.get(key, False)

    def _read_paths(self, setting: str) -> dict[str, str]:
        saved = self.store.get(setting, [])
        paths = saved if isinstance(saved, list) else []
        return {path_key(path): path for path in paths if isinstance(path, str)}

    def commits_elsewhere(self, root) -> bool:
        """The user commits and pushes this repository in another program."""
        return bool(root) and path_key(root) in self._elsewhere

    def _choose_paths(self, setting: str, current: dict, roots, chosen: bool) -> dict | None:
        keys = {path_key(root): str(root) for root in roots}
        paths = {key: path for key, path in current.items() if key not in keys}
        if chosen:
            paths |= keys
        saved = self.save(lambda: self.store.set(setting, list(paths.values())))
        return paths if saved else None

    def set_commits_elsewhere(self, roots, elsewhere: bool):
        paths = self._choose_paths("commit_elsewhere", self._elsewhere, roots, elsewhere)
        if paths is None:
            return
        self._elsewhere = paths
        for tab in self.tabs():
            tab._controls()
        self._update_batch_buttons()

    # updates from the server

    def checks_updates(self, root) -> bool:
        return bool(root) and path_key(root) not in self._unchecked

    def set_checks_updates(self, roots, wanted: bool):
        paths = self._choose_paths("skip_update_check", self._unchecked, roots, not wanted)
        if paths is None:
            return
        self._unchecked = paths
        for root in roots:
            if not wanted:
                self._stop_update_check(root)
            elif not self.shows_repos():
                self.look_for_updates(root, force=True)
        if wanted and self.shows_repos():
            self.repos.check(roots, asked=True)
        for tab in self.tabs():
            tab._controls()

    def _toggle_updates(self, checked: bool):
        tab = self.current_tab()
        if tab is not None and tab.target():
            self.set_checks_updates([tab.target()], checked)

    def update_state(self, root) -> UpdateState | None:
        found = self._update_states.get(path_key(root)) if root else None
        return found[0] if found else None

    def update_running(self, root) -> bool:
        return bool(root) and path_key(root) in self._update_jobs

    def _stop_update_check(self, root):
        job = self._update_jobs.pop(path_key(root), None)
        if job is not None:
            job.token.cancel()
            self._retire([(job, "local", "")])
            for tab in self.tabs():
                tab.update_check_ended()
            self.repos.check_ended(root)

    def update_age(self, root) -> float | None:
        """Seconds since the server gave its last answer."""
        found = self._update_states.get(path_key(root))
        return time.monotonic() - found[1] if found else None

    def recent_update_state(self, root) -> UpdateState | None:
        """A result that still holds, so the server is not asked twice within moments."""
        found = self._update_states.get(path_key(root))
        if found is None:
            return None
        state, when = found
        if self._batch is not None and self._batch.get("checked"):
            return state
        young = time.monotonic() - when < UPDATE_MEMORY
        return state if young and state.status == "current" and state.unchanged() else None

    def store_update_state(self, state: UpdateState):
        key = path_key(state.root)
        self._update_states[key] = (state, time.monotonic())
        self.notifier.heard(state)
        if state.status != "failed" and self._waived.get(("apply", key)) == "failed":
            del self._waived["apply", key]
        for tab in self.tabs():
            if path_key(tab.target() or "") == key:
                tab.updates_changed(state)

    def look_for_updates(self, root, force=False, prompts=False, returning=False, asked=False):
        """Ask the server in the background. Quiet: a problem only shows on the button. With
        `asked` the user wants it now, also where the checks are off. Tells whether it runs."""
        key = path_key(root)
        if key in self._update_jobs:
            return True
        if self.engine is None or not (asked or self.checks_updates(root)):
            return False
        found = self._update_states.get(key)
        started = time.monotonic()
        if not force and found and started - found[1] < UPDATE_MEMORY and found[0].unchanged():
            QTimer.singleShot(0, lambda: self._show_update_state(key))
            return False
        engine = self.engine
        before, everything = found[0] if found else None, self.notifier.wants_everything(root)

        def work():
            return check_updates(engine, Path(root), prompts, before, everything)

        job = Job(work, self)
        self._update_jobs[key] = job

        def finished():
            if job.abandoned:
                return
            self._update_jobs.pop(key, None)
            job.deleteLater()
            before = self._update_states.get(key)
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Update check: %s", job.error)
            elif before is None or before[1] <= started:
                self.store_update_state(job.value)
                if returning and before and before[0].head != job.value.head:
                    self._repository_written(None, str(root))
            for tab in self._tabs_of(key):
                tab._controls()
                tab.update_check_ended()
            self.repos.check_ended(root)
            self._update_chrome()

        job.finished.connect(finished)
        for tab in self._tabs_of(key):
            tab._controls()
        self._update_chrome()
        job.start()
        return True

    def _tabs_of(self, key: str) -> list[ReviewTab]:
        """The patches for one repository."""
        return [tab for tab in self.tabs() if path_key(tab.target() or "") == key]

    def _show_update_state(self, key: str):
        found = self._update_states.get(key)
        for tab in self.tabs() if found else ():
            if path_key(tab.target() or "") == key:
                tab.updates_changed(found[0])

    def _recheck_updates(self):
        """Look again after the window comes back, when something happened or time passed."""
        now = time.monotonic()
        for root in {tab.target() for tab in self.tabs() if tab.shows_updates()}:
            found = self._update_states.get(path_key(root))
            if found and (now - found[1] > UPDATE_RECHECK or not found[0].unchanged()):
                self.look_for_updates(root, force=True, returning=True)

    def waive_update(self, kind: str, state: UpdateState):
        """Go on without this update. Asked again only when the server has something newer."""
        self._waived[kind, path_key(state.root)] = state.tip or "failed"

    def update_waived(self, kind: str, state: UpdateState) -> bool:
        return self._waived.get((kind, path_key(state.root))) == (state.tip or "failed")

    def update_decision(self, root) -> str:
        batch = self._batch
        return batch["decisions"].get(path_key(root), "") if batch else ""

    def repository_updated(self, tab, state: UpdateState):
        self.store_update_state(state.installed())
        self._repository_written(tab, str(state.root))

    def _read_ignored(self) -> set[str]:
        saved = self.store.get("ignored_secrets", [])
        return (
            {mark for mark in saved if isinstance(mark, str)} if isinstance(saved, list) else set()
        )

    def ignore_secret(self, mark: str):
        """Remember a finding as no secret. Only its fingerprint is saved."""
        self.ignored_secrets.add(mark)
        kept = sorted(self.ignored_secrets)[:IGNORED_SECRETS]
        self.save(lambda: self.store.set("ignored_secrets", kept))

    def protection(self, root) -> Protection:
        """What is looked for before something gets into this repository or out of it."""
        return Protection(
            self.option("check_secrets"),
            frozenset(self.ignored_secrets),
            self.private_words if self.option("check_words") else (),
            self.projects.ids(root) if root else frozenset(),
        )

    def ask_about_leaks(self, tab, kind: str, leaks, problem: str) -> bool:
        """Whether to go on although something looks like a secret."""
        from .dialogs import LeakDialog

        dialog = LeakDialog(self, tab.title(), kind, leaks, problem)
        self.asking = True
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self.asking = False
        place = dialog.place
        dialog.deleteLater()
        if place is not None:
            self.select_tab(tab)
            tab.show_leak(place)
        return accepted

    def ask_about_push(self, name: str, leaks, problem: str) -> bool:
        """The same question for a push without a patch."""
        from .dialogs import LeakDialog

        dialog = LeakDialog(self, name, "push", leaks, problem)
        self.asking = True
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self.asking = False
        dialog.deleteLater()
        return accepted

    def push_ended(self, root: str):
        """Patches of this repository may be pushed now, and work that waited goes on."""
        for tab in self.tabs():
            if tab._applied and same_root(tab.target(), root):
                tab.look_outside(force=True)
        self.job_finished()

    def ask_update(self, kind: str, items: list) -> tuple[str, bool]:
        """The user's choice (update, skip, retry or cancel), and whether to stop checking."""
        from .dialogs import UpdateDialog

        dialog = UpdateDialog(self, kind, items)
        self.asking = True
        try:
            dialog.exec()
        finally:
            self.asking = False
        answer = dialog.choice, dialog.stops_checking()
        dialog.deleteLater()
        return answer

    def next_ticket(self) -> int:
        """Patches for one repository are applied in the order they were started."""
        return next(self._tickets)

    def explain_update(self, state: UpdateState):
        from .dialogs import describe_update

        QMessageBox.information(self, f"{state.name} and its server", describe_update(state))

    def _toggle_elsewhere(self, checked: bool):
        tab = self.current_tab()
        if tab is not None and tab.target():
            self.set_commits_elsewhere([tab.target()], checked)

    def _update_repo_actions(self):
        tab = self.current_tab()
        self._through_action.setText(in_menu("Apply, commit and push", "through"))
        self._through_action.setEnabled(tab is not None and tab.can_go_through())
        root = tab.target() if tab is not None else ""
        name = Path(root).name.replace("&", "&&") if root else "this repository"
        self._updates_action.setText(f"Check {name} for updates before applying")
        self._updates_action.setEnabled(bool(root))
        self._updates_action.setChecked(self.checks_updates(root))
        self._elsewhere_action.setEnabled(bool(root))
        self._elsewhere_action.setChecked(self.commits_elsewhere(root))

    def set_option(self, key: str, value: bool):
        if self._options.get(key) == value:
            return
        changes = {key: value, **linked_options(key, value, self._options)}
        if not self.save(lambda: self.store.set_many(changes)):
            action = self._option_actions[key]
            action.blockSignals(True)
            action.setChecked(not value)
            action.blockSignals(False)
            return
        for name, state in changes.items():
            self._options[name] = state
            self._option_actions[name].blockSignals(True)
            self._option_actions[name].setChecked(state)
            self._option_actions[name].blockSignals(False)
        for tab in self.tabs():
            tab._controls()
            tab.confirm_if_reviewed()
        self._update_batch_buttons()

    def _apply_theme(self):
        appearance = getattr(QApplication.instance(), "_appearance", None)
        if appearance is not None:
            appearance.choose(self.store.get("theme", "system"))

    @property
    def only_new(self) -> bool:
        """Whether the lists of problems leave out the warnings that were there before."""
        return self.store.get("only_new_warnings", True) is not False

    def show_only_new(self, on: bool):
        """One choice for every list of problems."""
        self.save(lambda: self.store.set("only_new_warnings", on))
        for view in (self.build_view, *self.tabs()):
            view.problems.show_only_new(on)
            view.name_pages()

    def _code_font(self) -> tuple[float, str]:
        size = self.store.get("font_size", FONT_SIZES[1])
        low, _, high = FONT_SIZES
        return min(high, max(low, size)), code_family(self.store.get("code_font", ""))

    def _apply_code_font(self):
        size, family = self._code_font()
        self.build_view.set_code_font(size, family)
        if self.repo_view is not None:
            self.repo_view.set_code_font(size, family)

    def apply_view_settings(self, tab):
        tab.set_code_font(*self._code_font())
        tab.show_whitespace(self.store.get("show_whitespace", False) is True)
        tab.show_raw_markdown(self.raw_markdown)
        tab.problems.show_only_new(self.only_new)
        tab.diff.picture.prefer_slider(self.store.get("picture_view", "beside") == "slider")

    def switch_raw_text(self):
        tab = self.shown_tab()
        if self.shows_repos():
            self.repo_view.changes.switch_raw()
        elif tab is not None and tab.raw_button.isEnabled():
            tab.raw_button.toggle()

    def set_raw_markdown(self, raw: bool):
        """Shared by all tabs until the app closes. Every start shows formatted Markdown."""
        self.raw_markdown = bool(raw)
        for tab in self.tabs():
            tab.show_raw_markdown(self.raw_markdown)

    def set_whitespace(self, visible: bool):
        visible = bool(visible)
        for tab in self.tabs():
            tab.show_whitespace(visible)
        if self.repo_view is not None:
            self.repo_view.changes.show_whitespace(visible)
        self.save_later(lambda: self.store.set("show_whitespace", visible))

    def set_find_scope(self, everywhere: bool):
        """The search in one file or in all, the same for every tab."""
        if everywhere == self.find_in_all:
            return
        self.find_in_all = everywhere
        for tab in self.tabs():
            tab.find_all_button.setChecked(everywhere)
        self.save_later(lambda: self.store.set("find_in_all", everywhere))

    def set_annotation_format(self, name: str):
        self.annotation_format = name
        self.save_later(lambda: self.store.set("annotation_format", name))

    def saved_repos(self) -> list[str]:
        try:
            return self.store.repos()
        except Exception as exc:
            self._status(f"Repository list not readable: {exc}", "error")
            return []

    def is_saved(self, root) -> bool:
        return self.store.is_saved(root)

    def remember_repo(self, root: Path) -> bool:
        """Put a repository on the list, or say why there is no room for it."""
        try:
            left = self.store.remember(root)
        except Exception as exc:
            self._save_failed(exc)
            return False
        if left:
            self._status(f"Limit of {MAX_REPOSITORIES:,} repositories reached", "warn")
            status = self.current_tab().status if self.current_tab() else self.empty.status
            status.offer("repo", "Repositories", self.show_repos)
        return not left

    def remember_repos(self, places: list[Path]) -> list[Path] | None:
        """Put several on the list at once. Returns those without room, or None when it could not
        be saved."""
        try:
            return self.store.remember(*places)
        except Exception as exc:
            self._save_failed(exc)
            return None

    def set_compact_lists(self, compact: bool):
        """Narrow rows in the lists of the repositories, in every view."""
        self.save_later(lambda: self.store.set("compact_lists", compact))
        for view in (self.build_view, self.repo_view):
            if view is not None:
                view.list.set_compact(compact)

    def toggle_favorite(self):
        """The chosen repositories, or the one of the patch on screen."""
        tab, view = self.shown_tab(), self.other_view()
        if view is None:
            roots = [tab.target()] if tab is not None else []
        elif view is self.history_view:
            roots = [view.current().repository] if view.current() is not None else []
        else:
            roots = view.chosen() if view is self.build_view else view.chosen
        roots = [root for root in roots if root and self.is_saved(root)]
        if roots:
            self.projects.toggle_favorite(roots)

    def offer_undo(self, text: str, undo):
        """Something was deleted, and the view on screen can bring it back."""
        view = self.other_view()
        if view is not None:
            view.offer_undo(text, undo)

    def _projects_changed(self):
        for tab in self.tabs():
            tab.repos.update()
        if self.overview is not None:
            self.overview.projects_changed()

    def save(self, action) -> bool:
        try:
            action()
            return True
        except Exception as exc:
            self._save_failed(exc)
            return False

    def save_later(self, action):
        """Like save, for things nobody waits for."""
        self.writer.add(action, self._save_failed)

    def place(self, name: str, count: int = 4) -> tuple[int, ...] | None:
        """Position and size of a small window, as the user left it."""
        numbers = self._places.get(name)
        if isinstance(numbers, list) and len(numbers) == count:
            if all(type(number) is int and abs(number) < 100_000 for number in numbers):
                return tuple(numbers)
        return None

    def keep_place(self, name: str, numbers: list[int]):
        if self._places.get(name) != numbers:
            self._places[name] = numbers
            places = dict(self._places)
            self.writer.add(
                lambda: self.store.set("places", places),
                lambda error: logging.getLogger("flowcodr").warning("Window place: %s", error),
            )

    def _save_failed(self, error):
        tab = self.current_tab()
        if tab is not None:
            tab.diagnostics.appendPlainText(f"Settings not saved: {error}")
        self._status(f"Settings not saved: {error}", "error")
        QMessageBox.warning(self, "Preferences could not be saved", str(error))

    def git_missing(self) -> bool:
        return self.engine is None and self._git_searched

    def window_busy(self) -> bool:
        return self._job is not None

    def repos_changed(self, source=None):
        self.notifier.repos_changed()
        for tab in self.tabs():
            if tab is source:
                continue
            tab.repos_changed()
        self.build_view.repos_changed()
        if self.repo_view is not None:
            self.repo_view.repos_changed()

    def _status(self, text, tone="info"):
        front = self.other_view()
        if front is not None:
            front.status.note(text, tone)
        tab = self.current_tab()
        if tab is not None:
            tab._status(text, tone)
        elif self.overview_in_front():
            self.overview.status.set(text, tone)
        else:
            self.empty.show_status(text, tone)

    def idle(self) -> bool:
        return (
            self._job is None
            and self._loader is None
            and self._batch is None
            and not self._loads
            and not self._update_jobs
            and not self.repos.busy()
            and not self.writer.busy
            and not self.builds.active()
            and self.builds.settled
            and all(tab.idle() for tab in self.tabs())
        )

    # coordination between tabs

    def may_start(self, tab, kind: str, root: str, files: bool = False) -> bool:
        if self._job is not None:
            return False
        if files and self.builds.holds(root):
            return False
        # a tab takes six times as long to build while others are compared
        opening = self._loader is not None or bool(self._loads)
        if opening and kind != "write":
            return False
        if kind == "scan" and self._batch is None:
            if not schedule.has_check_lane(tab, self.tabs(), self.current_tab()):
                return False
        return schedule.may_start(tab, kind, root, self._workers(), self._retired.values())

    def _workers(self) -> list:
        return [*self.tabs(), *self.repos.writers()]

    def may_write(self, pull: Pull) -> bool:
        """Whether nothing else reads or writes the repository of a pull."""
        return schedule.may_start(pull, "write", pull.root, self._workers(), self._retired.values())

    def retire(self, job: Job):
        """Take over a cancelled read of a window that closes."""
        self._retire([(job, "read", "")])

    def _retire(self, jobs):
        """Let cancelled reads end in the background, detached from their closed tab."""
        for job, kind, root in jobs:

            def finished(job=job):
                if self._retired.pop(job, None) is not None:
                    job.deleteLater()
                    self.job_finished()

            self._retired[job] = (kind, root)
            job.setParent(self)
            job.finished.connect(finished)
            if job.isFinished():
                finished()

    def known_states(self, root) -> dict[str, tuple[str, int]]:
        """Files as the patches applied from this window left them."""
        return dict(self._known_states.get(path_key(root), {}))

    def remember_states(self, review):
        states = self._known_states.setdefault(path_key(review.repo.root), {})
        states.update({state.path: (state.digest, state.mode) for state in review.after})

    def forget_states(self, root, paths):
        """After an undo the files are not as the patch left them any more."""
        states = self._known_states.get(path_key(root), {})
        for path in paths:
            states.pop(path, None)

    def job_finished(self, tab=None):
        self.builds.start_due()
        self.builds.resume()
        self._resume_waiting()
        self.repos.pull_on()
        self._update_chrome()
        if self._batch is not None and self._batch["queue"]:
            QTimer.singleShot(0, self._batch_next)

    def _resume_waiting(self):
        """Start waiting work whose turn has come, the patch in front before the others."""
        front = self.current_tab()
        for tab in sorted(self.tabs(), key=lambda tab: tab is not front):
            tab.resume()

    def _repository_written(self, writer, root: str):
        if writer is not None and writer._applied:
            self.updater.applied(root)
        self.programs.written(root)
        self.build_view.repository_written(root)
        self.repos.written(root)
        for tab in self.tabs():
            if tab is writer:
                continue
            if tab._applied:
                if tab.review is not None and same_root(tab.review.repo.root, root):
                    tab.look_outside(force=True)
                continue
            if tab.review is not None and same_root(tab.review.repo.root, root):
                tab.revalidate()
            elif tab.review is None and tab._needs_target:
                if self._batch is None:
                    tab.revalidate()
                elif same_root(tab.target(), root) and not tab.busy():
                    # a scan reads every repository, so it would wait for all other patches
                    tab.check()
                else:
                    self._batch["rescan"] = True

    def earlier_open_patch(self, tab) -> str:
        for other in self.tabs():
            if other is tab:
                return ""
            if (
                not other._applied
                and same_root(other.target(), tab.target())
                and other.patch
                and tab.patch
                and not set(other.patch.paths).isdisjoint(tab.patch.paths)
            ):
                return other.title()
        return ""

    def next_patch(self, tab):
        """The patch to continue with once every file of this one is reviewed."""
        tabs = self.tabs()
        if tab not in tabs or not tab.all_reviewed():
            return None
        start = tabs.index(tab)
        return next(
            (
                other
                for other in tabs[start + 1 :] + tabs[:start]
                if other.review and not other._applied and not other.all_reviewed()
            ),
            None,
        )

    def continue_review(self, tab) -> bool:
        """The next step past the last change of a reviewed patch opens the next patch."""
        other = self.next_patch(tab)
        if other is None:
            return False
        self.select_tab(other)
        other.start_review()
        other._status(f"{tab.title()} reviewed, next patch", "info")
        return True

    # batch apply and commit

    def primary(self):
        front = self.other_view()
        if front is not None:
            front.primary()
            return
        tab = self.current_tab()
        if tab is not None:
            tab.primary()

    # views

    def shows_builds(self) -> bool:
        return self.stack.currentWidget() is self.build_view

    def shows_history(self) -> bool:
        return self.history_view is not None and self.stack.currentWidget() is self.history_view

    def shows_patches(self) -> bool:
        return self.other_view() is None

    def shows_repos(self) -> bool:
        return self.repo_view is not None and self.stack.currentWidget() is self.repo_view

    def other_view(self) -> BuildView | HistoryView | RepositoriesView | None:
        """The view that is in front of the patches, if one is."""
        front = self.stack.currentWidget()
        found = front is self.build_view or self.shows_history() or self.shows_repos()
        return front if found else None

    def show_patches(self):
        if not self.shows_patches():
            self._leave_view()
            self._show_front(self.current_tab())
        self.patches_button.setChecked(True)

    def _leave_view(self):
        """What the view that goes away has to end. The next one is not shown yet."""
        self.notice.clear()
        if self.shows_history():
            self.history_view.leave()
        elif self.shows_repos():
            self.repo_view.leave()
            QTimer.singleShot(0, self, self.repos_counted)
        elif self.shows_builds():
            # it asks the servers too
            self.repos.rest()
        self.build_panels.show(None)
        self.repo_panels.show(None)

    def show_repos(self):
        self.repos_button.setChecked(True)
        if self.shows_repos():
            return
        if self.repo_view is None:
            self._make_repo_view()
        self._leave_view()
        self.stack.setCurrentWidget(self.repo_view)
        self.rail_tools.setCurrentIndex(0)
        self.panels.show(None)
        self.repo_view.opened()
        self.repos_counted()
        self._update_chrome()

    def show_repo(self, root: str):
        """One repository in the view of the repositories."""
        self.show_repos()
        self.repo_view.show_repo(root)

    def _make_repo_view(self):
        view = self.repo_view = RepositoriesView(self)
        self.stack.addWidget(view)
        size, family = self._code_font()
        view.set_code_font(size, family)
        view.changes.show_whitespace(self.store.get("show_whitespace", False) is True)

    def repos_counted(self):
        """The number on the button: repositories with something to pull."""
        shown = self.shows_repos()
        if shown:
            self.repos_button.set_count(0)
        elif not self._counting.isActive():
            # many repositories answer within a moment
            self._counting.start()

    def _count_repos(self):
        if not self.shows_repos():
            self.repos_button.set_count(sum(map(self.repos.can_pull, self.saved_repos())))

    def show_history(self):
        self.history_button.setChecked(True)
        if self.shows_history():
            return
        if self.history_view is None:
            self.history_view = HistoryView(self)
            self.stack.addWidget(self.history_view)
        self._leave_view()
        self.stack.setCurrentWidget(self.history_view)
        self.rail_tools.setCurrentIndex(0)
        self.panels.show(None)
        self.history_view.opened()
        self._update_chrome()

    def show_history_of(self, root: str):
        """The patches of one repository."""
        self.show_history()
        self.history_view.show_repository(root)

    # builds

    def show_builds(self, root: str = ""):
        """The view of the builds. Without a repository it keeps the one it shows, or takes the
        one of the patch on screen."""
        self.build_button.setChecked(True)
        if self.shows_builds() and not root:
            return
        tab = self.current_tab()
        if not root and self.shows_repos():
            # the one that is chosen there, if it is built at all
            chosen = self.repo_view.chosen
            root = chosen[0] if len(chosen) == 1 and self.builds.shown(chosen[0]) else ""
        elif not root and tab is not None:
            root = tab.target()
        self._leave_view()
        self.stack.setCurrentWidget(self.build_view)
        self.rail_tools.setCurrentIndex(0)
        self.panels.show(None)
        self.build_view.opened(root)
        self._update_chrome()

    def build(self, action: str = "Build"):
        """Test the patch on screen, or build the repository."""
        tab = self.shown_tab()
        if tab is not None and action == "Build" and tab.can_test():
            tab.test_build()
            return
        if tab is not None:
            root = tab.target()
            if not root or not self.builds.plan(root).solution:
                tab.status.note("Nothing to build" if root else "No repository", "warn")
                return
            self.show_builds(root)
        elif not self.shows_builds():
            # a key never builds something that is not on screen
            chosen = self.repo_view.chosen if self.shows_repos() else ()
            self.show_builds()
            if len(chosen) != 1 or path_key(chosen[0]) != path_key(self.build_view.root):
                return
        self.build_view.build(action)

    def stop_build(self):
        tab = self.shown_tab()
        if tab is not None and tab._ticket_of_build is not None:
            tab.stop_build()
        elif self.shows_builds():
            self.build_view.stop()
        else:
            self.builds.cancel(self.builds.running)

    def copy_for_agent(self):
        tab = self.shown_tab()
        if self.shows_builds():
            self.build_view.copy_for_agent()
        elif tab is not None:
            tab.copy_for_agent()

    def may_build(self, ticket: Ticket) -> bool:
        """Nothing writes to the repository, and no earlier patch is about to."""
        root = ticket.root
        # only the copy for a test needs Git
        if (self.engine is None and ticket.test) or self.changes_files(root):
            return False
        owner = ticket.owner if self._index_of(ticket.owner) >= 0 else None
        for tab in self.tabs():
            if tab is owner or not same_root(tab.target(), root):
                continue
            if owner is not None and tab.waits_before(owner):
                return False
            # a later patch waits for this one, so waiting for it would never end
            if tab.queued_write() and not (owner is not None and owner.waits_before(tab)):
                return False
        return True

    def patches_running(self, root) -> bool:
        """A patch for the repository is on its way, so its build waits for the last one."""
        batch = self._batch
        waiting = [*batch["queue"], *batch["active"]] if batch else ()
        return any(
            (tab in waiting or tab._doing or tab.queued_write()) and same_root(tab.target(), root)
            for tab in self.tabs()
        )

    def _builds_changed(self, *_):
        ticket = self.builds.running or next(iter(self.builds.waiting), None)
        failed = [
            root
            for root in self.saved_repos()
            if self.builds.is_ready(root)
            and (report := self.builds.report(root))
            and not report.ok
            and report.stopped != "cancelled"
        ]
        self._build_tone = "signal" if ticket else "error" if failed else ""
        self._tint_modes()
        tip = named("Builds", "builds")
        if ticket is not None:
            tip += f"\n{Path(ticket.root).name}: {state_words(ticket.state)}"
        elif failed:
            tip += "\nFailed: " + ", ".join(Path(root).name for root in failed[:5])
        self.build_button.setToolTip(tip)
        self._update_chrome()

    def _build_progressed(self, ticket: Ticket):
        if ticket.owner is not None and self._index_of(ticket.owner) >= 0:
            ticket.owner.build_progressed(ticket)
        for tab in self.tabs():
            if not tab.status.background or tab.status.background.startswith("Build"):
                tab.status.set_background(self._build_words(tab))

    def _build_words(self, tab) -> str:
        """The build in the background, next to the state of a patch."""
        ticket = self.builds.running
        if ticket is None or ticket is tab._ticket_of_build:
            return ""
        return f"Building {Path(ticket.root).name}"

    def _solutions_found(self):
        for tab in self.tabs():
            tab._controls()

    def build_finished(self, ticket: Ticket, report: Report):
        """A build is over. Errors of a build in the background are reported where the user is."""
        self._close_warned = False
        name = Path(ticket.root).name
        failed = not report.ok and report.stopped != "cancelled"
        if not ticket.test and ticket.owner is None and not self.shows_builds():
            tab = self.current_tab()
            if failed and tab is not None and not tab.busy():
                tab._status(f"{name}: {report.summary}", "error")
                tab.status.offer(
                    "hammer", "Show", lambda: self.show_builds(ticket.root), "Show the errors"
                )
            elif not failed:
                self.show_result(f"{name}: {report.summary}")
        self.notifier.build_finished(ticket, report)
        if self.overview is not None:
            self.overview.build_finished(ticket, report)
        if self._close_when_built and not self.tab_count():
            if failed or report.stopped:
                self._close_when_built = False
                self.show_builds(ticket.root)
            elif not self.builds.active():
                self._closing_done = True
                QTimer.singleShot(0, self.close)
        self.job_finished()

    def _program_changed(self, running):
        if running.owner in self.tabs() or isinstance(running.owner, Investigation):
            running.owner.program_changed(running)

    def _programs_changed(self, root: str):
        for tab in self.tabs():
            if tab.review and same_root(tab.target(), root):
                tab._controls()

    def _program_crashed(self, running, report: Report):
        if running.owner in self.tabs() or isinstance(running.owner, Investigation):
            running.owner.program_crashed(report)

    def start_program(self):
        """Try the patch in front, or start the program of the chosen repository."""
        if self.shows_builds():
            view = self.build_view
            if self.programs.active(view.root):
                view.stop_program()
            elif view._can_start(view.root):
                view.run_result()
        elif (tab := self.shown_tab()) is not None:
            tab._try_clicked()

    def show_investigator(self, root: str):
        self.show_builds(root)
        self.build_view.set_page(PAGE_INVESTIGATOR)

    def show_crash(self, root: str):
        """Where a crash is shown: at the patch that was tried, or at the builds."""
        for tab in self.tabs():
            if tab.shows_crash_of(root):
                self.select_tab(tab)
                return
        self.show_builds(root)
        self.build_view.show_crash(root)

    def open_code(self, path: str | Path, line: int):
        """Open a file of a build or of a commit in the editor."""
        from .desktop import missing_editor_message, open_in_editor, resolve_editor

        view, root = self.build_view, Path(self.build_view.root)
        if self.shows_repos():
            view, root = self.repo_view, Path(self.repo_view.changes.commit.root)
        if not Path(path).is_file():
            view.status.note(f"File not found: {Path(path).name}", "warn")
            return
        preset = self.store.get("editor", "auto")
        command = self.store.get("editor_command", "")
        programs = self.store.get("editor_paths", {})

        def work():
            editor = resolve_editor(preset, command, programs)
            if editor is None:
                return missing_editor_message(preset), "warn"
            try:
                open_in_editor(editor, Path(path), line, root)
            except OSError as exc:
                return f"Editor failed to start: {exc}", "error"
            return f"Opened in {editor.label}: {Path(path).name}", "info"

        self.build_view.run(
            work, lambda result: view.status.note(*(result or ("Editor failed", "error")))
        )

    def launch(self, work):
        """Start another program without making the window wait for it."""

        def attempt():
            try:
                work()
            except OSError as exc:
                logging.getLogger("flowcodr").warning("Start: %s", exc)
                return str(exc.strerror or exc)
            return ""

        view = self.other_view() or self.build_view
        self.build_view.run(attempt, lambda text: text and view.status.note(str(text), "warn"))

    def copy_build_problem(self, root: str, report: Report):
        """The errors of a build for Claude, with the patch that was applied before it."""
        from .feedback import build_message

        view, engine = self.build_view, self.engine
        if engine is None:
            return
        applied = [
            tab
            for tab in self.tabs()
            if tab._applied_at and tab._applied_at <= report.started and tab._applied
            if same_root(tab.target(), root)
        ]
        tab = applied[0] if len(applied) == 1 else None
        subject, patch = (tab.subject(), tab.patch) if tab else (None, None)

        def done(result):
            if result is None:
                view.status.note("The code could not be read", "error")
                return
            message, places = result
            QApplication.clipboard().setText(message)
            code = "1 code excerpt" if places == 1 else f"{places} code excerpts"
            view.status.note(f"Message copied{f', {code}' if places else ''}", "ok")

        view.run(lambda: build_message(engine, Path(root), report, subject, patch), done)

    def open_changes(self, root: str, contents: dict[str, bytes], message: str, finished):
        """Changed project settings become a patch like any other. `finished` gets a problem,
        or an empty text."""
        engine = self.engine
        if engine is None or not self.can_accept():
            finished("Git not found" if engine is None else f"At most {MAX_TABS} patches open")
            return
        name = f"{Path(root).name}-settings.patch"

        def done(patch):
            if not isinstance(patch, Patch):
                finished(str(patch).splitlines()[0])
                return
            notes = Notes("Project settings", commit=message)
            key = f"settings::{next(self._tickets)}"
            source = Source(patch, notes, key, "Project settings", plain=notes, root=str(root))
            tab = self._add_tab(source)
            tab.opened_from = "builds"
            finished("")
            self.select_tab(tab)

        def work():
            try:
                return engine.patch_for(Path(root), contents, name)
            except (PatchError, OSError) as exc:
                return exc

        self.build_view.run(work, done)

    def next_batch_step(self):
        tabs = self.tabs()
        if any(t.stage == "review" and not t.nothing_left() for t in tabs):
            self.patch_all()
        elif any(t.offers_commit() for t in tabs):
            self.commit_all()
        elif any(t.can_push() for t in tabs):
            self.push_all()
        else:
            self._status(
                "No open patch",
                "warn",
            )

    def _patchable(self) -> list:
        return [t for t in self.tabs() if not t.nothing_left() and not t.patch_all_problem()]

    def patch_one(self):
        """Apply, commit and push the patch in front. A confirmed review is the answer to the
        question already."""
        tab = self.current_tab()
        if tab is None or self._batch is not None or self._job is not None or self.asking:
            return
        if tab.busy():
            self._status("Not available during a check", "warn")
        elif tab.can_go_through() or not tab.has_message():
            tab.go_through()
        elif tab.nothing_left():
            self._status("Nothing left to do")
        elif problem := tab.patch_all_problem():
            self._status(f"{problem[0].upper()}{problem[1:]}", "warn")
        else:
            self._ask_to_patch([tab], [], single=True)

    def patch_all(self):
        """Apply, commit and push everything that is open after one question."""
        if self._batch is not None or self._job is not None or self.asking:
            return
        if self._loader is not None or any(tab.busy() for tab in self.tabs()):
            self._status("Not available during a check", "warn")
            return
        tabs = self._patchable()
        if not tabs:
            self._status("No patch to apply", "warn")
            return
        left_out = [
            (tab.title(), tab.patch_all_problem())
            for tab in self.tabs()
            if tab not in tabs and not tab.nothing_left()
        ]
        self._ask_to_patch(tabs, left_out)

    def _ask_to_patch(self, tabs: list, left_out: list, single: bool = False):
        from .dialogs import PatchAllDialog

        dialog = PatchAllDialog(self, tabs, left_out, single)
        self.asking = True
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self.asking = False
        dialog.deleteLater()
        tabs = [tab for tab in tabs if tab in self.tabs()]
        if not accepted or not tabs:
            return
        if not single:
            others = [t for t in self.tabs() if t not in tabs and not t.nothing_left()]
            self._open_overview(tabs, [(tab, tab.patch_all_problem()) for tab in others])
        self._check_batch("patch", tabs)

    def apply_all(self):
        self._check_batch("apply", [t for t in self.tabs() if t.ready_to_apply()])

    def commit_all(self):
        self._check_batch("commit", [t for t in self.tabs() if t.offers_commit()])

    def push_all(self):
        self._start_batch("push", [t for t in self.tabs() if t.can_push()])

    def _check_batch(self, kind: str, tabs: list):
        """Ask the server about every repository first, so there is one question at most."""
        if self._batch is not None or self._job is not None:
            return
        roots = {}
        for tab in tabs:
            root = tab.patch_root()
            if root and self.checks_updates(root):
                roots[path_key(root)] = root
        due = [root for root in roots.values() if self.recent_update_state(root) is None]
        if not due:
            self._start_batch(kind, tabs, checked=bool(roots))
            return
        engine = self.engine

        def work():
            with ThreadPoolExecutor(max_workers=8) as pool:
                jobs = [
                    pool.submit(copy_context().run, check_updates, engine, Path(root), True)
                    for root in due
                ]
                return [job.result() for job in jobs]

        def done(states):
            for state in states:
                self.store_update_state(state)
            tab = self.current_tab()
            if tab is not None and tab.status.working:
                tab._status("Update check finished")
            self._decide_batch(kind, tabs, [self.update_state(root) for root in roots.values()])

        noun = "repository" if len(due) == 1 else "repositories"
        self._status(f"Checking {len(due)} {noun} for updates…", "busy")
        self._run("Checking for updates…", work, done, vital=False)

    def _decide_batch(self, kind: str, tabs: list, states: list):
        if self.asking:
            QTimer.singleShot(100, lambda: self._decide_batch(kind, tabs, states))
            return
        if kind == "patch":
            decisions = {path_key(s.root): "update" for s in states if s.status == "behind"}
            tabs = [tab for tab in tabs if tab in self.tabs()]
            self._start_batch(kind, tabs, decisions, checked=True)
            return
        asked = ("behind",) if kind == "commit" else ("behind", "diverged", "failed")
        open_questions = [
            s for s in states if s.status in asked and not self.update_waived(kind, s)
        ]
        choice, stop = "", False
        if open_questions:
            items = []
            for state in open_questions:
                touched = set()
                for tab in tabs:
                    if same_root(tab.review.repo.root, state.root):
                        touched |= state.paths & set(tab.patch.paths)
                items.append((state, "", sorted(touched)))
            choice, stop = self.ask_update(kind, items)
        if choice == "cancel":
            self._status("Apply cancelled" if kind == "apply" else "Commit cancelled")
            return
        if choice == "retry":
            for state in open_questions:
                self._update_states.pop(path_key(state.root), None)
            QTimer.singleShot(0, lambda: self._check_batch(kind, tabs))
            return
        decisions = {path_key(state.root): choice for state in open_questions}
        self._start_batch(kind, [t for t in tabs if t in self.tabs()], decisions, checked=True)
        if stop:
            self.set_checks_updates([open_questions[0].root], False)

    def _start_batch(self, kind: str, tabs: list, decisions=None, checked: bool = False):
        if self._batch is not None or self._job is not None:
            return
        if not tabs:
            self._status(
                "No reviewed patch to apply"
                if kind == "apply"
                else "No applied patch to commit"
                if kind == "commit"
                else "No commit to push",
                "warn",
            )
            return
        self._batch = {
            "kind": kind,
            "decisions": decisions or {},
            "checked": checked,
            "queue": list(tabs),
            "active": [],
            "stopped": [],
            "left": 0,
            "rescan": False,
            "done": [],
            "skipped": [],
            "failed": [],
            "total": len(tabs),
            "tries": {},
            # why a patch did not get through, for the overview
            "reasons": {},
        }
        view = self.overview
        if kind == "patch" and view is not None and view.batch is None and not view.over:
            view.batch = self._batch
            if view.stopped:
                self.stop_batch()
                return
        self._update_batch_buttons()
        self._batch_next()

    def _batch_progress(self) -> str:
        batch = self._batch
        through = len(batch["done"]) + len(batch["skipped"]) + len(batch["stopped"])
        return f"{through + len(batch['failed'])} of {batch['total']} patches"

    def in_batch(self) -> bool:
        return self._batch is not None

    def _lane(self, tab) -> str:
        """Patches for the same repository run in order, all others side by side."""
        root = tab.patch_root() or tab.target()
        return path_key(root) if root else f"tab {id(tab)}"

    def _batch_next(self):
        batch = self._batch
        if batch is None:
            return
        taken = {self._lane(tab) for tab in batch["active"]}
        for tab in list(batch["queue"]):
            if len(batch["active"]) >= BATCH_LANES:
                break
            if tab not in batch["queue"]:
                # a question of an earlier one was open, and this one is through meanwhile
                continue
            if tab not in self.tabs():
                batch["queue"].remove(tab)
                continue
            lane = self._lane(tab)
            if lane in taken:
                continue
            taken.add(lane)
            if tab.busy():
                continue
            batch["queue"].remove(tab)
            if self._batch_start(batch, tab):
                if self._batch is not batch:
                    return
            else:
                taken.discard(lane)
        self._update_chrome()
        view = self._overview_of(batch)
        if view is not None:
            view.refresh()
        if not batch["queue"] and not batch["active"]:
            self._finish_batch()

    def _batch_start(self, batch: dict, tab) -> bool:
        """Whether the repository of the patch is busy now."""
        kind = batch["kind"]
        fits = {"apply": tab.ready_to_apply, "commit": tab.can_commit, "push": tab.can_push}
        if kind == "patch":
            if tab.nothing_left():
                batch["done"].append(tab)
                return False
            if self._prepare_patch(batch, tab):
                return True
            problem = "" if self._can_be_pushed(tab) else tab.status.label.text()
            if problem := problem or tab.patch_all_problem():
                self._skip(batch, tab, problem)
                return False
        elif not fits[kind]():
            # a push of the same branch from another tab already took its commit along
            if kind != "push":
                batch["skipped"].append(tab.title())
            elif tab.stage == "pushed":
                batch["done"].append(tab)
            return False
        batch["active"].append(tab)
        step = tab.patch_now if kind == "patch" else getattr(tab, kind)
        if step() or tab not in batch["active"]:
            return True
        batch["active"].remove(tab)
        self._skip(batch, tab, tab.status.label.text())
        return False

    @staticmethod
    def _skip(batch: dict, tab, reason: str):
        batch["skipped"].append(tab.title())
        batch["reasons"][tab] = "skipped", reason[:1].upper() + reason[1:]

    def _try_again(self, batch: dict, tab) -> bool:
        """Put a patch back in front, for example after an update changed its files."""
        tries = batch["tries"].get(tab, 0)
        if tries >= 3:
            return False
        batch["tries"][tab] = tries + 1
        batch["queue"].insert(0, tab)
        return True

    def _prepare_patch(self, batch: dict, tab) -> bool:
        """A patch that only fits the newer version gets the update first."""
        root = tab.patch_root()
        state = self.update_state(root)
        if tab.review or not state or state.status != "behind" or not self.checks_updates(root):
            return False
        if not self._try_again(batch, tab):
            return False
        tab.update_repository(state)
        if not tab.busy():
            batch["queue"].remove(tab)
            return False
        return True

    def _can_be_pushed(self, tab) -> bool:
        """Without its server or with other commits there, a patch would be left half done."""
        root = tab.patch_root()
        state = self.update_state(root)
        if not state or not self.checks_updates(root) or state.status not in ("diverged", "failed"):
            return True
        reason = "server not reachable" if state.status == "failed" else "not in sync"
        tab._status(f"Not applied: {state.name} {reason}", "warn")
        return False

    def _finish_batch(self):
        batch, self._batch = self._batch, None
        if batch is None:
            return
        stopped, reason = batch["stopped"][0] if batch["stopped"] else (None, "")
        if batch["rescan"]:
            for tab in self.tabs():
                if tab.review is None and tab._needs_target and not tab.nothing_left():
                    tab.revalidate()
        everything = batch["kind"] == "patch"
        if everything:
            verb = "Pushed" if all(t.stage == "pushed" for t in batch["done"]) else "Committed"
        else:
            verb = {"apply": "Applied", "commit": "Committed", "push": "Pushed"}[batch["kind"]]
        done = len(batch["done"])
        noun = "patch" if done == 1 else "patches"
        message = f"{verb} {done} {noun}"
        tone = "ok"
        if any(t.offers_commit() for t in batch["done"]):
            message += ", not committed"
        elif any(t.can_push() for t in batch["done"]):
            message += ", not pushed"
        outside = sum(t.can_commit() and t.commits_elsewhere() for t in batch["done"])
        if outside:
            message += f", {outside} to commit elsewhere"
        if batch["failed"]:
            stopped = batch["failed"][0]
            names = ", ".join(t.title() for t in batch["failed"][:5])
            message = f"{verb} {done} of {batch['total']}, failed: {names}"
        elif stopped is not None:
            left = batch["left"]
            message = f"{verb} {done} of {batch['total']}, stopped at {stopped.title()}: {reason}"
            if left:
                message += f", {left} not started"
            tone = "warn"
        elif batch["left"]:
            message = f"{verb} {done} of {batch['total']}, {batch['left']} not started"
            tone = "warn"
        if batch["skipped"]:
            message += ", skipped: " + ", ".join(batch["skipped"][:5])
            tone = "warn"
        if everything:
            self.notifier.patches_finished(message, bool(batch["stopped"] or batch["failed"]))
        view = self._overview_of(batch)
        tab = stopped or self.current_tab()
        if view is not None:
            of = f" of {batch['total']}" if done < batch["total"] else ""
            view.finished(f"{verb} {done}{of} {'patch' if batch['total'] == 1 else 'patches'}")
        elif tab is not None and tab in self.tabs():
            self.select_tab(tab)
            if stopped is None and not (everything and batch["skipped"]):
                tab._status(tab._with_todo(message), tone)
            else:
                tab.diagnostics.appendPlainText(message)
        self._update_batch_buttons()
        if everything:
            self._close_everything(batch)
            return
        self._close_finished(batch["done"])
        if stopped is None and not batch["skipped"]:
            self._show_left_to_do(batch["done"])

    # the overview of Patch all

    def overview_in_front(self) -> bool:
        """Its tab is the current one. Another view can still cover it."""
        index = self.tab_bar.currentIndex()
        return self.overview is not None and self.tab_bar.tabData(index) is self.overview

    def nothing_open(self) -> bool:
        return not self.tabs() and not self._loads and self._loader is None

    def _overview_of(self, batch: dict) -> BatchView | None:
        view = self.overview
        return view if view is not None and view.batch is batch else None

    def _open_overview(self, tabs: list, left_out: list):
        if self.overview is None:
            view = BatchView(self)
            view.changed.connect(self._overview_changed)
            view.stop_wanted.connect(self.stop_batch)
            view.close_wanted.connect(self._overview_closed)
            view.patch_wanted.connect(self._show_result_of)
            view.build_wanted.connect(self.show_builds)
            view.expired.connect(self._time_is_up)
            self.overview = view
            self.stack.addWidget(view)
            with QSignalBlocker(self.tab_bar):
                index = self.tab_bar.insertTab(0, "Patch all")
                self.tab_bar.setTabData(index, view)
        self.overview.begin(tabs, left_out)
        self.show_patches()
        self.tab_bar.setCurrentIndex(self._index_of(self.overview))
        self._show_front(None)

    def _overview_changed(self):
        index = self._index_of(self.overview)
        name, tone = self.overview.state()
        if index >= 0 and self.tab_bar.property("overview") != (name, tone):
            self.tab_bar.setProperty("overview", (name, tone))
            self.tab_bar.setTabIcon(index, icons.icon(name, tone, None))

    def _show_result_of(self, tab):
        """The patch, with the page that says what went wrong."""
        if tab not in self.tabs():
            return
        tab.opened_from = "overview"
        self.select_tab(tab)
        tab._controls()
        if tab._failed in ("test", "build"):
            tab.tabs.setCurrentIndex(TAB_BUILD)

    def stop_batch(self):
        """What is started runs to its end, and nothing else begins."""
        batch = self._batch
        if batch is None:
            for ticket in [*self.builds.waiting, self.builds.running]:
                self.builds.cancel(ticket)
            self.builds.due.clear()
            return
        for tab in batch["queue"]:
            batch["reasons"][tab] = "skipped", "Not started"
        batch["left"] += len(batch["queue"])
        batch["queue"] = []
        QTimer.singleShot(0, self._batch_next)

    def close_overview(self) -> bool:
        view = self.overview
        if view is None:
            return True
        if not view.over:
            view.status.note(STILL_WORKING, "warn")
            return False
        index = self._index_of(view)
        self.overview = None
        self.tab_bar.setProperty("overview", None)
        self.tab_bar.removeTab(index)
        self.stack.removeWidget(view)
        view.deleteLater()
        self._current_changed(self.tab_bar.currentIndex())
        return True

    def _overview_closed(self):
        """Its Close button: done with the overview, and with the window if nothing is left."""
        last = self.nothing_open()
        before = self._before
        if self.close_overview() and last:
            if before:
                self._go_back(before)
            else:
                self.close()

    def _time_is_up(self):
        self._closing_done = True
        if not self.close():
            # unsaved project settings came first, so the next time asks again
            self._closing_done = False
            if self.overview is not None:
                self.overview.keep_open()

    def _close_requested(self, index: int):
        tab = self._tab_at(index)
        if tab is not None:
            self.close_tab(tab)
        elif self.overview is not None:
            self.close_overview()

    def _close_everything(self, batch: dict):
        """Another patch may be scanned once more after the last write, so wait for it."""
        if self._batch is not None or self._closing_done:
            return
        if any(tab.busy() for tab in self.tabs()):
            QTimer.singleShot(100, self, lambda: self._close_everything(batch))
            return
        settled = [t for t in self.tabs() if t.nothing_left() and t not in batch["done"]]
        self._close_finished([*settled, *batch["done"]], always=True)
        if not batch["skipped"] and not batch["stopped"]:
            self._show_left_to_do(batch["done"])
        view = self._overview_of(batch)
        if view is not None:
            view.settle()

    def _chain_finished(self, tab, success: bool):
        self._close_warned = False
        batch = self._batch
        if batch is not None and tab in batch["active"]:
            batch["active"].remove(tab)
            if success or batch["kind"] == "push":
                batch["done" if success else "failed"].append(tab)
                QTimer.singleShot(0, self._batch_next)
            elif batch["kind"] == "patch" and tab.needs_new_review and self._try_again(batch, tab):
                QTimer.singleShot(0, self._batch_next)
            elif batch["kind"] in ("apply", "patch") and tab.needs_new_review:
                self._skip(batch, tab, tab.status.label.text())
                QTimer.singleShot(0, self._batch_next)
            else:
                reason = tab.status.label.text().split("\n")[0]
                batch["stopped"].append((tab, reason))
                batch["reasons"][tab] = "failed", reason
                self._leave_out_after(batch, tab)
                QTimer.singleShot(0, self._batch_next)
            return
        if success and batch is None:
            self._close_finished([tab])
            self._show_left_to_do([tab])

    def _leave_out_after(self, batch: dict, failed):
        """What is started runs to its end. Patch all goes on in the other repositories."""
        lane = self._lane(failed)
        keep = [t for t in batch["queue"] if batch["kind"] == "patch" and self._lane(t) != lane]
        batch["left"] += len(batch["queue"]) - len(keep)
        for tab in batch["queue"]:
            if tab not in keep:
                batch["reasons"][tab] = "skipped", f"Waits for {failed.title()}"
        batch["queue"] = keep

    def progress_seen(self, tab):
        """A tab noticed a commit or push made elsewhere."""
        self._update_chrome()
        if self._batch is None:
            self._close_finished([tab])
            self._show_left_to_do([tab])

    def _look_outside(self, force: bool = False):
        if self._job is None:
            for tab in self.tabs():
                tab.look_outside(force)

    def _close_finished(self, tabs, always: bool = False):
        if not always and not self.option("close_after_apply"):
            return
        closed = []
        for tab in tabs:
            if (
                tab in self.tabs()
                and (tab.nothing_left() if always else tab.finished())
                and not tab.busy()
                and tab.status.tone in ("ok", "info")
                and not self._holds_reminder(tab)
            ):
                line = tab.title(), tab.stage, tab.status.label.toolTip()
                if self.close_tab(tab, done=True):
                    closed.append(line)
        if closed:
            stage = "pushed" if all(line[1] == "pushed" for line in closed) else "committed"
            name = short_name(closed[0][0]) if len(closed) == 1 else f"{len(closed)} patches"
            tip = "\n".join(f"{title}: {message}" for title, _, message in closed[:10])
            self.show_result(f"{name} {stage}", tip)

    def _show_left_to_do(self, tabs):
        """Show what is left to do without a click, once no patch of the report is open."""

        def through(tab) -> bool:
            return tab.finished() or (tab.stage == "applied" and tab.commits_elsewhere())

        for tab in reversed(tabs):
            if tab not in self.tabs() or not tab.notes or not tab.notes.required:
                continue
            related = [t for t in self.tabs() if t.notes and t.notes.todo == tab.notes.todo]
            if all(through(t) for t in related):
                # the overview has a button for it
                if not self.overview_in_front() or not self.overview.remind(tab):
                    self.select_tab(tab)
                tab.show_left_to_do()
                return

    def _holds_reminder(self, tab) -> bool:
        """The last open patch of a report with required to-do items stays open to show them."""
        if not self.option("stay_for_notes") or not tab.notes or not tab.notes.required:
            return False
        return not any(
            other is not tab and other.notes and other.notes.todo == tab.notes.todo
            for other in self.tabs()
        )

    # opening

    def _initialize(self, initial=None):
        paths = [initial] if isinstance(initial, str) else list(initial or [])
        for path in paths:
            self.open_path(path)
        if not paths and not self.tabs():
            self.show_repos()

        def start():
            git = Git(self.store.get("git", ""))
            version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            return Engine(git, self.store.folder), version

        def ready(result):
            self.engine, self.git_version = result
            self._git_searched = True
            message = READY
            tone = "info"
            if self.store.recovered:
                message = f"Settings reset, damaged file kept as {self.store.recovered.name}"
                tone = "warn"
            elif self.store.migration_error:
                message, tone = self.store.migration_error, "warn"
            elif self.store.migrated:
                message = f"Settings moved from {self.store.migrated.name}"
            # an error from opening a patch meanwhile matters more than a greeting
            greeting = self._loader is None and self.empty.status.tone not in ("warn", "error")
            if not self.tabs() and (tone == "warn" or greeting):
                self.empty.show_status(message, tone)
            if told := self.updater.came_back():
                self.show_result(told)
                if (view := self.other_view()) is not None:
                    view.status.note(told, "ok")
            for tab in self.tabs():
                tab.engine_ready()
            self.builds.resume()
            if self.shows_repos():
                self.repo_view.engine_ready(message, tone)
            self.build_view.came_back()

        def failed(error):
            self._git_searched = True
            self.empty.show_status(str(error).splitlines()[0], "error")
            if self.shows_repos():
                self.repo_view.engine_ready(str(error).splitlines()[0], "error")
            for tab in self.tabs():
                tab._status("Git not found", "warn")
                tab.tabs.setCurrentIndex(TAB_SOURCE)

        self._run("Looking for Git…", start, ready, failed, vital=False)

    def _run(self, message, work, success, failure=None, vital=True):
        if self._job is not None:
            return
        job = Job(work, self)
        self._job, self._job_vital = job, vital
        if not self.tabs():
            self.empty.show_status(message, "busy")

        def finished():
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("flowcodr").error(
                    "Window operation: %s\n%s", job.error, job.trace
                )
                if failure:
                    failure(job.error)
                else:
                    self._status(str(job.error).splitlines()[0], "error")
            else:
                success(job.value)
            job.deleteLater()
            for tab in self.tabs():
                tab._controls()
            self.job_finished(None)

        job.finished.connect(finished)
        self._update_chrome()
        for tab in self.tabs():
            tab._controls()
        job.start()

    def open_dialog(self):
        if self._job is not None:
            return
        tab = self.current_tab()
        start = str(tab.source.folder) if tab and tab.source.folder else ""
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Open patches",
            start,
            "Patches and ZIP bundles (*.patch *.diff *.mpatch *.zip);;All files (*)",
        )
        self.open_paths(paths)

    def open_folder_dialog(self):
        if self._job is not None:
            return
        folder = QFileDialog.getExistingDirectory(self, "Open a folder with patches")
        if folder:
            self.open_path(folder)

    def can_accept(self) -> bool:
        return self.tab_count() + len(self._loads) < MAX_TABS

    def open_paths(self, paths):
        for path in paths or ():
            self.open_path(path)

    def open_path(self, path):
        if not path:
            return
        if self.overview is not None:
            self.overview.keep_open()
        self._loads.append(str(path))
        self._load_next()

    def _load_next(self):
        if self._loader is not None or not self._loads:
            self._update_chrome()
            return
        path = Path(self._loads.popleft())
        reports = self.option("use_reports")
        order = self.review_order

        def work() -> Expanded:
            opened = expand(path, reports)
            for source in opened.sources:
                # the list of files begins in its final order
                study.quick(source.patch, order)
            return opened

        job = Job(work, self)
        self._loader = job
        if not self.tabs():
            self.empty.show_status(f"Opening {path.name}…", "busy")

        def finished():
            if job.abandoned:
                return
            if job.error is not None:
                message = str(job.error).splitlines()[0]
                logging.getLogger("flowcodr").warning("Open %s: %s", path, job.error)
                self._status(message, "error")
                self._loaded(job)
            else:
                self._open_each(job, self._opened(job.value, path))

        job.finished.connect(finished)
        self._update_chrome()
        job.start()

    def _loaded(self, job: Job):
        self._loader = None
        job.deleteLater()
        self._load_next()
        self._resume_waiting()

    def _open_each(self, job: Job, steps):
        """Building a tab takes a moment, so the window gets a turn between two of them."""
        if job.abandoned:
            return
        if next(steps, None) is None:
            self._loaded(job)
        else:
            QTimer.singleShot(OPEN_PAUSE, lambda: self._open_each(job, steps))

    def _opened(self, expanded: Expanded, path: Path):
        """Opens one patch per step."""
        if self._result[2] == "warn":
            self.show_result("")
        first = None
        skipped = 0
        for source in expanded.sources:
            tab = next(
                (t for t in self.tabs() if t.source.key == source.key and not t.finished()), None
            )
            known = tab is not None
            if not known and self.tab_count() >= MAX_TABS:
                skipped += 1
                continue
            tab = tab or self._add_tab(source)
            if first is None:
                first = tab
                self.select_tab(tab)
            if not known:
                yield True
        if self._index_of(first) >= 0:
            # the state of the patch takes the place of every message in a moment
            told = list(expanded.warnings)
            if skipped:
                text = "1 patch" if skipped == 1 else f"{skipped} patches"
                told.insert(0, f"At most {MAX_TABS} can be open at once")
                self.show_result(f"{text} not opened", "\n".join(told), "warn")
            elif told:
                self.show_result("Not everything opened", "\n".join(told), "warn")
        self._update_chrome()

    def add_repo(self):
        tab = self.shown_tab()
        if tab is not None:
            tab.add_repo()
            return
        self.show_repos()
        self.repo_view.add()

    def open_backups(self):
        folder = self.store.folder / "backups"
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        else:
            QMessageBox.information(
                self,
                "Recovery copies",
                "No recovery copies yet.",
            )

    def open_data_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder)))

    # settings and dialogs

    def integration_state(self) -> tuple[str, str]:
        return menu_state()

    def menu_kinds(self) -> tuple[str, ...]:
        installed = installed_kinds()
        if installed:
            return installed
        return normalize_kinds(self.store.get("menu_kinds", ["files", "archives", "folders"]))

    def places(self) -> Places:
        """The projects and repositories, for the files that lists are exchanged with."""
        projects = tuple((p.id, p.name) for p in self.projects.all())
        return Places(projects, tuple(map(str, self.saved_repos())))

    def settings(self, page: str = ""):
        from .dialogs import SettingsDialog

        dialog = SettingsDialog(self, page)
        before = dialog.values()
        dialog.exec()
        values = dialog.values()
        dialog.deleteLater()
        if values == before:
            return
        menu_before = installed_kinds() if menu_state()[0] in ("installed", "broken") else ()

        def save_settings():
            from .desktop import resolve_editor as check_editor

            # one wrong field never costs the other changes
            warnings = []
            if values["editor"] == "custom":
                try:
                    check_editor("custom", values["editor_command"])
                except ValueError as exc:
                    warnings.append(f"Editor not changed: {exc}")
                    for key in ("editor", "editor_command"):
                        values[key] = before[key]
            try:
                git = Git(values["git"])
                version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            except (GitError, OSError) as exc:
                # everything else is saved, also on a computer without Git
                if self.engine is None:
                    git, version = None, ""
                    warnings.append(str(exc))
                else:
                    git, version = self.engine.git, self.git_version
                    warnings.append(f"Git not changed: {exc}")
            self.store.set_many({**values, "git": git.executable if git else before["git"]})
            kinds = normalize_kinds(values["menu_kinds"])
            if menu_before and kinds != tuple(menu_before):
                try:
                    update_menu(self.store.folder, kinds)
                except OSError as exc:
                    warnings.append(f"Context menu not changed: {exc}")
            return git, version, warnings

        def done(result):
            git, self.git_version, warnings = result
            new_git = git is not None and (
                self.engine is None or self.engine.git.executable != git.executable
            )
            if git is not None:
                self.engine = Engine(git, self.store.folder)
            self._git_searched = True
            for key, _, default in OPTIONS:
                self._options[key] = values.get(key, default) is True
                action = self._option_actions[key]
                action.blockSignals(True)
                action.setChecked(self._options[key])
                action.blockSignals(False)
            bundled = self.option("use_changed_files")
            self.ignored_secrets = self._read_ignored()
            for key, default in MORE_OPTIONS:
                self._options[key] = values.get(key, default) is True
            self.avatars.switch(self.option("profile_pictures"))
            self.notifier.use(Wishes.load(values[NOTIFICATIONS]))
            self.private_words = words.load(values["private_words"])
            self.own_rules = rules.load(values["own_rules"])
            self.review_order = Order.load(values["review_order"])
            self.moved_code = Moves.load(values["moved_code"])
            if KEYS.use(values["hotkeys"]):
                self.hotkeys_changed()
            self._apply_theme()
            self._apply_code_font()
            self.build_view.settings_changed()
            for tab in self.tabs():
                self.apply_view_settings(tab)
                tab.reports_switched()
                tab.settings_saved(new_git)
                tab.study.settings_changed()
                if self.option("use_changed_files") != bundled:
                    tab.refresh_preview()
                tab._controls()
            if self.shows_repos() and new_git:
                self.repo_view.engine_ready()
            current = self.current_tab()
            if warnings:
                self._status(" ".join(warnings), "warn")
            elif current is None:
                self._status("Settings saved", "ok")
            elif not current.busy():
                current.status.note("Settings saved", "ok")

        def failed(error):
            self._status(str(error).splitlines()[0], "error")

        def start():
            # Install and Remove close the window too and run first. a patch that is being
            # applied or pushed keeps the settings it started with
            writing = self._batch is not None or any(tab.must_finish() for tab in self.tabs())
            if self._job is not None or writing:
                QTimer.singleShot(50, self, start)
                return
            self._run("Saving settings…", save_settings, done, failed)

        start()

    def forget_repos(self, paths: list[str]):
        """Take repositories off the list. Returns what puts everything back, or None."""
        gone = {path_key(path) for path in paths}
        before = self._elsewhere, self._unchecked
        kept, unchecked = (
            {key: path for key, path in known.items() if key not in gone} for known in before
        )
        rows = []

        def options(elsewhere: dict, skipped: dict) -> dict:
            return {
                "commit_elsewhere": list(elsewhere.values()),
                "skip_update_check": list(skipped.values()),
            }

        def forget():
            rows.extend(self.store.forget(*paths))
            self.store.set_many(options(kept, unchecked))

        if not self.save(forget):
            return None
        self._elsewhere, self._unchecked = kept, unchecked
        setups, places = self.builds.forget(paths), self.projects.forget(paths)
        self.build_view.project_page.forget(paths)
        self.build_view.investigator.forget(paths)
        self.notifier.forget(paths)
        self.repos.forget(paths)
        for tab in self.tabs():
            tab.forget_repos(paths)
        self._list_changed()

        def restore():
            def put_back():
                self.store.restore(rows)
                self.store.set_many(options(*known))

            # options of others may have changed meanwhile
            known = [
                now | {key: path for key, path in old.items() if key in gone}
                for now, old in zip((self._elsewhere, self._unchecked), before, strict=True)
            ]
            if self.save(put_back):
                self._elsewhere, self._unchecked = known
                self.builds.restore(setups)
                self.projects.restore(places)
                self._list_changed()
                for tab in self.tabs():
                    tab.repos_changed()

        return restore

    def _list_changed(self):
        self.build_view.repos_changed()
        if self.repo_view is not None:
            self.repo_view.repos_changed()
        self.repos_counted()

    def _integration(self, install, dialog, kinds=None):
        dialog.reject()
        chosen = normalize_kinds(kinds if kinds is not None else self.menu_kinds())

        def done(warnings):
            if install:
                message = "Context menu installed"
                if warnings:
                    message += f", {len(warnings)} warnings: " + " ".join(warnings)
                self._status(message, "warn" if warnings else "ok")
            else:
                self._status("Context menu removed", "ok")

        def work():
            if install:
                self.store.set("menu_kinds", list(chosen))
                result = install_menu(self.store.folder, chosen)
                prune_installations(self.store.folder, {result.target})
                return result.warnings
            uninstall_menu()
            return ()

        self._run("Updating Explorer integration…", work, done)

    def about(self):
        from .dialogs import AboutDialog

        dialog = AboutDialog(self)
        dialog.exec()
        dialog.deleteLater()

    # window events

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QEvent.Type.ActivationChange or not self.isActiveWindow():
            return
        # coming back from the side panel or a dialog changes nothing
        if self._was_away:
            self._was_away = False
            for tab in self.tabs():
                tab.tools.forget()
            self._look_outside(force=True)
            self._recheck_updates()
            self.repos.came_back()
            self.build_view.came_back()

    def _application_state(self, state):
        if state != Qt.ApplicationState.ApplicationActive:
            self._was_away = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.overlay.setGeometry(self.centralWidget().rect())

    def _dropped(self, event) -> list[str]:
        urls = event.mimeData().urls()
        return [u.toLocalFile() for u in urls if u.isLocalFile()]

    def dragEnterEvent(self, event):
        paths = self._dropped(event)
        if paths:
            event.acceptProposedAction()
            adds = self.shows_repos() and any(Path(path).is_dir() for path in paths)
            overlay = self.overlay
            overlay.icon, overlay.text = (
                ("repo", "Drop to add") if adds else ("patch", "Drop to review")
            )
            self.overlay.setGeometry(self.centralWidget().rect())
            self.overlay.raise_()
            self.overlay.show()

    def dragLeaveEvent(self, event):
        self.overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.overlay.hide()
        paths = self._dropped(event)
        if self.shows_repos():
            # a folder is a repository here, and a patch is a patch everywhere
            folders = [Path(path) for path in paths if Path(path).is_dir()]
            paths = [path for path in paths if Path(path) not in folders]
            if folders:
                # a folder with patches is welcome too
                names = [str(folder) for folder in folders]
                self.repo_view.add_folders(folders, lambda: self.open_paths(names))
                event.acceptProposedAction()
        if paths:
            self.open_paths(paths)
            event.acceptProposedAction()

    def closeEvent(self, event):
        writing = self._job is not None and self._job_vital
        busy = next((tab for tab in self.tabs() if tab.must_finish() or tab.queued_write()), None)
        if writing or busy is not None:
            if busy is not None and not writing and self.current_tab() is not busy:
                self.select_tab(busy)
            if self.current_tab() is None:
                front = self.overview if self.overview_in_front() else self.empty
                front.status.note(STILL_WORKING, "warn")
            else:
                self._status(STILL_WORKING, "warn")
            event.ignore()
            return
        if self.repos.pulls_running():
            self.show_repos()
            self.repo_view.status.note(STILL_WORKING, "warn")
            event.ignore()
            return
        checking = next((tab for tab in self.tabs() if tab.checks_before_writing()), None)
        if checking is not None and not self._close_warned:
            self._close_warned = True
            self.select_tab(checking)
            what = "Update check" if checking._doing == "check" else "Build"
            self._status(f"{what} running, close again to stop it", "warn")
            event.ignore()
            return
        if self.builds.active() and not self._close_warned:
            self._close_warned = True
            front = self.overview if self.overview_in_front() else self.current_tab()
            if front is None:
                self.show_builds()
            where = self.other_view() or front
            where.status.note("Build running, close again to stop it", "warn")
            event.ignore()
            return
        if not self._closing_done:
            for tab in self.tabs():
                if not tab.can_close():
                    self.select_tab(tab)
                    event.ignore()
                    return
        if not self.build_view.can_close():
            self.show_builds()
            event.ignore()
            return
        self.save(
            lambda: self.store.set("geometry", bytes(self.saveGeometry().toBase64()).decode())
        )
        if self.notifier.stays and not self._leaving:
            event.ignore()
            self._rest_in_tray()
            return
        self.panels.save()
        self.build_panels.save()
        self.repo_panels.save()
        if self.history_view is not None:
            self.history_view.leave()
        if self.repo_view is not None:
            self.repo_view.leave()
        self.hide()
        self._watch.stop()
        self._loads.clear()
        self._batch = None
        jobs = [job for tab in self.tabs() for job, _, _ in tab.abandon()]
        jobs += self.builds.stop() + self.build_view.close_jobs() + self.repos.close_jobs()
        jobs += self.programs.close()
        others = (self._loader, self._job, *self._retired, *self._update_jobs.values())
        jobs += [job for job in others if job is not None]
        self._loader = self._job = None
        self._update_jobs.clear()
        for job in jobs:
            job.token.cancel()
        for job in jobs:
            job.wait()
        self.notifier.close()
        self.avatars.close()
        self.writer.finish()
        self.updater.window_closed()
        event.accept()

    def _session_ends(self, *_):
        self._leaving = True

    def leave(self):
        """End the program, also when closing the window would only hide it."""
        self._leaving = True
        if not self.close():
            # something still runs or wants an answer
            self._leaving = False
            self.bring_to_front()

    def _rest_in_tray(self):
        """Hide the window. The next time it begins like after a start."""
        self.hide()
        self._closing_done = self._close_warned = self._close_when_built = False
        if self.overview is not None and self.overview.over:
            self.close_overview()
        for tab in self.tabs():
            self.close_tab(tab, done=True)
        self._closing_done = self._close_when_built = False
        self._before = ""
        self.show_repos()
        # nobody looks, so only the notifications ask the servers
        self.repos.rest()
