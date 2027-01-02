"""One patch under review: repository choice, comparison, apply, commit and push."""

from __future__ import annotations

import dataclasses
import logging
import os
import re
import time
from bisect import bisect_left
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QKeySequence,
    QShortcut,
    QSyntaxHighlighter,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from . import cleanup, hazards, helpers, icons
from .actionbar import SETTLE
from .buildmodel import TEST, TRY, Report
from .buildpage import length, state_words
from .builds import Ticket
from .buildview import ProblemsView, from_disk
from .codetools import CodeTools
from .comparison import Comparison
from .components import (
    KIND_ICONS,
    ROLE_BRANCH,
    ROLE_INDEX,
    ROLE_STATUS,
    CommitPanel,
    ElidedLabel,
    FileDelegate,
    NotesView,
    RepoCombo,
    ReviewMeter,
    ScanStrip,
    SearchField,
    Splitter,
    StatusBanner,
    ToolPalette,
    icon_label,
    primary_text,
    rule,
)
from .desktop import missing_editor_message, open_in_editor, resolve_editor, reveal
from .diff import display_text, utf16_length
from .edits import edit_blocker, editable
from .engine import (
    AlreadyApplied,
    Applied,
    ApplyError,
    CommitError,
    CommitPlan,
    Committed,
    Landed,
    Outdated,
    Progress,
    Pushed,
    commit_message,
    history_mark,
    named_after,
    read_recovery,
    still_reviewed,
)
from .feedback import (
    Subject,
    build_message,
    hazard_message,
    looks_like_error,
    misfit_message,
    problem_message,
)
from .formatted import FormattedView, decode_images
from .glide import COMPLETE, WRAPPED
from .helpers import Turn
from .hints import Hint, hint, pressed
from .inspector import Inspector
from .jobs import Job
from .keys import named, page_tip
from .leaks import Leak
from .lookup import source_text
from .markdown import is_markdown, preview
from .overview import counts_html
from .patch import Patch, PatchError
from .patchfiles import PatchFiles
from .pictures import drawn
from .pictureview import draw_svg
from .preview import Preview
from .reviewstudy import PatchStudy
from .schedule import same_root
from .search import MAX_HITS, find_matches
from .sidepanel import MIN_WIDTH, PanelHeader
from .solution import Mode
from .sources import Source, save_patch
from .storage import path_key
from .updates import Updated, UpdateState, forecast
from .updates import check as check_updates
from .updates import update as install_update
from .widgets import DiffView, SourceEditor, prepared

TAB_COMPARE, TAB_NOTES, TAB_COMMIT, TAB_SOURCE, TAB_BUILD, TAB_LOG = range(6)
# narrower tabs do not list the steps in the status bar
COMPACT_WIDTH = 1100
# they choose another file in the list, or open the chosen one
LIST_KEYS = (
    Qt.Key.Key_Up,
    Qt.Key.Key_Down,
    Qt.Key.Key_PageUp,
    Qt.Key.Key_PageDown,
    Qt.Key.Key_Home,
    Qt.Key.Key_End,
    Qt.Key.Key_Return,
    Qt.Key.Key_Enter,
)
# with this many files the list gets its filter
FILTER_FROM = 9
# bytes of the pictures that stay ready
PICTURE_CACHE = 256 * 1024 * 1024
STAGES = ("review", "applied", "committed", "pushed")
WORKING = {
    "check": "Checking",
    "update": "Updating",
    "test": "Testing",
    "try": "Building",
    "build": "Building",
    "apply": "Applying",
    "commit": "Committing",
    "push": "Pushing",
}
NEXT_LABELS = ("Next change", "Next file", "Next patch", "Back to start")


class PatchHighlighter(QSyntaxHighlighter):
    TONES = (
        (("+++", "---"), "dim"),
        (("+",), "ok"),
        (("-",), "error"),
        (("@@",), "signal"),
        (("diff --git",), "amber"),
        (
            ("index ", "new file", "deleted file", "rename ", "similarity", "old mode", "new mode"),
            "faint",
        ),
    )

    def highlightBlock(self, text):
        for prefixes, tone in self.TONES:
            if text.startswith(prefixes):
                self.setFormat(0, utf16_length(text), QColor(icons.tone_color(tone)))
                return


def misfit_text(error) -> str:
    """Explain a patch that stopped fitting after something else changed its files."""
    clash = re.search(r"patch failed: (.+):\d+", str(error))
    if clash:
        return f"No longer matches: {clash[1]} was changed"
    return "Check failed: " + str(error).splitlines()[0]


def same_patch(backup: Path, patch: Patch) -> bool:
    """Whether a recovery copy belongs to exactly this patch."""
    try:
        return read_recovery(backup).patch == patch.data
    except PatchError:
        return False


# how the views are called that a patch can lead back to
BACK = {
    "history": "the history",
    "builds": "the builds",
    "repositories": "the repositories",
    "overview": "Patch all",
}


class ReviewTab(QWidget):
    """Everything about one patch. The main window hosts one per open patch."""

    changed = Signal()
    chain_finished = Signal(bool)
    repository_written = Signal(str)

    def __init__(self, host, source: Source):
        super().__init__(host.stack)
        self.host = host
        self.source = source
        # the view that opened this patch to look at it, and that it leads back to
        self.opened_from = ""
        self.patch: Patch | None = None
        self.notes = self._notes_in_use()
        self.review = None
        # what is on screen while no repository fits
        self.preview = None
        self._job: Job | None = None
        self._job_kind = ""
        self._job_root = ""
        self._job_vital = False
        self._job_files = False
        self._pending = None
        self._render_jobs: set[Job] = set()
        self._active_render: Job | None = None
        self._rendering: dict[tuple[int, str], Job] = {}
        self._render_generation = 0
        self._pending_start = "first"
        self._current = -1
        self._seen: set[int] = set()
        self._reviewed: set[int] = set()
        self._visited: dict[int, set[int]] = {}
        self._all_reviewed_noted = False
        self._candidates = ()
        self._render_cache = {}
        self._draft_dirty = False
        self._draft_editable = False
        self._source_wanted = False
        self._source_loading = False
        self._ready_shown = False
        # the result to show once the server has answered
        self._awaiting = ""
        self._source_editing = False
        self._applied = False
        self._stage = "review"
        self._plan: CommitPlan | None = None
        self._commit: Committed | None = None
        self._pushed: Pushed | None = None
        self._push_failed = False
        self._ahead = 0
        self._held = ""
        self._ticket = 0
        self._asking = False
        self._settled = False
        self.needs_new_review = False
        self._looking = False
        self._history: tuple | None = None
        self._chain = False
        self._wrote = ""
        self._needs_target = False
        self._revalidate_wanted = False
        self._rescan_wanted = False
        self._last_backup: Path | None = None
        self._editing: tuple[int, object] | None = None
        self._doing = ""
        self._failed = ""
        self._switching = False
        self._through = False
        # what the tab bar shows of this patch
        self.shown_on_tab: tuple | None = None
        self._unmatched = self._unmatched_shown = ""
        self._misfit = ""
        self._history_id = 0
        self._pending_line: tuple | None = None
        # what was searched with its matches, and the one on screen
        self._hits: tuple | None = None
        self._hit = -1
        self._glides: tuple = ()
        self._left_shown = ""
        self._dock_fits = False
        # the test build or the build before a commit that this patch waits for
        self._ticket_of_build: Ticket | None = None
        # somebody only wants to know whether it builds
        # the button that began the build: test, try or apply
        self._begun_with = ""
        self._crash: Report | None = None
        self._build_began = 0.0
        self._tested: tuple[tuple, Report] | None = None
        self._untested = False
        self._to_build = False
        # it is not clear yet what the repository builds
        self._searching = False
        self._applied_at = 0.0
        self._hazards: tuple = ()
        # what looks like a secret in the patch with this digest, and what the user let pass
        # what was looked for in which patch, and what was found
        self._leaks: tuple[tuple, tuple[Leak, ...]] = ((), ())
        self._passed: set[str] = set()
        self.study = PatchStudy(self)
        self._build()
        self.host.apply_view_settings(self)
        self.commit_panel.set_message(self.notes.commit if self.notes else "")
        self.notes_view.show_notes(self.notes)
        self._loaded(source.patch)

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # containers go into the window before their content, because Qt works out the style
        # of everything inside a widget again whenever the widget moves
        self.status = StatusBanner(self)
        self.status_label = self.status.label
        self.status.ticked.connect(self._spin)
        self.workspace = self._build_workspace()
        layout.addWidget(self.workspace, 1)
        self.dock = self._build_dock()
        layout.addWidget(self.dock)
        layout.addWidget(self.status)
        self._controls()

    def _tool(self, icon_name, tip, slot, tone="dim", text="", object_name="ghost"):
        button = QToolButton()
        button.setIcon(icons.icon(icon_name, tone))
        button.setIconSize(QSize(16, 16))
        if text:
            button.setText(f" {text}")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setProperty("labelled", True)
        hint(button, tip)
        button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot:
            button.clicked.connect(slot)
        return button

    @staticmethod
    def _button(text, slot, icon_name=None, tone="dim"):
        button = QPushButton(text)
        if icon_name:
            button.setIcon(icons.icon(icon_name, tone))
            button.setText(f" {text}")
        button.clicked.connect(slot)
        return button

    def _build_repository(self, side: QVBoxLayout):
        """Which repository, at the top of the sidebar."""
        column = QVBoxLayout()
        column.setContentsMargins(12, 12, 12, 10)
        column.setSpacing(8)
        self.repos = RepoCombo()
        self.repos.projects = self.host.projects
        self.repos.setMinimumContentsLength(10)
        self.repos.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.repos.setPlaceholderText("Select or add a repository")
        self.repos.setAccessibleName("Repository")
        self.repos.currentIndexChanged.connect(self._repo_changed)
        column.addWidget(self.repos)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addStrut(26)
        self.add_button = self._tool(
            "folder-plus", "Add a repository", self.add_repo, "dim", "", ""
        )
        self.folder_button = self._tool(
            "folder", "Open the repository folder", self._open_repo, "dim", "", ""
        )
        self.check_button = self._tool(
            "shield-check", Hint("Check again", "check"), self.check, "dim", "", ""
        )
        self.detect_button = self._tool(
            "scan", Hint("Scan all repositories", "scan"), self.detect, "dim", "", ""
        )
        self.repo_buttons = (
            self.add_button,
            self.folder_button,
            self.check_button,
            self.detect_button,
        )
        for button in self.repo_buttons:
            row.addWidget(button)
        row.addStretch()
        self.scan_strip = ScanStrip()
        self.scan_strip.picked.connect(self._pick_repo)
        self.scan_strip.more_wanted.connect(lambda: self.repos.showPopup())
        self.update_button = QPushButton("")
        self.update_button.setObjectName("updates")
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.clicked.connect(self._update_clicked)
        self.update_button.hide()
        row.addWidget(self.update_button)
        column.addLayout(row)
        column.addWidget(self.scan_strip)
        side.addLayout(column)

    def _build_identity(self, side: QVBoxLayout):
        """Which patch: its title from the report or its name, and how much it changes."""
        column = QVBoxLayout()
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(3)
        name = QHBoxLayout()
        name.setSpacing(8)
        self.patch_icon = icon_label("archive" if self.source.archive else "patch", "signal")
        name.addWidget(self.patch_icon)
        self.patch_label = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.patch_label.setObjectName("patchName")
        self.patch_label.setTextFormat(Qt.TextFormat.PlainText)
        name.addWidget(self.patch_label, 1)
        column.addLayout(name)
        self.note_title = QLabel("")
        self.note_title.setObjectName("noteTitle")
        self.note_title.setTextFormat(Qt.TextFormat.PlainText)
        self.note_title.setWordWrap(True)
        self.note_title.hide()
        column.addWidget(self.note_title)
        self.origin = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.origin.setObjectName("patchLine")
        self.origin.setTextFormat(Qt.TextFormat.PlainText)
        self.origin.hide()
        column.addWidget(self.origin)
        side.addLayout(column)

    def _build_files(self, side: QVBoxLayout):
        head = QHBoxLayout()
        head.setContentsMargins(12, 10, 12, 6)
        head.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setObjectName("patchMeta")
        head.addWidget(self.summary)
        head.addStretch()
        self.viewed = QLabel("")
        self.viewed.setObjectName("count")
        head.addWidget(self.viewed)
        side.addLayout(head)
        self.meter = ReviewMeter()
        meter_row = QHBoxLayout()
        meter_row.setContentsMargins(12, 0, 12, 8)
        meter_row.addWidget(self.meter)
        side.addLayout(meter_row)
        self.file_filter = SearchField("filter", "Filter files")
        hint(self.file_filter, Hint("Filter files", "goto_file"))
        self.file_filter.textChanged.connect(self._filter_files)
        self.file_filter.returnPressed.connect(self._filter_accept)
        self.file_filter.hide()
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(12, 0, 12, 0)
        filter_row.addWidget(self.file_filter)
        side.addLayout(filter_row)
        side.addSpacing(4)
        self.files = PatchFiles()
        self.files.currentItemChanged.connect(self._file_changed)
        self.files.viewport().installEventFilter(self)
        self.files.installEventFilter(self)
        self.file_filter.installEventFilter(self)
        self.files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self._file_menu)
        side.addWidget(self.files, 1)

    def _build_file_bar(self, parent):
        """The file on one line: what happened to it, its name and what can be done with it."""
        bar = QWidget(parent)
        bar.setObjectName("fileBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(8)
        self.kind_badge = icon_label("")
        self.kind_badge.hide()
        row.addWidget(self.kind_badge)
        self.file_title = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.file_title.setObjectName("fileTitle")
        self.file_title.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.file_title)
        self.file_dir = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.file_dir.setObjectName("fileDir")
        self.file_dir.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.file_dir)
        row.addWidget(self.diff.summary)
        row.addStretch(1)
        self.mark_button = self._tool(
            "check-circle", Hint("Mark file reviewed", "mark"), self._toggle_mark
        )
        self.mark_button.setCheckable(True)
        self.raw_button = self._tool("markdown", Hint("Raw text", "raw_text"), None)
        self.raw_button.setCheckable(True)
        self.raw_button.toggled.connect(self.host.set_raw_markdown)
        self.remark_button = self._tool(
            "comment-plus", Hint("Annotate", "remark"), lambda: self.tools.ask_remark()
        )
        self.cleanup_file_button = self._tool(
            "comment-off",
            Hint("Remove new code comments from this file", "cleanup_file"),
            self.remove_file_comments,
        )
        self.edit_result_button = self._tool(
            "edit", Hint("Edit the result", "edit_result"), self.edit_result
        )
        self.editor_button = self._tool(
            "code", Hint("Open in editor", "editor"), self._open_in_editor
        )
        self.reveal_button = self._tool(
            "folder-search", Hint("Open folder", "reveal"), self._reveal_file
        )
        self.file_buttons = (
            self.mark_button,
            self.raw_button,
            self.remark_button,
            self.cleanup_file_button,
            self.edit_result_button,
            self.editor_button,
            self.reveal_button,
        )
        for button in self.file_buttons:
            row.addWidget(button)
        # its own width never decides about the window
        bar.setMinimumWidth(1)
        self.file_bar = bar
        return bar

    def _build_view_bar(self):
        """How the comparison is shown, at the right end of the line with the pages."""
        bar = QWidget(self.tabs)
        bar.setObjectName("viewBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 8, 0)
        row.setSpacing(4)
        self.find_text = SearchField("search", "")
        self.find_text.setFixedWidth(220)
        self.find_text.returnPressed.connect(self._find)
        self.find_text.textChanged.connect(self._forget_hits)
        self.find_text.installEventFilter(self)
        self.find_text.hide()
        row.addWidget(self.find_text)
        self.find_all_button = self._tool("files", Hint("Find in all files", "find_all"), None)
        self.find_all_button.setCheckable(True)
        self.find_all_button.setChecked(self.host.find_in_all)
        self.find_all_button.toggled.connect(self._scope_changed)
        self.find_all_button.hide()
        row.addWidget(self.find_all_button)
        self.find_button = self._tool("search", Hint("Find", "find"), self.focus_find)
        row.addWidget(self.find_button)
        self.whitespace_button = self._tool(
            "pilcrow", Hint("Show spaces and tabs", "whitespace"), None
        )
        self.whitespace_button.setCheckable(True)
        self.whitespace_button.toggled.connect(self.host.set_whitespace)
        row.addWidget(self.whitespace_button)
        self.encoding = QComboBox()
        self.encoding.setObjectName("encoding")
        self.encoding.addItems(["Auto", "utf-8", "cp1252", "cp949", "latin-1", "utf-16"])
        self.encoding.setToolTip("Text encoding of the preview")
        self.encoding.setAccessibleName("Text encoding")
        self.encoding.currentTextChanged.connect(self._encoding_changed)
        row.addWidget(self.encoding)
        self.view_bar = bar
        self.tabs.setCornerWidget(bar, Qt.Corner.TopRightCorner)

    def _build_workspace(self):
        self.splitter = Splitter(Qt.Orientation.Horizontal, self)
        self.splitter.setHandleWidth(1)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(MIN_WIDTH)
        self.sidebar = sidebar
        self.splitter.addWidget(sidebar)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        self.panel_header = PanelHeader(self.host.panels, self)
        side.addWidget(self.panel_header)
        side.addWidget(rule())
        self._build_repository(side)
        side.addWidget(rule())
        self._build_identity(side)
        side.addWidget(rule())
        self._build_files(side)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("pages")
        self.splitter.addWidget(self.tabs)
        self.tabs.setIconSize(QSize(14, 14))
        compare = QWidget()
        compare.setObjectName("content")
        self.tabs.addTab(compare, icons.icon("columns"), "Compare")
        comparison = QVBoxLayout(compare)
        comparison.setContentsMargins(0, 0, 0, 0)
        comparison.setSpacing(0)
        self.compare_stack = QStackedWidget(compare)
        self.diff = DiffView(self.compare_stack)
        self.diff.layout().removeWidget(self.diff.summary)
        self.diff.visited.connect(self._change_visited)
        self.diff.moved.connect(self.update_next_label)
        self.diff.picture.page_wanted.connect(self._show_page)
        comparison.addWidget(self._build_file_bar(compare))
        self.compare_stack.addWidget(self.diff)
        self.compare_stack.addWidget(self._build_edit_page())
        # the list of files and the code, where the arrow keys go through files and changes
        self._glides = (self.files, *self.diff.editors(), self.diff.formatted)
        for view in self._glides[1:]:
            view.installEventFilter(self)
        self.tools = CodeTools(self, self.diff)
        self.tools.remarks_changed.connect(self._remarks_changed)
        comparison.addWidget(self.compare_stack, 1)
        self._build_view_bar()
        self._build_palette()

        self.notes_view = NotesView()
        self.notes_view.copy_commit.connect(self._copy_commit)
        self.tabs.addTab(self.notes_view, icons.icon("notes"), "Notes")

        self.commit_panel = CommitPanel()
        self.commit_panel.commit_requested.connect(self.commit)
        self.commit_panel.copy_requested.connect(self._copy_commit)
        self.commit_panel.editor.textChanged.connect(self._message_changed)
        self.tabs.addTab(self.commit_panel, icons.icon("commit"), "Commit")

        source_page = QWidget()
        source_page.setObjectName("sourcePage")
        self.tabs.addTab(source_page, icons.icon("file-code"), "Patch")
        source_layout = QVBoxLayout(source_page)
        source_layout.setContentsMargins(8, 6, 0, 0)
        source_layout.setSpacing(6)
        source_toolbar = QHBoxLayout()
        source_toolbar.setSpacing(4)
        self.edit_button = self._button("Edit draft", self._edit_draft, "edit")
        self.use_draft = self._button("Check edited draft", self._use_draft, "play", "signal")
        self.discard_draft = self._button("Discard edits", self._discard_draft, "undo")
        self.save_copy = self._button("Save copy…", self._save_copy, "save")
        for button in (self.edit_button, self.use_draft, self.discard_draft, self.save_copy):
            source_toolbar.addWidget(button)
        source_toolbar.addStretch()
        source_layout.addLayout(source_toolbar)
        self.source_note = QLabel()
        self.source_note.setObjectName("faint")
        self.source_note.setWordWrap(True)
        self.source_note.setContentsMargins(8, 0, 8, 0)
        source_layout.addWidget(self.source_note)
        self.source_view = QPlainTextEdit()
        self.source_view.setObjectName("source")
        self.source_view.setReadOnly(True)
        self.source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.source_highlighter = PatchHighlighter(self.source_view.document())
        self.source_view.textChanged.connect(self._source_changed)
        source_layout.addWidget(self.source_view, 1)

        self.problems = ProblemsView()
        self.problems.open_requested.connect(self._open_problem)
        self.problems.only_new_picked.connect(self.host.show_only_new)
        self.tabs.addTab(self.problems, icons.icon("hammer"), "Build")
        self.tabs.setTabVisible(TAB_BUILD, False)

        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setObjectName("log")
        self.diagnostics.setReadOnly(True)
        self.tabs.addTab(self.diagnostics, icons.icon("terminal"), "Log")
        self.tabs.currentChanged.connect(self._page_changed)
        return self.splitter

    def _build_palette(self):
        self.palette_bar = ToolPalette()
        add = self.palette_bar.add
        self.remarks_button = add(
            "comments", "Annotations", lambda: self.tools.show_remarks(self.remarks_button)
        )
        self.findings_button = add(
            "flag",
            Hint("Findings", "next_finding"),
            lambda: self.study.show_list(self.findings_button),
        )
        self.findings_button.setEnabled(False)
        self.cleanup_button = add(
            "comment-off",
            Hint("Remove new code comments from all files", "cleanup"),
            lambda: self.remove_comments(),
        )

    def _build_edit_page(self):
        page = QWidget(self.compare_stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QWidget(page)
        bar.setObjectName("editBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 6, 14, 6)
        row.setSpacing(8)
        self.edit_label = QLabel("")
        self.edit_label.setObjectName("dim")
        self.edit_label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.edit_label, 1)
        self.save_edit_button = self._button("Save to patch", self.save_edit, "save", "signal")
        hint(self.save_edit_button, Hint("Save to patch", "save_edit"))
        self.cancel_edit_button = self._button("Cancel", self.cancel_edit, "x")
        self.cancel_edit_button.setToolTip("Cancel (Esc)")
        row.addWidget(self.save_edit_button)
        row.addWidget(self.cancel_edit_button)
        layout.addWidget(bar)
        self.edit_splitter = Splitter(Qt.Orientation.Horizontal, page)
        self.result_editor = SourceEditor(self.edit_splitter)
        self.result_editor.setObjectName("resultEditor")
        self.edit_preview = FormattedView(self.edit_splitter)
        self.edit_preview.setAccessibleName("Formatted preview of the edit")
        self.edit_preview.line_clicked.connect(self._preview_clicked)
        self.edit_preview.hide()
        self.edit_splitter.setHandleWidth(1)
        self.edit_splitter.addWidget(self.result_editor)
        self.edit_splitter.addWidget(self.edit_preview)
        self.edit_splitter.setSizes([500, 500])
        layout.addWidget(self.edit_splitter, 1)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(180)
        self._preview_timer.timeout.connect(self._update_preview)
        self.result_editor.textChanged.connect(self._preview_later)
        self.result_editor.cursorPositionChanged.connect(self._preview_follow)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.cancel_edit)
        return page

    def _build_dock(self):
        dock = QWidget()
        dock.setObjectName("dock")
        bottom = QHBoxLayout(dock)
        bottom.setContentsMargins(12, 8, 12, 8)
        bottom.setSpacing(8)
        self.undo_button = self._button("Undo apply", self.undo_apply, "undo", "warn")
        hint(self.undo_button, Hint("Undo apply", "undo"))
        self.copy_remarks_button = self._button(
            "Copy annotations", self.tools.copy_remarks, "comments", "amber"
        )
        hint(self.copy_remarks_button, Hint("Copy annotations", "copy_remarks"))
        self.test_button = self._button("Test", self._test_clicked, "test")
        hint(self.test_button, Hint("Test in a copy", "build"))
        self.try_button = self._button("Try", self._try_clicked, "play")
        hint(self.try_button, Hint("Start from a copy", "try"))
        for button in (
            self.undo_button,
            self.copy_remarks_button,
            self.test_button,
            self.try_button,
        ):
            bottom.addWidget(button)
        bottom.addStretch()
        self._build_steps(bottom)
        self.ack = QCheckBox("Changes reviewed")
        self.ack.setObjectName("ack")
        hint(self.ack, Hint("Confirm the review", "confirm"))
        self.ack.stateChanged.connect(self._ack_changed)
        bottom.addWidget(self.ack)
        bottom.addSpacing(8)
        self.anyway_button = self._button("Apply anyway", self.apply_untested, "bolt", "warn")
        self.anyway_button.setToolTip("Apply although the test failed")
        bottom.addWidget(self.anyway_button)
        self.once_button = QPushButton(icons.icon("upload", "signal"), "")
        self.once_button.setObjectName("once")
        self.once_button.setIconSize(QSize(16, 16))
        self.once_button.setToolTip(named("Apply, commit and push now", "through"))
        self.once_button.clicked.connect(self.go_through)
        self.apply_button = QPushButton(icons.icon("bolt", "void"), " Apply patch")
        self.apply_button.setObjectName("primary")
        self.apply_button.setIconSize(QSize(16, 16))
        self.apply_button.clicked.connect(self._primary_clicked)
        self.apply_button.setProperty("joined", True)
        joined = QHBoxLayout()
        joined.setSpacing(0)
        joined.addWidget(self.apply_button)
        self.options_button = QToolButton()
        self.options_button.setObjectName("options")
        self.options_button.setIcon(icons.icon("chevron-down", "text"))
        self.options_button.setToolTip("Choose what the main button does")
        self.options_button.setAccessibleName("Apply options")
        self.options_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.options_button.setMenu(self.host.options_menu)
        joined.addWidget(self.options_button)
        bottom.addWidget(self.once_button)
        bottom.addLayout(joined)
        self.back_button = QPushButton(icons.icon("arrow-left"), " Back")
        self.back_button.setIconSize(QSize(16, 16))
        self.back_button.clicked.connect(lambda: self.host.finish(self))
        self.back_button.hide()
        bottom.insertWidget(0, self.back_button)
        self.finish_button = QPushButton(icons.icon("check", "void"), " Close")
        self.finish_button.setObjectName("finish")
        self.finish_button.setIconSize(QSize(16, 16))
        self.finish_button.clicked.connect(lambda: self.host.finish(self))
        bottom.addWidget(self.finish_button)
        order = (
            self.ack,
            self.apply_button,
            self.options_button,
            self.once_button,
            self.finish_button,
        )
        for first, second in zip(order, order[1:], strict=False):
            QWidget.setTabOrder(first, second)
        # these lose their text first when the window gets narrow
        self._shrinking = (
            (self.undo_button, "Undo apply"),
            (self.copy_remarks_button, "Copy annotations"),
            (self.test_button, "Test"),
            (self.try_button, "Try"),
        )
        return dock

    def _build_steps(self, bottom: QHBoxLayout):
        """Walking through the changes, close to the button that applies them."""
        self.steps_bar = QWidget()
        self.steps_bar.setObjectName("steps")
        row = QHBoxLayout(self.steps_bar)
        row.setContentsMargins(0, 0, 16, 0)
        row.setSpacing(4)
        self.prev_change = self._tool(
            "chevron-up",
            Hint("Previous change", "prev_change"),
            lambda: self._step_change(-1),
            "dim",
            "Previous",
            "step",
        )
        self.next_change = self._tool(
            "chevron-down",
            Hint("Next change", "next_change"),
            lambda: self._step_change(1),
            "signal",
            NEXT_LABELS[0],
            "stepNext",
        )
        # the label changes while the user keeps clicking, so the button must not resize
        self.next_change.ensurePolished()
        widths = []
        for label in NEXT_LABELS:
            self.next_change.setText(f" {label}")
            widths.append(self.next_change.sizeHint().width())
        self.next_change.setText(f" {NEXT_LABELS[0]}")
        self.next_change.setFixedWidth(max(widths))
        count = self.diff.change_count
        count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        count.setMinimumWidth(count.fontMetrics().horizontalAdvance("88 / 88") + 8)
        for part in (self.prev_change, count, self.next_change):
            row.addWidget(part)
        bottom.addWidget(self.steps_bar)

    def _fit_dock(self):
        """Keep every button of the bottom bar reachable, with icons only if it has to be."""
        self._dock_fits = self.isVisible()
        if not self._dock_fits:
            return
        layout = self.dock.layout()
        for button, text in self._shrinking:
            text = "Stop" if button.property("stops") else text
            if button.text() != f" {text}":
                button.setText(f" {text}")
        for button, _ in self._shrinking:
            layout.invalidate()
            if layout.sizeHint().width() <= self.width():
                return
            if button.isVisibleTo(self.dock):
                button.setText("")

    # state

    @property
    def beside(self) -> QWidget:
        """What the side panel is docked to."""
        return self.tabs

    def focus_panel(self):
        self.files.setFocus()

    def focus_beside(self):
        self.diff.setFocus()

    def take_focus(self):
        """For the arrow keys, which must never land in the choice of the repository. A text
        that is being written keeps the focus."""
        focused = QApplication.focusWidget()
        writes = isinstance(focused, (QLineEdit, QPlainTextEdit)) and not focused.isReadOnly()
        if writes and self.isAncestorOf(focused):
            return
        if self.sidebar.isVisible() and self.sidebar.window() is self.window():
            self.focus_panel()
        else:
            self.focus_beside()

    @property
    def engine(self):
        return self.host.engine

    @property
    def store(self):
        return self.host.store

    @property
    def stage(self) -> str:
        return self._stage

    def _status(self, text, tone="info"):
        if self._job is not None and tone != "busy":
            self.status.note(text, tone)
        else:
            self.status.set(text, tone)
            if tone == "error":
                if text not in self.diagnostics.toPlainText():
                    self.diagnostics.appendPlainText(text)
                self.status.offer(
                    "terminal",
                    "Details",
                    lambda: self.tabs.setCurrentIndex(TAB_LOG),
                    "Open the log",
                )
        self._ready_shown = False
        self._awaiting = ""
        self.changed.emit()

    def _spin(self, frame: int):
        if self._doing and not self._stops_with(self.apply_button):
            self.apply_button.setIcon(
                icons.spinner_icon(frame, "signal", 16, self.devicePixelRatioF())
            )

    def _begin(self, step: str):
        """Name the step that runs now: apply, commit or push."""
        if not self._doing:
            self.apply_button.setMinimumWidth(self.apply_button.width())
        self._doing = step
        self._failed = ""
        if step in ("test", "try", "apply"):
            self._crash = None

    def _fail(self):
        self._failed = self._doing

    def steps(self) -> tuple[tuple[str, str], ...]:
        """Apply, Commit and Push with their state, once the patch is being applied."""
        done = STAGES.index(self._stage)
        doing = "" if self._doing in ("check", "update", "try") else self._doing
        if not done and not doing and not self._failed:
            return ()
        found = []
        test = self.test_result()
        if self._doing == "test" or self._failed == "test":
            found.append(("Test", "active" if self._doing == "test" else "failed"))
        elif test is not None and test.ok:
            found.append(("Test", "done"))
        for i, name in enumerate(("apply", "commit", "push"), 1):
            if name == self._doing:
                state = "active"
            elif i <= done:
                state = "done"
            elif name == self._failed:
                state = "failed"
            else:
                state = "open"
            found.append((name.capitalize(), state))
            if name == "apply" and "build" in (self._doing, self._failed):
                found.append(("Build", "active" if self._doing == "build" else "failed"))
        upstream = bool(self._plan and self._plan.upstream)
        pushes = self.host.option("push_after_commit") or self._through
        if found[-1][1] == "open" and not upstream and not pushes:
            found.pop()
        return tuple(found)

    def busy(self) -> bool:
        return (
            self._job is not None
            or self._pending is not None
            or self._asking
            or self._ticket_of_build is not None
            or self._searching
        )

    def can_read(self) -> bool:
        """The comparison stays usable while the patch is checked again, committed or pushed."""
        return bool(self.view and self.patch) and self._editing is None

    @property
    def view(self):
        """Where the comparison comes from. A preview is only for reading."""
        return self.review or self.preview

    def _show_preview(self, review=None):
        """The files without a repository that fits, or of a patch that is already in."""
        if not self.patch or self.review or self._draft_dirty:
            return
        if review is None:
            target = self.target()
            roots = dict.fromkeys(filter(None, (target, *self.host.saved_repos())))
            review = Preview(
                self.source,
                self.patch,
                self.engine.git if self.engine else None,
                tuple(Path(root) for root in roots),
                self.host.option("use_changed_files"),
            )
        self.preview = review
        self._render_generation += 1
        self._render_cache.clear()
        self.study.start()
        self.tabs.setCurrentIndex(TAB_COMPARE)
        rows = self._visible_rows()
        self._select_file(self._current if self._current >= 0 else rows[0] if rows else 0)

    def changes_files(self) -> bool:
        """The running work writes files of the repository, and not only its history."""
        return self._job is not None and self._job_files

    def idle(self) -> bool:
        return not self.busy() and not self._render_jobs

    def job_scope(self) -> tuple[str, str] | None:
        return (self._job_kind, self._job_root) if self._job is not None else None

    def waits_for_check(self) -> bool:
        """Whether this patch still has to be compared with the repositories."""
        return self.view is None and (
            self._pending is not None or self._job_kind in ("scan", "check")
        )

    def ready_to_apply(self) -> bool:
        return bool(
            not self.busy()
            and self.review
            and self._review_target_matches()
            and not self._draft_dirty
            and not self._applied
            and self._editing is None
            and self.ack.isChecked()
        )

    def can_commit(self) -> bool:
        return bool(not self.busy() and self._applied and self._stage == "applied" and self.review)

    def commits_elsewhere(self) -> bool:
        return self.host.commits_elsewhere(self.review.repo.root if self.review else self.target())

    def offers_commit(self) -> bool:
        return self.can_commit() and not self.commits_elsewhere()

    def can_push(self) -> bool:
        return bool(
            not self.busy()
            and self._stage == "committed"
            and self._commit is not None
            and (self._push_failed or self._has_unpushed())
        )

    def _has_unpushed(self) -> bool:
        return bool(self._plan and self._plan.upstream and self._ahead)

    def finished(self) -> bool:
        """Nothing left to do here: committed, and pushed when the branch has an upstream."""
        if self._stage == "committed":
            return not self._push_failed and not self._has_unpushed()
        return self._stage == "pushed"

    def can_undo(self) -> bool:
        return bool(
            not self.busy()
            and self._applied
            and self._stage == "applied"
            and self._last_backup
            and self.review
        )

    def can_go_through(self) -> bool:
        """Whether applying, committing and pushing in one go is possible from here."""
        if self._stage == "applied":
            return self.can_commit() and not (self._plan and self._plan.problem)
        if self._stage == "committed":
            return self.can_push()
        return self.ready_to_apply()

    def patch_root(self) -> str:
        """The repository of this patch, even if the patch does not fit there yet."""
        if self.review:
            return str(self.review.repo.root)
        root = self.target()
        sure = root and self.patch and (not self._needs_target or named_after(self.patch, root))
        return root if sure else ""

    def nothing_left(self) -> bool:
        return self.finished() or (self._settled and not self._applied)

    def patch_all_problem(self) -> str:
        """Why Patch all has to leave this patch out, or nothing."""
        if self._editing is not None or self._draft_dirty:
            return "edit not saved"
        if self._stage == "committed":
            return ""
        if not self.has_message():
            return "commit message missing"
        if self.review:
            return "" if self._applied or self._review_target_matches() else "check required"
        if self.host.earlier_open_patch(self):
            return ""
        root = self.patch_root()
        if not root:
            return "no matching repository"
        state = self.host.update_state(root)
        if self.host.update_running(root) or (state and state.status == "behind"):
            return ""
        return f"does not match {Path(root).name}"

    def patch_now(self) -> bool:
        """One step of Patch all. The user confirmed it for every open patch at once."""
        if self._stage == "review":
            if not self.review:
                return False
            self.ack.setChecked(True)
        return self.go_through()

    def current_change(self):
        """The file of the patch that is on screen."""
        if not self.patch or not 0 <= self._current < len(self.patch.files):
            return None
        return self.patch.files[self._current]

    def index_of(self, path: str, after: bool = True) -> int:
        """The position of a file in the patch, by its new or its old name."""
        for i, change in enumerate(self.patch.files if self.patch else ()):
            if path == (change.new if after else change.old):
                return i
        return -1

    def subject(self) -> Subject:
        """What messages about this patch call it."""
        repo = self.review.repo if self.review else None
        notes = self.notes
        return Subject(
            self.title(),
            Path(self.target()).name if self.target() else "",
            repo.branch.decode("utf-8", "replace").strip() if repo else "",
            self._commit.short
            if self._commit
            else repo.head.decode("ascii", "replace").strip()[:7]
            if repo
            else "",
            (notes.title or notes.subject) if notes else "",
            self._stage,
        )

    def has_message(self) -> bool:
        return bool(self.commit_panel.message().strip())

    def all_reviewed(self) -> bool:
        return bool(self.review and self.patch and len(self._reviewed) == len(self.patch.files))

    def target(self) -> str:
        return self.repos.currentData() or ""

    def title(self) -> str:
        return self.patch.name if self.patch else self.source.name

    def state(self) -> tuple[str, str, str]:
        """(icon, tone, words) for the tab bar."""
        if self._editing is not None:
            return "edit", "warn", "editing a file"
        if self._draft_dirty:
            return "edit", "warn", "draft edited, check it again"
        if self._ticket_of_build is not None:
            return "hammer", "signal", "building"
        if self.busy() or self._awaiting:
            return "scan", "signal", "working"
        if self._stage == "pushed":
            return "upload", "ok", "committed and pushed"
        if self._stage == "committed":
            return "commit", "ok", "committed"
        if self._applied:
            if self._failed == "build":
                return "x-circle", "error", "applied, build failed"
            return "check-circle", "ok", "applied"
        if self.review:
            if self.failed_test() is not None:
                return "x-circle", "error", "test failed"
            if self.ack.isChecked():
                return "bolt", "signal", "reviewed, ready to apply"
            if self.all_reviewed():
                return "check-circle", "signal", "all files reviewed"
            return "eye", "signal", f"{len(self._reviewed)}/{len(self.patch.files)} files reviewed"
        tone = self.status.tone
        if tone == "error":
            return "x-circle", "error", "check failed"
        if tone == "warn":
            return "alert", "warn", "needs attention"
        return "ring", "dim", "waiting for a repository"

    def _controls(self, *_):
        busy = self.busy()
        engine = self.engine is not None
        has_patch = self.patch is not None
        editing = self._editing is not None
        locked = busy or self.host.window_busy() or editing
        ready = bool(
            self.review
            and self._review_target_matches()
            and not self._draft_dirty
            and not self._applied
            and not editing
        )
        navigable = self.can_read()
        for button in (self.prev_change, self.next_change):
            button.setEnabled(navigable and (bool(self.diff.changes) or len(self.patch.files) > 1))
        for control in (self.file_filter, self.files, self.encoding):
            control.setEnabled(navigable or not locked)
        for control in (self.add_button, self.repos):
            control.setEnabled(not locked and not self._applied)
        self.detect_button.setEnabled(
            not locked and has_patch and engine and not self._draft_dirty and not self._applied
        )
        self.check_button.setEnabled(
            not locked
            and has_patch
            and engine
            and self.repos.currentIndex() >= 0
            and not self._draft_dirty
            and not self._applied
        )
        self.ack.setEnabled(not locked and ready)
        self.ack.setVisible(not self._applied)
        self._update_primary(locked, ready)
        self.edit_button.setEnabled(
            not locked
            and self._draft_editable
            and self.source_view.isReadOnly()
            and not self._applied
        )
        self.use_draft.setEnabled(not locked and self._draft_dirty)
        self.discard_draft.setEnabled(not locked and self._draft_dirty)
        self.save_copy.setEnabled(not locked and has_patch)
        self.folder_button.setEnabled(self.repos.currentIndex() >= 0)
        file_ready = has_patch and self._current >= 0
        self.mark_button.setEnabled(bool(self.review) and file_ready and not editing)
        self.edit_result_button.setEnabled(
            not locked
            and bool(self.review)
            and file_ready
            and not self._applied
            and not self._draft_dirty
        )
        self.save_edit_button.setEnabled(editing and not busy)
        self.cancel_edit_button.setEnabled(editing and not busy)
        for button in (self.editor_button, self.reveal_button):
            button.setEnabled(file_ready and self.repos.currentIndex() >= 0)
        self.commit_panel.button.setVisible(self.can_commit() and self.commits_elsewhere())
        self.commit_panel.button.setEnabled(not locked)
        self.commit_panel.editor.setReadOnly(self._stage != "review" and self._stage != "applied")
        self.source_view.setReadOnly(
            busy or not self._draft_editable or not self._source_editing or self._applied
        )
        readable = self.view is not None and not editing and file_ready
        self.remark_button.setEnabled(readable and not self.diff.shows_picture)
        self.remarks_button.setEnabled(bool(self.tools.remarks))
        cleans = (
            not locked
            and not editing
            and bool(self.review)
            and not self._applied
            and not self._draft_dirty
        )
        self.cleanup_button.setEnabled(cleans)
        self.cleanup_file_button.setEnabled(
            cleans and file_ready and not self.patch.files[self._current].binary
        )
        self.undo_button.setVisible(
            self._applied and self._stage == "applied" and bool(self._last_backup)
        )
        self.undo_button.setEnabled(self.can_undo() and not locked)
        self._update_build(locked)
        self._update_once(locked)
        self.show_way_out()
        self._update_review_progress()
        self._update_raw_button()
        self._update_steps()
        self._fit_dock()
        self._show_update_button(locked)
        self.changed.emit()

    def _update_steps(self):
        steps = self.steps()
        self.status.track.set_steps(steps)
        self.status.track.setVisible(bool(steps) and self.width() >= COMPACT_WIDTH)

    def _update_primary(self, locked: bool, ready: bool):
        elsewhere = self.commits_elsewhere()
        commit_next = self.host.option("commit_after_apply") and not elsewhere
        push_next = self.host.option("push_after_commit")
        stage = self._stage
        done = False
        if not self._applied:
            icon = "bolt"
            text = primary_text(commit_next and self.has_message(), push_next)
            enabled = ready and self.ack.isChecked()
            tip = named("Apply", "apply")
            if ready and self.wants_test():
                tip = named("Test, then apply", "apply")
                if self.failed_test() is not None:
                    icon, text = "test", "Test again"
        elif stage == "applied" and elsewhere:
            icon, text, done, enabled = "check", "Applied", True, False
            tip = "Commit and push in your Git program"
        elif stage == "applied":
            icon, text = "commit", "Commit and push" if push_next else "Commit"
            enabled = bool(self.review) and not (self._plan and self._plan.problem)
            tip = (
                self._plan.problem
                if self._plan and self._plan.problem
                else named("Commit", "apply")
            )
        elif stage == "committed" and self.can_push():
            icon, text, enabled = "upload", "Push", True
            count = f"{self._ahead} commits on " if self._ahead > 1 else ""
            place = self._plan.upstream if self._plan and self._plan.upstream else "its upstream"
            tip = named(f"Push {count}{self._commit.branch} to {place}", "apply")
        else:
            icon, done, enabled = "check", True, False
            text = (
                "Pushed" if stage == "pushed" else "Committed" if stage == "committed" else "Done"
            )
            tip = ""
        if self._doing:
            text, enabled, done = f"{WORKING[self._doing]}…", False, False
            tip = ""
            icon = "working"
        enabled = enabled and not locked
        if self._stops_with(self.apply_button):
            # what the click on this button began ends with another one
            text, icon, done = "Stop", "stop", False
            enabled = not self._ticket_of_build.cancelled
            tip = named("Stop", "stop_build")
        self.apply_button.setEnabled(enabled)
        self.apply_button.setToolTip(tip)
        if self.apply_button.text() != f" {text}":
            self.apply_button.setText(f" {text}")
        state = "done" if done else ("applied" if self._applied and not enabled else "")
        if self._doing:
            state = "stops" if icon == "stop" else "working"
        if (
            self.apply_button.property("state") != state
            or self.apply_button.property("picture") != icon
        ):
            self.apply_button.setProperty("state", state)
            self.apply_button.setProperty("picture", icon)
            if icon == "working":
                self._spin(0)
            else:
                tone = "error" if icon == "stop" else "ok" if done else "void"
                self.apply_button.setIcon(icons.icon(icon, tone))
            self.apply_button.style().unpolish(self.apply_button)
            self.apply_button.style().polish(self.apply_button)

    @staticmethod
    def _turn(button, stops: bool, name: str, icon: str, usual: Hint):
        """Make a button the one that ends what it began, or the usual one again."""
        if button.property("stops") == stops:
            return
        button.setProperty("stops", stops)
        button.setIcon(icons.icon("stop" if stops else icon, "error" if stops else "dim"))
        if button.text():
            button.setText(" Stop" if stops else f" {name}")
        hint(button, Hint("Stop", "stop_build") if stops else usual)

    def _update_build(self, locked: bool):
        ready, running = self.can_test(), self._ticket_of_build is not None
        failed = ready and self.failed_test() is not None and self.wants_test()
        stops = self._stops_with(self.test_button)
        # after a failed test the main button tests again
        self.test_button.setVisible(stops or (ready and not running and not failed))
        self.test_button.setEnabled(
            not self._ticket_of_build.cancelled if stops else ready and not locked
        )
        self._turn(self.test_button, stops, "Test", "test", Hint("Test in a copy", "build"))
        # the program that was started from the copy ends with the same button
        started = bool(self.review) and self.host.programs.active(self.review.repo.root, True)
        stops = self._stops_with(self.try_button)
        ready = self.can_try()
        self.try_button.setVisible(stops or started or (ready and not running))
        self.try_button.setEnabled(
            not self._ticket_of_build.cancelled if stops else started or (ready and not locked)
        )
        self._turn(
            self.try_button, stops or started, "Try", "play", Hint("Start from a copy", "try")
        )
        self.anyway_button.setVisible(failed and not running)
        self.anyway_button.setEnabled(not locked and self.ack.isChecked())

    def _update_once(self, locked: bool):
        """A second way for repositories that are normally committed in another program."""
        shown = self.commits_elsewhere() and self._stage in ("review", "applied")
        self.once_button.setVisible(shown)
        if shown:
            applied = self._stage == "applied"
            self.once_button.setText(" Commit and push" if applied else " Apply, commit, push")
            self.once_button.setEnabled(self.can_go_through() and not locked)

    @property
    def examined(self) -> bool:
        return bool(self.opened_from)

    def show_way_out(self):
        """Closing takes the place of the main button once nothing is left to do."""
        elsewhere = self._stage == "applied" and not self._doing and self.commits_elsewhere()
        ready = self.finished() or self._settled or elsewhere
        if self.finish_button.property("ready") != ready:
            self.finish_button.setProperty("ready", ready)
            self.finish_button.style().unpolish(self.finish_button)
            self.finish_button.style().polish(self.finish_button)
        back = self.host.way_back(self)
        if back:
            tip = f"Back to {BACK[back]}"
        else:
            tip = f"Close {'FlowCodr' if self.host.tab_count() <= 1 else 'this patch'}"
        self.finish_button.setToolTip(named(tip, "finish"))
        self.finish_button.setText(" Back" if back else " Close")
        self.finish_button.setIcon(icons.icon("arrow-left" if back else "check", "void"))
        self.finish_button.setVisible(ready)
        # a patch that somebody only looks at leads back before everything is done
        self.back_button.setVisible(bool(back) and self.examined and not ready)
        self.back_button.setToolTip(named(tip, "finish"))
        for part in (self.apply_button, self.options_button):
            part.setVisible(not ready)
        self.ack.setVisible(not ready and not self._applied)

    def _remarks_changed(self):
        count = len(self.tools.remarks)
        self.remarks_button.set_count(count)
        self.copy_remarks_button.setVisible(bool(count))
        self._controls()

    def _update_review_progress(self):
        total = len(self.patch.files) if self.patch else 0
        done = len(self._reviewed) if self.review else 0
        self.meter.set_progress(done, total if self.review else 0)
        self.viewed.setText(f"{done} / {total}" if self.review and total else "")
        self.viewed.setToolTip("Files reviewed")
        everything = bool(self.review and total and done == total and not self._applied)
        if self.ack.property("ready") != everything:
            self.ack.setProperty("ready", everything)
            self.ack.style().unpolish(self.ack)
            self.ack.style().polish(self.ack)

    def _ack_changed(self, *_):
        self._controls()

    def toggle_ack(self):
        if self.ack.isEnabled():
            self.ack.toggle()

    # background jobs

    def _run(
        self, message, work, success, failure=None, kind="read", root=None, vital=False, files=True
    ):
        """Start work off the UI thread. Vital work writes something and is never cancelled.
        Work with `files` off only writes history, so the code can still be read and searched."""
        if self._job or self._pending:
            return False
        vital = vital or kind == "write"
        if kind == "write":
            self.host.show_result("")
        files = files and kind == "write"
        request = (message, work, success, failure, kind, str(root) if root else "", vital, files)
        if not self.host.may_start(self, kind, request[5], files):
            self._pending = request
            self._status("Waiting for another patch…", "busy")
            self._controls()
            return True
        self._start(request)
        return True

    def resume(self) -> bool:
        if self._pending is None or self._job is not None:
            return False
        request = self._pending
        if not self.host.may_start(self, request[4], request[5], request[7]):
            return False
        self._pending = None
        self._start(request)
        return True

    def _start(self, request):
        message, work, success, failure, kind, root, vital, files = request
        if files:
            self.host.stop_code_tools(root)
        self._status(message, "busy")
        job = Job(work, self)
        self._job = job
        self._job_kind, self._job_root, self._job_vital = kind, root, vital
        self._job_files = files

        def finished():
            if job.abandoned:
                return
            self._job = None
            self._job_kind = self._job_root = ""
            self._job_vital = self._job_files = False
            self._controls()
            if job.error is not None:
                self.diagnostics.appendPlainText(str(job.error))
                logging.getLogger("flowcodr").error(
                    "Background operation: %s\n%s", job.error, job.trace
                )
                if isinstance(job.error, ApplyError) and job.error.backup:
                    self._last_backup = job.error.backup
                    self.diagnostics.appendPlainText(f"Recovery bundle: {job.error.backup}")
                if failure:
                    failure(job.error)
                else:
                    self._status(str(job.error).splitlines()[0], "error")
            else:
                success(job.value)
            job.deleteLater()
            if not self.busy() and self.status.working and not self._awaiting:
                self._status("Ready")
            self._controls()
            self._catch_up()
            self.host.job_finished(self)

        job.finished.connect(finished)
        self._controls()
        job.start()

    def _catch_up(self):
        """Run the check that a change in the repository asked for while this tab was busy."""
        if self._revalidate_wanted and not self.busy() and self._editing is None:
            self._revalidate_wanted = False
            self.revalidate()
        if self._rescan_wanted and not self.busy():
            self.repos_changed()

    def queued_write(self) -> bool:
        return self._pending is not None and self._pending[6]

    def must_finish(self) -> bool:
        """Work is running that changes files or would be left half done."""
        if self._doing in ("commit", "push"):
            return True
        return self._job is not None and self._job_vital

    def abandon(self) -> list[tuple[Job, str, str]]:
        """Give up reads and previews for good, before the tab or the window closes."""
        self._pending = None
        self._asking = False
        self._revalidate_wanted = False
        self._render_generation += 1
        self.problems.close_jobs()
        self.study.stop()
        ticket, self._ticket_of_build = self._ticket_of_build, None
        if ticket is not None:
            ticket.done = None
            self.host.builds.cancel(ticket)
        jobs = [(job, "local", "") for job in self._render_jobs]
        if self._job is not None:
            jobs.append((self._job, self._job_kind, self._job_root))
        self._render_jobs.clear()
        self._rendering.clear()
        self._job = None
        for job, _, _ in jobs:
            job.token.cancel()
        return jobs

    # repositories

    def engine_ready(self):
        if self.patch and not self.review and not self._applied and not self.busy():
            self.detect()

    def _review_target_matches(self):
        selected = self.repos.currentData()
        return bool(
            self.review
            and selected
            and os.path.normcase(os.path.normpath(selected))
            == os.path.normcase(os.path.normpath(str(self.review.repo.root)))
        )

    def _reset_review_progress(self):
        self._seen.clear()
        self._reviewed.clear()
        self._visited.clear()
        self._all_reviewed_noted = False
        for i in range(len(self.patch.files) if self.patch else 0):
            self._paint_state(i)

    def _invalidate_review(self, message):
        self.review = self.preview = None
        self._render_generation += 1
        self._render_cache.clear()
        self._reset_review_progress()
        self.ack.setChecked(False)
        self.diff.clear(message)
        self._controls()

    def settings_saved(self, new_git: bool):
        """Only another Git can judge a patch differently, so the review stays otherwise."""
        self.confirm_if_reviewed()
        if not new_git or self._applied or self._draft_dirty or not self.patch:
            return
        if self.review:
            self.revalidate(cause="the Git change")
        else:
            self._check_or_scan()

    def _check_or_scan(self):
        if self.target() and not self._needs_target:
            self.check()
        else:
            self.detect()

    def refresh_repos(self, selected=None):
        if self.busy():
            return
        self._refresh_repos(selected or self.repos.currentData(), self._candidates)

    def _refresh_repos(self, selected=None, candidates=()):
        with QSignalBlocker(self.repos):
            self.repos.clear()
            known = {path_key(c.root): c for c in candidates}
            seen, paths = set(), []
            favorite = self.host.projects.is_favorite
            others = sorted(self.host.saved_repos(), key=lambda path: not favorite(path))
            for path in [str(c.root) for c in candidates] + others:
                key = path_key(path)
                if key not in seen:
                    seen.add(key)
                    paths.append(path)
            for path in paths:
                c = known.get(path_key(path))
                self.repos.addItem(path, path)
                index = self.repos.count() - 1
                if c:
                    self.repos.setItemData(index, c.status, ROLE_STATUS)
                    self.repos.setItemData(index, c.branch, ROLE_BRANCH)
                    self.repos.setItemData(
                        index, c.reason or "Check passed", Qt.ItemDataRole.ToolTipRole
                    )
                else:
                    self.repos.setItemData(index, path, Qt.ItemDataRole.ToolTipRole)
            index = -1
            if selected:
                index = next(
                    (
                        i
                        for i in range(self.repos.count())
                        if path_key(self.repos.itemData(i)) == path_key(selected)
                    ),
                    -1,
                )
            self.repos.setCurrentIndex(index)
        self.scan_strip.set_selected(self.repos.currentData() or "")
        if self.review and not self._review_target_matches() and not self._applied:
            self._invalidate_review("Repository changed, check required")
        self.commit_panel.set_target(self._target_name())

    def _target_name(self) -> str:
        path = self.repos.currentData()
        return (Path(path).name or path) if path else ""

    def _flag_repos(self, attention: bool):
        if self.repos.property("attention") != attention:
            self.repos.setProperty("attention", attention)
            self.repos.style().unpolish(self.repos)
            self.repos.style().polish(self.repos)

    def repos_changed(self):
        """The list of repositories is another one, so a patch without a match looks again."""
        self._rescan_wanted = self.busy()
        if self._rescan_wanted:
            return
        if self._needs_target and self.review is None:
            self.detect()
        else:
            self.refresh_repos()

    def _pick_repo(self, path):
        if self.busy() or self._applied:
            return
        index = self.repos.findData(path)
        if index >= 0 and index != self.repos.currentIndex():
            self.repos.setCurrentIndex(index)

    def forget_repos(self, paths):
        if self._applied:
            return
        current = self.repos.currentData()
        if current and any(path_key(p) == path_key(current) for p in paths):
            self.review = None
            self._needs_target = True
            self.ack.setChecked(False)
            current = None
        self._candidates = tuple(
            c for c in self._candidates if not any(path_key(p) == path_key(c.root) for p in paths)
        )
        self._refresh_repos(current, self._candidates)
        self.scan_strip.set_results(
            [
                c
                for c in self.scan_strip.results
                if not any(path_key(p) == path_key(c[0]) for p in paths)
            ],
            current or "",
        )
        self._controls()

    def detect(self):
        if self.busy() or not self.patch or not self.engine or self._draft_dirty or self._applied:
            return
        self.review = self.preview = None
        self._settled = False
        self._misfit = ""
        self.ack.setChecked(False)
        self._flag_repos(False)
        patch, engine, repos = self.patch, self.engine, self.host.saved_repos()
        if not repos:
            self._needs_target = True
            self._status(
                "No repository added",
                "warn",
            )
            self._show_preview()
            self._controls()
            return

        def done(result):
            candidates, landed = result
            self._candidates = candidates
            matches = [c for c in candidates if c.status == "ready"]
            self.diagnostics.appendPlainText(
                "Repository scan:\n" + "\n".join(f"  {c.status:<9} {c.root}" for c in candidates)
            )
            selected = matches[0].root if len(matches) == 1 else None
            # an unsuccessful path match is a hint, never a ready selection
            best = candidates[0] if candidates and not matches else None
            named = best is not None and named_after(patch, best.root)
            if best is not None and (named or best.score > 0):
                selected = best.root
            self._refresh_repos(selected, candidates)
            self.scan_strip.set_results(
                [
                    (str(c.root), Path(c.root).name or str(c.root), c.status, c.reason)
                    for c in candidates
                ],
                self.repos.currentData() or "",
            )
            self._needs_target = len(matches) != 1
            if landed is not None:
                self._refresh_repos(landed[0], candidates)
                self._show_landed(landed[1])
            elif len(matches) == 1:
                self.check()
            elif len(matches) > 1:
                self._flag_repos(True)
                self._status(
                    f"{len(matches)} repositories match, selection required",
                    "warn",
                )
                self._show_preview()
            else:
                applied = [c for c in candidates if c.status == "applied"]
                if len(applied) == 1:
                    self._refresh_repos(applied[0].root, candidates)
                    self.pick_up(Path(applied[0].root))
                    return
                if applied:
                    self._status(
                        f"Already applied in {len(applied)} repositories, selection required",
                        "warn",
                    )
                else:
                    text = (
                        f"Does not match {Path(best.root).name}"
                        if named
                        else "No matching repository"
                    )
                    self._unmatched = text
                    self._mismatch(
                        self._unmatched_text(),
                        candidates[0].reason if candidates else "",
                    )
                    return
                self._show_preview()
                self._look_for_updates()

        def failed(error):
            self._needs_target = True
            self._status(str(error).splitlines()[0], "error")
            self._show_preview()

        def work():
            candidates = engine.detect(repos, patch)
            return candidates, engine.landed_in(candidates, patch)

        noun = "repository" if len(repos) == 1 else "repositories"
        self._run(
            f"Scanning {len(repos)} {noun}…",
            work,
            done,
            failed,
            kind="scan",
        )

    def add_repo(self):
        if self.busy() or self._applied:
            return
        folder = QFileDialog.getExistingDirectory(self, "Add repository")
        if not folder:
            return
        if not self.engine:
            self._status("Git not found", "warn")
            return
        engine = self.engine

        def done(repo):
            if not self.host.remember_repo(repo.root):
                return
            self._refresh_repos(repo.root, self._candidates)
            self.host.repos_changed(self)
            if self._draft_dirty:
                self._status(
                    "Repository selected. Check the edited draft, or discard edits and run Check again.",
                    "warn",
                )
            elif self.patch:
                self.check()
            else:
                self._status(f"Repository added: {repo.root.name}", "ok")

        self._run(
            "Checking the repository…",
            lambda: engine.repo_state(Path(folder)),
            done,
            kind="read",
            root=folder,
        )

    def _repo_changed(self, *_):
        self.scan_strip.set_selected(self.repos.currentData() or "")
        self.commit_panel.set_target(self._target_name())
        self._flag_repos(False)
        if self.busy():
            return
        self._invalidate_review("Repository changed, check required")
        if self._draft_dirty:
            self._status(
                "Repository selected. Check the edited draft, or discard edits and run Check again.",
                "warn",
            )
        else:
            self.check()

    def check(self):
        if self.busy() or not self.engine or not self.patch or self._draft_dirty or self._applied:
            return
        path = self.repos.currentData()
        if not path:
            self._status("No repository selected", "warn")
            return
        self.review = self.preview = None
        self._settled = False
        self._misfit = ""
        self._render_generation += 1
        self._reset_review_progress()
        self._render_cache.clear()
        self.ack.setChecked(False)
        patch, engine, root = self.patch, self.engine, Path(path)
        self.diff.clear("Building the preview…")
        self.diagnostics.setPlainText(
            f"Patch: {self.source.location}\nSHA-256: {patch.digest}\n"
            f"Selected repository: {root}\nBuilding patch preview…"
        )

        def done(review):
            self._accept_review(review)

        def failed(error):
            if isinstance(error, AlreadyApplied):
                self.pick_up(root)
                return
            if isinstance(error, Landed):
                self._show_landed(error.commit)
                return
            with QSignalBlocker(self.repos):
                index = self.repos.currentIndex()
                self.repos.setItemData(index, "failed", ROLE_STATUS)
                self.repos.setItemData(index, str(error), Qt.ItemDataRole.ToolTipRole)
            self.repos.update()
            self._mismatch(str(error).splitlines()[0], str(error), "error")

        self._run(
            "Building the preview…",
            lambda: engine.examine(root, patch),
            done,
            failed,
            kind="read",
            root=root,
        )

    def _show_landed(self, commit: Committed):
        """An old patch: a commit has it, and its files went on since. Only for reading."""
        self._settled = True
        self._needs_target = False
        self._status(f"Already applied in {commit.short}, changed since then", "ok")
        self.diagnostics.appendPlainText(f"Contained in {commit.short}: {commit.subject}")
        self._show_preview()
        self._controls()

    def pick_up(self, root: Path):
        """Pick up a patch that is in the working files but was not committed yet."""
        engine, patch, name = self.engine, self.patch, root.name
        host = self.host

        def work():
            review, plan, committed = engine.pick_up(root, patch)
            applies = host.recorded_applies(root, patch)
            backup = next((a for a in applies if same_patch(a[1], patch)), (0, None))
            commit, ahead = None, 0
            if committed or plan.empty:
                commit = engine.last_commit(root, plan.branch)
                ahead = engine.unpushed(root, plan.branch)[1] if plan.branch else 0
            return review, plan, commit, ahead, backup

        def done(result):
            review, plan, commit, ahead, backup = result
            if commit and not (plan.upstream and ahead):
                self._settled = True
                self._status(
                    f"Already applied and pushed to {plan.upstream}"
                    if plan.upstream
                    else f"Already applied and committed to {plan.branch}",
                    "ok",
                )
                self._show_preview(review)
                return
            self._accept_review(review)
            self._history_id, self._last_backup = backup
            self._applied = True
            self._stage = "committed" if commit else "applied"
            self._plan = plan
            self._commit = commit
            self._ahead = ahead
            self._history = self._mark_history()
            self._show_commit_files(plan)
            self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
            self.commit_panel.show_problem(
                plan.problem or "\n".join(plan.warnings), "error" if plan.problem else "warn"
            )
            self._status(
                f"Already committed to {plan.branch}, {self._unpushed()}"
                if commit
                else "Already applied, not committed"
            )
            self._controls()

        def failed(error):
            self._settled = True
            self._status("Already applied, commit state unknown", "warn")
            self._show_preview()

        self._run(
            f"Checking the commits in {name}…",
            work,
            done,
            failed,
            kind="read",
            root=root,
        )

    def _accept_review(self, review, keep_progress: bool = False):
        self.review, self.preview = review, None
        self._needs_target = False
        self._misfit = ""
        if not keep_progress:
            self.host.save_later(lambda: self.store.used(review.repo.root))
        self.tools.inspectors.refresh()
        # a legacy history entry may name a subfolder; bind the selector to Git's root
        with QSignalBlocker(self.repos):
            index = self.repos.currentIndex()
            self.repos.setItemData(index, str(review.repo.root))
            self.repos.setItemText(index, str(review.repo.root))
            self.repos.setItemData(index, "ready", ROLE_STATUS)
            self.repos.setItemData(index, review.repo.branch_label, ROLE_BRANCH)
            self.repos.setItemData(
                index, review.diagnostics or "Check passed", Qt.ItemDataRole.ToolTipRole
            )
        self.repos.update()
        self._look_for_updates()
        self.host.builds.prepare(review.repo.root)
        self.scan_strip.set_selected(str(review.repo.root))
        self.commit_panel.set_target(self._target_name(), review.repo.branch_label)
        if keep_progress:
            return
        self.diagnostics.appendPlainText(
            f"Repository: {review.repo.root}\nBranch: {review.repo.branch_label}\n"
            f"{review.diagnostics or 'Forward check passed and the reverse check did not apply.'}"
        )
        if review.dirty:
            self.diagnostics.appendPlainText(
                "Files with uncommitted changes before the patch: " + ", ".join(review.dirty)
            )
        name = review.repo.root.name or str(review.repo.root)
        count = len(review.patch.files)
        files = "file" if count == 1 else "files"
        self._status(
            f"Matches {name} on {review.repo.branch_label}, {count} {files} to review"
            + (", Git warnings in the log" if review.diagnostics else ""),
            "warn" if review.diagnostics else "info",
        )
        self._ready_shown = True
        self._look_for_hazards()
        self._look_for_leaks()
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self.study.start()
        rows = self._visible_rows()
        item = self.files.item_of(rows[0] if rows else 0)
        if self.files.currentItem() == item:
            self._file_changed(item, None)
        else:
            self.files.setCurrentItem(item)

    def _look_for_updates(self):
        if self.target() and self.shows_updates():
            self.host.look_for_updates(self.target())

    def shows_updates(self) -> bool:
        return not self._settled and self._stage in ("review", "applied")

    def updates_changed(self, state: UpdateState):
        """A result from the server arrived for the selected repository."""
        self._controls()
        if self.busy() or self._applied or self._settled or not state.behind:
            return
        news = f"{state.missing} behind {state.upstream}"
        if self.review:
            if self._ready_shown:
                self._status(f"Matches {state.name}, {news}")
                self._ready_shown = True
        else:
            self._status(f"Does not match {state.name}, {news}", "warn")
            self._offer_agent(self._misfit)
            if self.preview is None:
                self._show_preview()

    def _mismatch(self, text: str, problem: str, tone: str = "warn"):
        """The patch does not fit. New commits on the server are the usual reason, so the
        result waits for the answer while the server is asked."""
        self._look_for_updates()
        if self.target() and self.host.update_running(self.target()):
            self._misfit = problem or text
            name = Path(self.target()).name
            self._status(f"Checking {name} for updates…", "busy")
            self._awaiting = text, tone
            self._show_preview()
            return
        self._status(text, tone)
        self._offer_agent(problem)
        self._show_preview()

    def _unmatched_text(self) -> str:
        waiting = self.host.earlier_open_patch(self)
        self._unmatched_shown = self._unmatched + (f", waiting for {waiting}" if waiting else "")
        return self._unmatched_shown

    def refresh_waiting(self):
        """An earlier patch found its repository or closed, so this one may not wait for it."""
        shown = self._unmatched_shown
        if not shown or self.busy():
            return
        if self._awaiting and self._awaiting[0] == shown:
            self._awaiting = self._unmatched_text(), self._awaiting[1]
        elif self.status.label.toolTip() == shown and self._unmatched_text() != shown:
            self._status(self._unmatched_shown, self.status.tone)
            self._offer_agent(self._misfit)

    def update_check_ended(self):
        """The server had nothing new, could not be asked, or is not asked any more."""
        if self._awaiting and not self.busy() and not self.host.update_running(self.target()):
            text, tone = self._awaiting
            self._status(text, tone)
            self._offer_agent(self._misfit)

    def _show_update_button(self, locked: bool):
        root = self.target()
        state = self.host.update_state(root)
        running = self.host.update_running(root)
        shown = bool(
            root
            and self.host.checks_updates(root)
            and self.shows_updates()
            and (state.status != "untracked" if state else running)
        )
        self.update_button.setVisible(shown)
        if not shown:
            return
        enabled = not locked and not self._draft_dirty
        if running and (state is None or not state.behind):
            status, icon, text, tip = "busy", "refresh", "Checking…", "Asking the server"
            enabled = False
        elif state.status == "behind":
            status, icon, text = "behind", "save", f"Update  {state.behind}"
            tip = f"{state.missing} on {state.upstream} that you don't have. Click to update:\n"
            tip += "\n".join(f"  {c.subject} ({c.author})" for c in state.commits[:8])
        elif state.status == "diverged":
            status, icon, text = "diverged", "branch", "Not in sync"
            tip = f"{state.branch} and {state.upstream} both have new commits. Click for details."
        elif state.status == "failed":
            status, icon, text = "failed", "alert", "Not checked"
            tip = f"{state.problem} Click to try again."
        else:
            status, icon, text = "current", "check", "Up to date"
            tip = f"{state.branch} has everything from {state.upstream}. Click to check again."
        self.update_button.setEnabled(enabled)
        self.update_button.setToolTip(tip)
        self.update_button.setText(f" {text}")
        if self.update_button.property("state") != status:
            self.update_button.setProperty("state", status)
            tone = {"behind": "warn", "diverged": "warn", "current": "ok"}.get(status, "dim")
            self.update_button.setIcon(icons.icon(icon, tone))
            self.update_button.style().unpolish(self.update_button)
            self.update_button.style().polish(self.update_button)

    def _update_clicked(self):
        state = self.host.update_state(self.target())
        if state is None or self.busy():
            return
        if state.status == "behind":
            self.update_repository(state)
        elif state.status == "diverged":
            self.host.explain_update(state)
        else:
            self.host.look_for_updates(self.target(), force=True, prompts=True)

    def update_repository(self, state: UpdateState):
        """The Update button: bring the branch forward, then check the patch again."""
        if self.busy() or self._editing is not None or self._draft_dirty or not self.engine:
            return

        def then():
            self._doing = ""
            self.apply_button.setMinimumWidth(0)
            if self._applied:
                self._status(f"Updated to {state.upstream}", "ok")
                self.look_outside(force=True)
            elif self.review:
                self.revalidate(cause="the update")
            else:
                self.check()
            return True

        self._install_update(state, then)

    def _install_update(self, state: UpdateState, then):
        engine = self.engine
        self._begin("update")

        def done(result: Updated):
            commits = "1 commit" if result.commits == 1 else f"{result.commits} commits"
            files = "1 file" if result.files == 1 else f"{result.files} files"
            note = f"\nUpdated {result.branch} to {result.upstream}: {commits}, {files}."
            if result.submodules:
                note += "\nSubmodules have new versions and were not updated: " + ", ".join(
                    result.submodules
                )
            self.diagnostics.appendPlainText(note)
            self.host.repository_updated(self, state)
            then()

        def failed(error):
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)
            self.host.look_for_updates(state.root, force=True)

        return self._run(
            f"Updating {state.name} to {state.upstream}…",
            lambda: install_update(engine, state),
            done,
            failed,
            kind="write",
            root=state.root,
        )

    def _with_update_check(self, kind: str, proceed):
        """Make sure the repository is up to date, or that the user knows it is not.

        `proceed` gets the reason to hold back a commit or push, or nothing."""
        host, root = self.host, self.review.repo.root
        if not self._doing:
            self._ticket = host.next_ticket()
        decision = host.update_decision(root)
        if not host.checks_updates(root) and not decision:
            return proceed("")
        state = host.recent_update_state(root)
        if state is not None:
            return self._decide_update(kind, state, "", decision, proceed)
        engine, patch = self.engine, self.patch

        def work():
            found = check_updates(engine, root, prompts=True)
            outlook = ""
            if found.status == "behind" and found.paths & set(patch.paths):
                try:
                    outlook = forecast(engine, found, patch)
                except (PatchError, OSError) as exc:
                    logging.getLogger("flowcodr").warning("Update forecast: %s", exc)
            return found, outlook

        def done(result):
            host.store_update_state(result[0])
            self._decide_update(kind, *result, "", proceed)

        def failed(error):
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)

        self._begin("check")
        return self._run(
            f"Checking {root.name} for updates…", work, done, failed, kind="check", root=root
        )

    def _decide_update(self, kind: str, state: UpdateState, outlook: str, choice: str, proceed):
        host = self.host
        asked = ("behind",) if kind == "commit" else ("behind", "diverged", "failed")
        held = f"{state.missing} behind {state.upstream}" if state.behind else ""
        if state.status not in asked:
            return proceed(held)
        if not choice and host.update_waived(kind, state):
            choice = "skip"
        if state.detail:
            self.diagnostics.appendPlainText(f"\nUpdate check: {state.detail}")
        if not choice:
            self._ask_about_update(
                kind,
                [(state, outlook, sorted(state.paths & set(self.patch.paths)))],
                lambda answer: self._decide_update(kind, state, outlook, answer, proceed),
            )
            return True
        if choice == "cancel":
            self._status("Apply cancelled" if kind == "apply" else "Commit cancelled")
            self._chain_end(False)
            return False
        if choice == "retry":
            return self._with_update_check(kind, proceed)
        if choice == "update" and state.status == "behind":
            return self._install_update(state, lambda: proceed(""))
        host.waive_update(kind, state)
        return proceed(held)

    def _ask_about_update(self, kind: str, items: list, answered):
        """One question at a time: another patch may already be asking."""
        self._asking = True
        if self.host.asking:
            QTimer.singleShot(
                100, lambda: self._asking and self._ask_about_update(kind, items, answered)
            )
            return
        try:
            choice, stop = self.host.ask_update(kind, items)
        finally:
            self._asking = False
        if stop and choice != "cancel":
            self.host.set_checks_updates([items[0][0].root], False)
        answered(choice)
        self._catch_up()
        self.host.job_finished(self)

    def waits_before(self, other) -> bool:
        """Whether this patch was started before the other one and is not through yet."""
        return bool(self._doing) and 0 < self._ticket < other._ticket

    def checks_before_writing(self) -> bool:
        return self._doing in ("check", "test", "build")

    def revalidate(self, failure: str = "", cause: str = "the other change", note: str = ""):
        """Check again after the repository changed. Review marks stay when every file is as
        it was reviewed or as another patch from this window left it. `failure` is why an
        apply stopped before it changed anything."""
        if self._applied or self._draft_dirty or not self.patch or not self.engine:
            return
        if self.busy() or self._editing is not None:
            self._revalidate_wanted = True
            return
        if not self.review:
            if self._needs_target:
                self.detect()
            return
        review, engine, root = self.review, self.engine, self.review.repo.root
        known = self.host.known_states(root)

        def done(fresh):
            if still_reviewed(review, fresh, known) and self.review is review:
                acknowledged = self.ack.isChecked() or bool(failure)
                moved = {
                    i for i in range(len(fresh.patch.files)) if review.pair(i) != fresh.pair(i)
                }
                for key in [k for k in self._render_cache if k[0] in moved]:
                    del self._render_cache[key]
                self._accept_review(fresh, keep_progress=True)
                with QSignalBlocker(self.ack):
                    self.ack.setChecked(acknowledged)
                stale = self._active_render is not None or not self.diff.rendered.left
                item = self.files.currentItem()
                if item is not None and (stale or self._current in moved):
                    self._render_generation += 1
                    self._file_changed(item)
                if failure:
                    self._status(f"Not applied: {failure}", "warn")
                    return
                self._status(note or f"Still matches after {cause}, review kept", "ok")
                return
            started = bool(self._reviewed)
            self._render_generation += 1
            self._render_cache.clear()
            self._reset_review_progress()
            self.ack.setChecked(False)
            self._accept_review(fresh)
            if started:
                self._status(f"Files changed in {root.name}, review reset", "warn")

        def failed(error):
            if isinstance(error, AlreadyApplied):
                self._invalidate_review("Already applied")
                self.pick_up(root)
                return
            self._invalidate_review("No preview")
            self._needs_target = True
            self._mismatch(misfit_text(error), str(error))

        self._run(
            f"Checking {root.name} again…",
            lambda: engine.review(root, review.patch),
            done,
            failed,
            kind="read",
            root=root,
        )

    # patch loading

    def refresh_preview(self):
        """Look the files up again after the setting for the bundled copies changed."""
        if isinstance(self.preview, Preview) and not self.busy():
            page = self.tabs.currentIndex()
            self._show_preview()
            self.tabs.setCurrentIndex(page)

    def _notes_in_use(self):
        return self.source.notes if self.host.option("use_reports") else self.source.plain

    def _show_notes_tab(self):
        notes = self.notes
        title = notes.title if notes else ""
        self.note_title.setText(title)
        self.note_title.setVisible(bool(title))
        required = notes.required if notes else 0
        self.tabs.setTabIcon(
            TAB_NOTES,
            icons.icon("alert" if required else "notes", "warn" if required else "signal"),
        )
        self.tabs.setTabText(TAB_NOTES, f"Notes  {required}" if required else "Notes")
        self.tabs.setTabVisible(TAB_NOTES, bool(notes and notes.from_report))
        self.name_pages()

    def name_pages(self):
        """The tooltip of every page has its hotkey, which depends on the pages before it."""
        number = 0
        for i in range(self.tabs.count()):
            if self.tabs.isTabVisible(i):
                number += 1
                page = self.tabs.widget(i)
                if isinstance(page, Inspector):
                    name = " ".join(("Inspector", page.heading())).strip()
                else:
                    name = "Notes" if i == TAB_NOTES else self.tabs.tabText(i)
                self.tabs.setTabToolTip(i, page_tip(name, number))

    def switch_inspector(self):
        self.tools.inspectors.toggle()

    def reports_switched(self):
        """Reports were switched on or off in the settings. A message of the user stays."""
        notes = self._notes_in_use()
        if notes == self.notes:
            return
        before = self.notes.commit if self.notes else ""
        message = self.commit_panel.message()
        self.notes = notes
        self.commit_panel.set_message(notes.commit if notes else "")
        if self._stage != "review" or (message.strip() and message != before):
            self.commit_panel.editor.setPlainText(message)
        self.notes_view.show_notes(notes)
        self._show_notes_tab()

    def _loaded(self, patch, scan: bool = True):
        edited = self.patch is not None
        self.patch = patch
        self.review = self.preview = None
        self._settled = False
        self._misfit = ""
        self._render_generation += 1
        self._current = -1
        self._applied = False
        self._stage = "review"
        self._draft_dirty = False
        self._render_cache.clear()
        self._reset_review_progress()
        self.ack.setChecked(False)
        self.patch_label.setText(patch.name)
        self.patch_label.setToolTip(f"{self.source.location}\nSHA-256 {patch.digest}")
        origin = self.source.archive.name if self.source.archive else ""
        self.origin.setText(origin)
        self.origin.setVisible(bool(origin))
        self.origin.setToolTip(self.source.location)
        binary_count = sum(f.binary for f in patch.files)
        files = "file" if len(patch.files) == 1 else "files"
        summary = f"{len(patch.files)} {files}"
        if binary_count < len(patch.files):
            summary += " &nbsp;&nbsp; " + counts_html(
                sum(f.removed for f in patch.files), sum(f.added for f in patch.files)
            )
        if binary_count:
            summary += f" &nbsp;&nbsp; {binary_count} binary"
        self.summary.setText(summary)
        self._show_notes_tab()
        with QSignalBlocker(self.file_filter):
            self.file_filter.clear()
        self._show_filter()
        self.files.show_patch(patch, self.study.first_order(), self.host.review_order)
        self._show_commit_files()
        self._load_source()
        self.diagnostics.appendPlainText(
            f"\nPatch: {self.source.location}\nSHA-256: {patch.digest}"
        )
        for warning in self.notes.warnings if self.notes else ():
            self.diagnostics.appendPlainText(warning)
        self.diff.clear("No preview")
        self._show_file_header(None, "No preview")
        self._refresh_repos(self.repos.currentData() or self.source.root, self._candidates)
        self.tools.patch_loaded(patch, edited)
        if not scan:
            pass
        elif self.engine and self.source.root and self.target():
            self.check()
        elif self.engine:
            self.detect()
        elif self.host.git_missing():
            self._status("Git not found", "warn")
            self._show_preview()
        else:
            self._status("Looking for Git…", "busy")
        self._controls()

    def _show_commit_files(self, plan: CommitPlan | None = None):
        if not self.patch:
            return
        rows = [(change.kind, change.path) for change in self.patch.files]
        marks = {}
        if plan:
            for path in plan.dirty:
                marks[path] = "had local edits"
            for path in plan.edited:
                marks[path] = "changed after apply"
            for path in plan.ignored:
                marks[path] = "ignored, not committed"
        self.commit_panel.show_files(rows, marks)

    def _page_changed(self, index: int):
        comparing = index == TAB_COMPARE
        self.view_bar.setVisible(comparing)
        self.steps_bar.setVisible(comparing)
        self._controls()
        if index == TAB_SOURCE and self._source_wanted:
            self._fill_source()
            self._controls()

    def _load_source(self):
        """The text of the patch is only shown once somebody looks at it."""
        self._source_wanted = True
        self._source_editing = self._draft_editable = False
        if self.tabs.currentIndex() == TAB_SOURCE:
            self._fill_source()

    def _fill_source(self):
        self._source_wanted = False
        self._source_loading = True
        try:
            raw = self.patch.data
            self._draft_editable = len(raw) <= 512 * 1024 and b"\r" not in raw
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", "replace")
                self._draft_editable = False
            preview = text[: 2 * 1024 * 1024].replace("\r\n", "\n")
            visible = display_text(preview)
            escaped = visible != preview
            limited = len(raw) > 2 * 1024 * 1024 or len(visible) > 2 * 1024 * 1024
            self.source_view.setPlainText(visible[: 2 * 1024 * 1024])
            self._draft_editable = (
                self._draft_editable
                and not escaped
                and self.source_view.toPlainText().encode("utf-8") == raw
            )
            self.source_view.setReadOnly(True)
            self.source_note.setText(
                "Preview truncated at 2 MiB"
                if limited
                else "Read-only: control characters are shown as ⟦U+…⟧"
                if escaped
                else ""
                if self._draft_editable
                else "Read-only: only UTF-8 patches with LF line endings up to 512 KiB can be edited"
            )
            self.source_note.setVisible(bool(self.source_note.text()))
        finally:
            self._source_loading = False

    # review navigation

    def _visible_rows(self) -> list[int]:
        """The numbers of the files on the list, in the order in which they are read."""
        return self.files.shown()

    def _paint_state(self, index: int):
        state = "reviewed" if index in self._reviewed else "seen" if index in self._seen else "new"
        self.files.set_state(index, state)

    def study_arrived(self):
        """The list is sorted for real now. Somebody who did not begin yet starts at its top."""
        began = self._reviewed or len(self._seen) > 1 or self._visited.get(self._current)
        self.files.show_study(self.study.study, self.host.review_order)
        first = next(iter(self._visible_rows()), -1)
        if self.review and not began and not self._applied and first not in (-1, self._current):
            self._select_file(first)
        self.update_next_label()

    def next_finding(self):
        if self.can_read():
            self.study.step()

    def _mark_section(self, files: tuple[int, ...]):
        """Mark every file of a section, or take it back when all of them are marked."""
        wanted = not all(index in self._reviewed for index in files)
        for index in files:
            if (index in self._reviewed) != wanted:
                self._set_reviewed(index, wanted)

    def _set_reviewed(self, index: int, reviewed: bool):
        if not self.review or not self.patch:
            return
        if reviewed:
            self._reviewed.add(index)
        else:
            self._reviewed.discard(index)
            self._visited.pop(index, None)
        self._paint_state(index)
        if index == self._current:
            with QSignalBlocker(self.mark_button):
                self.mark_button.setChecked(reviewed)
        self._update_review_progress()
        total = len(self.patch.files)
        if self.host.option("confirm_when_reviewed"):
            if not reviewed:
                self.ack.setChecked(False)
            self.confirm_if_reviewed()
        if len(self._reviewed) == total and not self._all_reviewed_noted:
            self._all_reviewed_noted = True
            if total > 1 and self.status.tone in ("ok", "info"):
                self._status(f"All {total} files reviewed")
        self.update_next_label()
        self.changed.emit()

    def confirm_if_reviewed(self):
        """Tick the confirmation for the user once every change was on screen, if they opted in."""
        if (
            self.host.option("confirm_when_reviewed")
            and self.all_reviewed()
            and self._review_target_matches()
            and not self._applied
            and not self._draft_dirty
            and self._editing is None
        ):
            self.ack.setChecked(True)

    def _toggle_mark(self):
        if self.review and self._current >= 0:
            self._set_reviewed(self._current, self._current not in self._reviewed)

    def _change_visited(self, change_index: int):
        if not self.review or self._current < 0 or self._switching:
            return
        visited = self._visited.setdefault(self._current, set())
        visited.add(change_index)
        if len(visited) >= len(self.diff.changes) and self._current not in self._reviewed:
            self._set_reviewed(self._current, True)

    def _show_file_header(self, change, message: str = ""):
        if change is None:
            self.kind_badge.hide()
            self.file_dir.setText(message)
            self.file_title.setText("")
            return
        path = PurePosixPath(change.path)
        icon, tone = KIND_ICONS.get(change.kind, KIND_ICONS["Modified"])
        self.kind_badge.show_icon(icon, tone)
        self.kind_badge.setToolTip(change.kind)
        self.kind_badge.setAccessibleName(change.kind)
        self.kind_badge.show()
        folder = str(path.parent)
        self.file_dir.setText(folder if folder != "." else "")
        self.file_dir.setToolTip(change.path)
        title = path.name
        if change.kind in ("Renamed", "Copied") and change.old:
            title += f"   ← {change.old}"
        self.file_title.setText(title)
        self.file_title.setToolTip(change.path)

    def _file_changed(self, current, previous=None):
        if not current or not self.patch:
            return
        index = current.data(0, ROLE_INDEX)
        change = self.patch.files[index]
        self._current = index
        start, self._pending_start = self._pending_start, "first"
        self._show_file_header(change)
        with QSignalBlocker(self.mark_button):
            self.mark_button.setChecked(index in self._reviewed)
        self._controls()
        if not self.view:
            self.diff.clear("No preview")
            return
        encoding = self.encoding.currentText()
        key = (index, encoding)
        self._render_generation += 1
        if key in self._render_cache:
            self._active_render = None
            self._show_rendered(index, self._render_cache[key], start)
            self._prefetch(index)
            return
        generation, view = self._render_generation, self.view
        self.diff.clear("Preparing comparison…", keep_picture=True)

        def shown(job):
            if generation != self._render_generation or self.view is not view:
                return
            self._active_render = None
            if job.error is not None:
                logging.getLogger("flowcodr").error("Render: %s\n%s", job.error, job.trace)
                self.diagnostics.appendPlainText(str(job.error))
                if not self._applied:
                    self.review = None
                    self.ack.setChecked(False)
                self.diff.clear("Comparison failed")
                self._status(str(job.error).splitlines()[0], "error")
                self._controls()
                return
            self._show_rendered(index, job.value, start)
            self._prefetch(index)

        self._active_render = self._render(key, shown)

    def _render(self, key, shown=None) -> Job:
        """Compare one file in the background. `shown` gets the job when somebody waits for it."""
        running = self._rendering.get(key)
        if running is not None and running.view is self.view:
            running.waiting = shown
            running.turn.urgent = True
            return running
        index, encoding = key
        view, turn = self.view, Turn(shown is not None)

        def compared():
            return prepared(helpers.compare(self._work(view, index, encoding), turn))

        job = Job(compared, self)
        job.view, job.turn, job.waiting = view, turn, shown
        self._rendering[key] = job
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            if self._rendering.get(key) is job:
                del self._rendering[key]
            job.deleteLater()
            if job.error is None and self.view is job.view:
                self._cache(key, job.value)
            if job.waiting is not None:
                job.waiting(job)

        job.finished.connect(finished)
        job.start()
        return job

    @staticmethod
    def _work(view, index: int, encoding: str) -> Comparison:
        if isinstance(view, Preview):
            return view.comparison(index, encoding)
        return Comparison.of(view, index, encoding)

    def _show_page(self, page: int):
        """Another page of a PDF, another size of an icon or another frame."""
        view, index, encoding = self.view, self._current, self.encoding.currentText()
        rendered = self.diff.rendered
        if view is None or index < 0 or rendered.picture is None:
            return

        def work():
            wanted = dataclasses.replace(self._work(view, index, encoding), page=page)
            return drawn(helpers.pictures(wanted), draw_svg)

        job = Job(work, self)
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Page %s: %s", page + 1, job.error)
            elif self.diff.rendered is rendered and self.diff.shows_picture:
                self.diff.picture.show_pictures(job.value, page)

        job.finished.connect(finished)
        job.start()

    def _image_loader(self):
        """Images of the patch first, then files of the selected repository."""
        return Comparison.of(self.review, self._current, "Auto").picture

    def _update_raw_button(self):
        markdown = bool(self.patch and self._current >= 0) and is_markdown(
            self.patch.files[self._current].path
        )
        editing = self._editing is not None
        picture = not markdown and not editing and self.diff.has_forms
        available = picture or (markdown and (editing or self.diff.rendered.formatted is not None))
        icon = "code" if picture else "markdown"
        if self.raw_button.property("picture") != icon:
            self.raw_button.setProperty("picture", icon)
            self.raw_button.setIcon(icons.icon(icon))
        self.raw_button.setEnabled(available)
        self.whitespace_button.setEnabled(not self.diff.other_form or editing)

    def show_raw_markdown(self, raw: bool):
        with QSignalBlocker(self.raw_button):
            self.raw_button.setChecked(raw)
        if raw != self.diff.raw_text:
            visited = self._visited.pop(self._current, set())
            self._switching = True
            try:
                self._visited[self._current] = self.diff.set_raw_text(raw, visited)
            finally:
                self._switching = False
            if self.diff.change_index >= 0:
                self._change_visited(self.diff.change_index)
        self._show_edit_preview()
        self._update_raw_button()
        self.tools.refresh()
        self.update_next_label()

    def show_line(
        self, path: str, line: int, after=True, column: int = -1, length: int = 0, then=None
    ):
        """Show a line of any file of the patch in the comparison. `then` runs once it is
        on screen."""
        index = self.index_of(path, after)
        if index < 0 or not self.view or self._editing is not None:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self._pending_line = (line, after, column, length, then)
        if index == self._current and self._active_render is None:
            self._go_to_pending_line()
            return
        self.files.reveal(index)
        self._select_file(index)

    def _go_to_pending_line(self):
        wanted, self._pending_line = self._pending_line, None
        if wanted is None:
            return
        if self.diff.other_form and self.diff.has_forms:
            self.host.set_raw_markdown(True)
        line, after, column, length, then = wanted
        self.diff.show_line(line, after, column, length)
        if then is not None:
            then()

    def _cache(self, key, rendered):
        # keep a small bounded cache rather than a second full patch in memory
        if key not in self._render_cache and len(self._render_cache) >= 8:
            self._render_cache.pop(next(iter(self._render_cache)))
        self._render_cache[key] = rendered
        weights = {k: r.picture.weight for k, r in self._render_cache.items() if r.picture}
        for old in list(weights):
            if old == key or sum(weights.values()) <= PICTURE_CACHE:
                break
            del self._render_cache[old], weights[old]

    def _show_rendered(self, index, rendered, start="first"):
        change = self.patch.files[index]
        counts = None if change.binary else (change.removed, change.added)
        self.diff.old_label.setText("Current file" if self.review else "Before patch")
        self.diff.show_render(rendered, counts, start)
        self._seen.add(index)
        if not self.diff.changes:
            self._set_reviewed(index, True)
        self._update_raw_button()
        self.tools.refresh()
        self.study.show()
        self._go_to_pending_line()
        self._paint_state(index)
        self._controls()

    def _prefetch(self, index):
        """Have the next file ready before somebody asks for it."""
        if not self.view or not self.patch or self._rendering:
            return
        if self.host.current_tab() is not self:
            # it happens once the tab is shown
            return
        rows = self._visible_rows()
        following = next(iter(rows[rows.index(index) + 1 :]), None) if index in rows else None
        key = (following, self.encoding.currentText())
        if following is not None and key not in self._render_cache:
            self._render(key)

    def came_to_front(self):
        """What a tab behind the others leaves undone."""
        if self._current >= 0 and not self._render_jobs:
            self._prefetch(self._current)

    def _select_file(self, index: int, start: str = "first"):
        item = self.files.item_of(index)
        if item is None:
            return
        self._pending_start = start
        if self.files.currentItem() is item:
            self._file_changed(item)
        else:
            self.files.setCurrentItem(item)
        self._pending_start = "first"

    def _step_file(self, direction: int, start: str = "first"):
        rows = self._visible_rows()
        if not rows or not self.patch:
            return False
        if self._current in rows:
            position = rows.index(self._current) + direction
        else:
            position = 0 if direction > 0 else len(rows) - 1
        wrapped = position < 0 or position >= len(rows)
        if wrapped and direction > 0 and self.host.continue_review(self):
            return False
        self._select_file(rows[position % len(rows)], start)
        return wrapped

    def _step_change(self, direction: int):
        if not self.can_read() or self._active_render is not None:
            return
        rows = self._visible_rows()
        if self.diff.changes and (not self.diff.at_edge(direction) or len(rows) <= 1):
            if self.diff.at_edge(direction) and direction > 0 and self.host.continue_review(self):
                return
            self.diff.navigate(direction)
            return
        if len(rows) <= 1:
            if direction > 0:
                self.host.continue_review(self)
            return
        wrapped = self._step_file(direction, "first" if direction > 0 else "last")
        if wrapped:
            self._status(
                "Continued at the first file" if direction > 0 else "Continued at the last file"
            )

    def step_change(self, direction: int):
        """The hotkeys stay in the file on screen and start over at its end."""
        if self.tabs.currentIndex() == TAB_BUILD:
            self.problems.step(direction)
            return
        if not self.can_read() or self._active_render is not None:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        count = len(self.diff.changes)
        if not count:
            self.host.notice.say("No changes")
            return
        wrapped = self.diff.at_edge(direction)
        self.diff.navigate(direction)
        if wrapped and count == 1:
            self.host.notice.say("Only change")
        elif wrapped:
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def look_on(self, direction: int):
        """The quick way through a file: what is not on screen yet, a screen at a time."""
        if not self.can_read() or self._active_render is not None:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        state = self.diff.look_on(direction)
        if not state:
            self.host.notice.say("No changes")
        elif state == COMPLETE:
            self.host.notice.say("All changes visible", "check")
        elif state == WRAPPED:
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def _go_beside(self, direction: int):
        """The file above or below in the list, which has an end at both sides."""
        rows = self._visible_rows()
        if self._editing is not None or self._current not in rows:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        at = rows.index(self._current) + direction
        if 0 <= at < len(rows):
            self._select_file(rows[at])

    def step_file(self, direction: int):
        rows = self._visible_rows()
        if not rows or not self.patch:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        if len(rows) == 1 and self._current in rows:
            self.host.notice.say("Only file")
        elif self._current == rows[-1 if direction > 0 else 0]:
            self._select_file(rows[0 if direction > 0 else -1])
            self.host.notice.say("First file" if direction > 0 else "Last file", "wrap")
        else:
            self._step_file(direction)

    def _next_label(self) -> str:
        """Where the Next button leads from here. Mirrors _step_change."""
        if self.diff.changes and not self.diff.at_edge(1):
            return "Next change"
        rows = self._visible_rows()
        if self._current in rows and self._current != rows[-1]:
            return "Next file"
        return "Next patch" if self.host.next_patch(self) else "Back to start"

    def update_next_label(self):
        label = self._next_label() if self.view and self.patch else NEXT_LABELS[0]
        if self.next_change.text().strip() != label:
            self.next_change.setText(f" {label}")
            # the button leads through all files, the plain hotkeys stay in one
            keys = {"Next change": "next_change", "Next file": "next_file"}.get(label, "next_step")
            hint(self.next_change, Hint(label, keys))

    def start_review(self):
        """Continue here after the previous patch: first unreviewed file, first change."""
        rows = [i for i in self._visible_rows() if i not in self._reviewed] or self._visible_rows()
        if rows:
            self._select_file(rows[0])
        self.diff.setFocus()

    def _encoding_changed(self, *_):
        item = self.files.currentItem()
        if item is not None:
            self._file_changed(item)

    def _filter_files(self, text):
        if not self.patch:
            return
        self.files.search(text)

    def _filter_accept(self):
        rows = self._visible_rows()
        if rows:
            self._select_file(rows[0])
            self.files.setFocus()

    def set_page(self, index: int):
        """The shown pages count from 0, because Notes is only there with a report."""
        shown = [i for i in range(self.tabs.count()) if self.tabs.isTabVisible(i)]
        if index < len(shown):
            self.tabs.setCurrentIndex(shown[index])

    def focus_filter(self):
        self._show_filter(True)
        self.file_filter.setFocus()
        self.file_filter.selectAll()

    def focus_find(self):
        page = self.tools.inspectors.current()
        if page is not None:
            page.focus_find()
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        chosen = self.diff.focused_editor().textCursor().selectedText()
        if chosen.strip() and len(chosen) < 200 and "\u2029" not in chosen:
            self.find_text.setText(chosen)
        self._show_find(True)
        self.find_text.setFocus()
        self.find_text.selectAll()

    def switch_find_scope(self):
        """The hotkey opens the search for all files, and changes back while it is open."""
        shown = self.find_text.isVisible()
        self.focus_find()
        if self.find_text.isVisible():
            self.find_all_button.setChecked(not (shown and self.find_all_button.isChecked()))

    def _show_find(self, shown: bool):
        self.find_text.setVisible(shown)
        self.find_all_button.setVisible(shown)
        self.find_button.setVisible(not shown)
        self._name_scope()

    def _name_scope(self):
        everywhere = self.find_all_button.isChecked()
        self.find_text.setPlaceholderText("Find in all files" if everywhere else "Find in file")

    def _scope_changed(self, everywhere: bool):
        self.host.set_find_scope(everywhere)
        self._name_scope()
        self._forget_hits()
        if self.find_text.isVisible():
            self.find_text.setFocus()

    def _close_find(self):
        self.find_text.clear()
        self._show_find(False)
        self.diff.setFocus()

    def _show_filter(self, wanted: bool = False):
        """A short list needs no filter. The hotkey brings it for any list."""
        many = bool(self.patch) and len(self.patch.files) >= FILTER_FROM
        self.file_filter.setVisible(wanted or many or bool(self.file_filter.text()))

    def _find(self):
        text = self.find_text.text()
        back = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        everywhere = self.find_all_button.isChecked()
        if not everywhere and (self.diff.other_form or self.encoding.currentIndex() > 0):
            # what is on screen is not the text of the file
            self._show_missing(bool(text) and not self.diff.find(text, back))
            return
        self._find_matches(text, back, None if everywhere else self._current)

    def _forget_hits(self, *_):
        self._hits, self._hit = None, -1
        self.tools.drop("find")
        self.find_text.set_note("")
        self._show_missing(False)

    def _find_matches(self, text: str, back: bool, only: int | None):
        """Enter goes from match to match. The first time the files are searched, in the
        background."""
        view, patch = self.view, self.patch
        if not text or view is None or patch is None or self._editing is not None:
            return
        place = view, only
        if self._hits is not None and self._hits[0] == place:
            self._step_hit(back)
            return
        self._hits, self._hit = None, -1
        workspace = self.tools.workspace()

        def done(hits):
            if self.view is view and self.find_text.text() == text:
                self._hits = place, hits
                self._step_hit(back)

        def failed(problem):
            self._status(f"Search failed: {problem}", "error")

        self.tools.run("find", lambda: find_matches(workspace, patch, text, only), done, failed)

    def _step_hit(self, back: bool):
        hits = self._hits[1]
        self._show_missing(not hits)
        if not hits:
            self.find_text.set_note("")
            return
        before = self._hit
        if before < 0:
            # the search starts where the reader is
            here = self._current, self.diff.line_number(True)
            self._hit = bisect_left([(hit.file, hit.line) for hit in hits], here)
            self._hit = (self._hit - back) % len(hits)
        else:
            self._hit = (before + (-1 if back else 1)) % len(hits)
            if len(hits) > 1 and (self._hit < before) != back:
                self.host.notice.say("Last match" if back else "First match", "wrap")
        hit = hits[self._hit]
        more = "+" if len(hits) >= MAX_HITS else ""
        files = len({hit.file for hit in hits})
        self.find_text.set_note(
            f"{self._hit + 1:,} / {len(hits):,}{more}",
            f"{len(hits):,}{more} matches" + (f" in {files:,} files" if files > 1 else ""),
        )
        self.show_line(
            hit.path, hit.line, hit.after, hit.column, hit.length, self.find_text.setFocus
        )

    def _show_missing(self, missing: bool):
        self.find_text.setToolTip("No match" if missing else "")
        self.find_text.setProperty("missing", missing)
        self.find_text.style().unpolish(self.find_text)
        self.find_text.style().polish(self.find_text)

    def show_whitespace(self, visible: bool):
        with QSignalBlocker(self.whitespace_button):
            self.whitespace_button.setChecked(visible)
        for editor in self.diff.editors():
            editor.show_whitespace(visible)

    def set_code_font(self, size: int, family: str):
        self.problems.set_code_font(size, family)
        views = (self.diff.formatted, self.edit_preview, self.result_editor)
        for editor in (*self.diff.editors(), *views):
            editor.set_code_font(size, family)

    # files

    def _current_file(self) -> tuple[Path, int] | None:
        if not self.patch or self._current < 0:
            return None
        root = self.repos.currentData()
        if not root:
            return None
        change = self.patch.files[self._current]
        after_side = self._applied and change.new is not None
        relative = change.new if after_side else (change.old or change.new)
        line = self.diff.line_number(after_side)
        return Path(root).joinpath(*relative.split("/")), line

    def _open_in_editor(self):
        page = self.tools.inspectors.current()
        if page is not None:
            page.open_editor()
            return
        if self.tabs.currentIndex() == TAB_BUILD:
            self.problems.open_current()
            return
        target = self._current_file()
        if not target:
            return
        path, line = target
        if not path.is_file():
            self._status(
                f"File not created yet: {path.name}",
                "warn",
            )
            return
        self.open_file(path, line)

    def open_file(self, path: Path, line: int):
        """Open a file at a line. Visual Studio may take a moment, so this never waits for it."""
        preset = self.store.get("editor", "auto")
        command = self.store.get("editor_command", "")
        programs = self.store.get("editor_paths", {})
        root = Path(self.target()) if self.target() else None

        def work():
            editor = resolve_editor(preset, command, programs)
            return editor, open_in_editor(editor, path, line, root) if editor else False

        def done(result):
            editor, at_line = result
            if editor is None:
                self._status(missing_editor_message(preset), "warn")
                return
            place = f", line {line}" if at_line and line > 1 else ""
            self._status(f"Opened in {editor.label}: {path.name}{place}")

        self.tools.run(
            "editor",
            work,
            done,
            lambda problem: self._status(f"Editor failed to start: {problem}", "error"),
        )

    def _reveal_file(self):
        target = self._current_file()
        if target:
            try:
                reveal(target[0])
            except OSError as exc:
                self._status(f"Explorer failed to start: {exc}", "error")

    def _copy_path(self):
        if self.patch and self._current >= 0:
            path = self.patch.files[self._current].path
            QApplication.clipboard().setText(path)
            self._status(f"Path copied: {path}")

    def _file_menu(self, point):
        index = self.files.index_at(point)
        if index < 0:
            self._section_menu(point)
            return
        if index != self._current:
            self.files.setCurrentItem(self.files.item_of(index))
        menu = QMenu(self)
        reviewed = index in self._reviewed
        mark = menu.addAction(
            icons.icon("ring" if reviewed else "check-circle"),
            "Mark as not reviewed" if reviewed else "Mark as reviewed",
        )
        mark.setEnabled(bool(self.review))
        mark.triggered.connect(lambda: self._set_reviewed(index, not reviewed))
        menu.addSeparator()
        menu.addAction(icons.icon("code"), "Open in editor", self._open_in_editor)
        menu.addAction(icons.icon("folder-search"), "Open folder", self._reveal_file)
        menu.addAction(icons.icon("copy"), "Copy path", self._copy_path)
        menu.exec(self.files.viewport().mapToGlobal(point))

    def _section_menu(self, point):
        files = self.files.section_at(point)
        if not files:
            return
        menu = QMenu(self)
        done = all(index in self._reviewed for index in files)
        mark = menu.addAction(
            icons.icon("ring" if done else "check-circle"),
            "Mark as not reviewed" if done else "Mark all as reviewed",
        )
        mark.setEnabled(bool(self.review))
        mark.triggered.connect(lambda: self._mark_section(files))
        menu.addSeparator()
        menu.addAction(icons.icon("gears"), "Order", lambda: self.host.settings("Review"))
        menu.exec(self.files.viewport().mapToGlobal(point))

    def _open_repo(self):
        path = self.repos.currentData()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # drafts

    def _edit_draft(self):
        if self._source_wanted:
            self._fill_source()
        if self.busy() or not self._draft_editable or self._applied:
            return
        self._source_editing = True
        self.source_view.setReadOnly(False)
        self.source_view.setFocus()
        self._controls()

    def _source_changed(self):
        if self._source_loading or self.source_view.isReadOnly():
            return
        self._draft_dirty = True
        self.ack.setChecked(False)
        self._status("Draft edited, check required", "warn")
        self._controls()

    def _use_draft(self):
        if self.busy() or not self._draft_dirty:
            return
        raw = self.source_view.toPlainText().encode("utf-8")
        name = self.patch.name
        self._run("Checking the draft…", lambda: Patch.parse(raw, name), self._loaded, kind="local")

    def _discard_draft(self):
        if self.busy() or not self.patch:
            return
        self._draft_dirty = False
        self._load_source()
        self._status("Draft edits discarded")
        self._controls()
        if self.review is None and not self._applied:
            self._check_or_scan()

    def can_close(self) -> bool:
        if self.must_finish():
            return False
        if self._editing is not None and self.result_editor.document().isModified():
            return (
                QMessageBox.question(
                    self,
                    "Discard your edit?",
                    f"Your edit in {self.title()} is not saved into the patch yet. Discard it?",
                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                == QMessageBox.StandardButton.Discard
            )
        if self._draft_dirty:
            return (
                QMessageBox.question(
                    self,
                    "Discard patch edits?",
                    f"The draft of {self.title()} has unchecked edits. Discard them?",
                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                == QMessageBox.StandardButton.Discard
            )
        return True

    def _save_copy(self):
        if self.busy() or not self.patch:
            return
        start = str((self.source.folder or Path.home()) / self.patch.name)
        path, _ = QFileDialog.getSaveFileName(self, "Save patch copy", start, "Patch (*.patch)")
        if path:
            data = (
                self.source_view.toPlainText().encode("utf-8")
                if self._draft_dirty
                else self.patch.data
            )
            try:
                # stage in the same folder so failed writes do not truncate an existing file
                from .util import atomic_write

                atomic_write(Path(path), data)
                self._status(f"Copy saved: {Path(path).name}", "ok")
            except OSError as exc:
                QMessageBox.warning(self, "Copy could not be saved", str(exc))

    # editing the result

    def edit_result(self):
        if (
            self.busy()
            or not self.review
            or self._applied
            or self._draft_dirty
            or self._current < 0
        ):
            return
        if self._editing is not None:
            self.result_editor.setFocus()
            return
        index = self._current
        change = self.patch.files[index]
        reason = edit_blocker(change)
        if not reason:
            try:
                text = editable(self.review.pair(index)[1].content)
            except PatchError as exc:
                reason = str(exc)
        if reason:
            self._status(f"{PurePosixPath(change.path).name} is not editable: {reason}", "warn")
            return
        line = self.diff.line_number(True)
        self.result_editor.load(text.text, change.path)
        if self.result_editor.toPlainText() != text.text:
            self._status(
                f"{PurePosixPath(change.path).name} is not editable: unusual characters",
                "warn",
            )
            return
        self.result_editor.setReadOnly(False)
        self._editing = (index, text)
        self.edit_label.setText(f"Editing {change.path}")
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self.result_editor.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if is_markdown(change.path)
            else QPlainTextEdit.LineWrapMode.NoWrap
        )
        self._show_edit_preview()
        self._update_raw_button()
        self.compare_stack.setCurrentIndex(1)
        self.result_editor.goto(max(0, line - 1))
        self.result_editor.setFocus()
        self._status(f"Editing {PurePosixPath(change.path).name}")
        self._controls()

    def _show_edit_preview(self):
        """Markdown is edited as text with the formatted result beside it."""
        editing = self._editing is not None
        path = self.patch.files[self._editing[0]].path if editing else ""
        shown = editing and is_markdown(path) and not self.host.raw_markdown
        self.edit_preview.setVisible(shown)
        if shown:
            self._update_preview()

    def _preview_later(self):
        if self._editing is not None and self.edit_preview.isVisibleTo(self):
            self._preview_timer.start()

    def _update_preview(self):
        if self._editing is None or not self.review:
            return
        path = self.patch.files[self._editing[0]].path
        content = preview(self.result_editor.toPlainText(), path, self._image_loader())
        if content is None:
            self.edit_preview.hide()
            return
        self.edit_preview.show_content(decode_images(content), keep_position=True)
        self._preview_follow()

    def _preview_follow(self):
        if self._editing is not None and self.edit_preview.isVisibleTo(self):
            self.edit_preview.show_line(self.result_editor.textCursor().blockNumber() + 1)

    def _preview_clicked(self, line: int):
        self.result_editor.goto(line - 1)
        self.result_editor.setFocus()

    def cancel_edit(self, ask: bool = True):
        if self._editing is None or self.busy():
            return
        if (
            ask
            and self.result_editor.document().isModified()
            and QMessageBox.question(
                self,
                "Discard your edit?",
                "Leave the editor without saving your change into the patch?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            != QMessageBox.StandardButton.Discard
        ):
            return
        self._editing = None
        self.compare_stack.setCurrentIndex(0)
        self._status("Edit discarded")
        self._controls()
        self._catch_up()

    def save_edit(self):
        if self._editing is None or self.busy():
            return
        index, text = self._editing
        change = self.patch.files[index]
        try:
            data = text.encode(self.result_editor.toPlainText())
        except PatchError as exc:
            self._status(str(exc), "error")
            return
        review = self.review
        if data == review.pair(index)[1].content:
            self._editing = None
            self.compare_stack.setCurrentIndex(0)
            self._status("No changes to save")
            self._controls()
            self._catch_up()
            return
        name = PurePosixPath(change.path).name
        self._store_contents(
            {index: data},
            "Saving the edit…",
            lambda target: f"Edit of {name} saved to {target}",
            {change.path},
        )

    def _store_contents(self, contents: dict[int, bytes], busy: str, words, reviewed=(), undo=None):
        """Rebuild the patch so that it produces new contents, check it and save it.

        `undo` offers a way back in the status bar with this label."""
        engine, review, old = self.engine, self.review, self.patch
        root = review.repo.root
        wanted = {old.files[i].path: data for i, data in contents.items()}
        earlier = {s.path: s.content for s in review.after if s.path in wanted}

        def build():
            rebuilt = engine.rebuild_files(review, contents)
            fresh = engine.review(root, rebuilt)
            expected = {s.path: s.content for s in review.after} | wanted
            result = {s.path: s.content for s in fresh.after}
            before = {s.path: s.content for s in review.before}
            for name, content in expected.items():
                # a file that is back to its old content is no longer part of the patch
                if result.get(name, before.get(name)) != content:
                    raise PatchError(
                        "The rebuilt patch would not produce exactly your edit. Nothing was saved."
                    )
            return rebuilt, fresh

        def after():
            if undo:
                self.status.offer("undo", undo, lambda: self._restore_patch(old, earlier))

        self._swap_patch(build, wanted, busy, words, set(reviewed), after)

    def _restore_patch(self, patch: Patch, contents: dict[str, bytes]):
        """Take back the last change to the patch."""
        if self.busy() or not self.review or self._applied or self._editing is not None:
            return
        engine, root = self.engine, self.review.repo.root
        self._swap_patch(
            lambda: (patch, engine.review(root, patch)),
            contents,
            "Restoring the patch…",
            lambda _: "Patch restored",
            set(),
        )

    def _swap_patch(
        self, build, contents: dict[str, bytes], busy, words, reviewed: set, after=None
    ):
        source, root = self.source, self.review.repo.root
        keep = self.store.folder / "patch-edits"
        shown = self.current_change().path if self.current_change() else ""
        reviewed |= {self.patch.files[i].path for i in self._reviewed}

        def work():
            rebuilt, fresh = build()
            target = None
            if source.file is not None or source.archive is not None:
                target = save_patch(source, rebuilt.data, contents, keep)
            return rebuilt, fresh, target

        def done(result):
            rebuilt, fresh, target = result
            self.source = dataclasses.replace(source, patch=rebuilt)
            self._editing = None
            self.compare_stack.setCurrentIndex(0)
            self._loaded(rebuilt, scan=False)
            self._accept_review(fresh)
            self.tools.follow_edit(fresh)
            for i, item in enumerate(rebuilt.files):
                if item.path in reviewed:
                    self._set_reviewed(i, True)
            row = next((i for i, item in enumerate(rebuilt.files) if item.path == shown), 0)
            self._select_file(row)
            where = target.name if target else "this window only"
            self.diagnostics.appendPlainText(f"Saved a change of the patch into {target or where}")
            self._status(
                words(where) + ("" if self.ack.isChecked() else ", confirmation required"),
                "ok",
            )
            if after:
                after()

        self._run(
            busy,
            work,
            done,
            lambda error: self._status(str(error).splitlines()[0], "error"),
            kind="read",
            root=root,
            vital=True,
        )

    # comments the patch adds to the code

    def remove_file_comments(self):
        self.remove_comments(self._current)

    def remove_comments(self, only: int = -1):
        """Take new comments out of the code, of the whole patch or of one file."""
        if self.busy() or not self.review or self._applied or self._draft_dirty:
            return
        if self._editing is not None:
            return
        review = self.review

        def found(items):
            if not items:
                here = " in this file" if only >= 0 else ""
                self._status(f"No removable comments{here}")
                return
            self._status("Selecting comments")
            # the dialog must not hold up jobs of other tabs that wait for this one
            QTimer.singleShot(0, self, lambda: self._choose_comments(review, items))

        self._run(
            "Looking for new comments…",
            lambda: cleanup.find(review, only),
            found,
            kind="read",
            root=review.repo.root,
        )

    def _choose_comments(self, review, items):
        if self.busy() or self.review is not review:
            return
        from .dialogs import CleanupDialog

        dialog = CleanupDialog(self, items)
        accepted = dialog.exec() == CleanupDialog.DialogCode.Accepted
        if not isValid(dialog):
            # the patch was closed meanwhile, and the window went with it
            return
        chosen = dialog.chosen()
        dialog.deleteLater()
        if accepted and chosen and self.review is review and not self.busy():
            self._strip_comments(items, chosen)
        else:
            self._status("No comments removed")

    def _strip_comments(self, items, chosen):
        review = self.review

        def cleaned(result):
            contents, kept = result
            if not contents:
                self._status("Comments not removable without code changes", "warn")
                return
            count = sum(len(comments) for comments in chosen.values()) - kept
            noun = "comment" if count == 1 else "comments"
            left = f", {kept} kept" if kept else ""
            self._store_contents(
                contents,
                "Saving the patch…",
                lambda target: f"Removed {count} {noun} from {target}{left}",
                undo="Undo",
            )

        self._run(
            "Removing comments…",
            lambda: cleanup.cleaned(review, chosen, items),
            cleaned,
            kind="read",
            root=review.repo.root,
        )

    # messages for the author of the patch

    def _offer_agent(self, problem: str):
        """A patch that does not fit needs a new version, so offer the message for it."""
        self._misfit = problem or "The patch does not fit."
        if self.target():
            self.status.offer(
                "robot",
                "Copy for Claude",
                self.copy_for_agent,
                named("Copy the error with its code", "agent"),
            )

    def copy_for_agent(self):
        """One message with a problem and the code it concerns, ready to paste."""
        if self.busy() or not self.patch or not self.engine or self._editing is not None:
            return
        if not self.target():
            self._status("No repository selected", "warn")
            return
        root, engine, patch, subject = Path(self.target()), self.engine, self.patch, self.subject()
        if not self.review and not self._applied:
            if not self._misfit:
                self._status("Check required", "warn")
                return
            problem = self._misfit
            self._collect(
                lambda: (misfit_message(engine, root, patch, subject, problem), -1), problem
            )
            return
        report = self._crash if self._crash is not None else self._failed_build()
        if report is not None:
            contents = {} if self._applied else {s.path: s.content for s in self.review.after}
            self._collect(lambda: build_message(engine, root, report, subject, patch, contents))
            return
        if self._hazards and not self._applied:
            found = self._hazards
            contents = {state.path: state.content for state in self.review.after}
            self._collect(lambda: hazard_message(engine, root, found, subject, patch, contents))
            return
        from .dialogs import ProblemDialog

        copied = QApplication.clipboard().text()
        dialog = ProblemDialog(self, self.title(), copied if looks_like_error(copied) else "")
        accepted = dialog.exec() == ProblemDialog.DialogCode.Accepted
        if not isValid(dialog):
            return
        text = dialog.text()
        dialog.deleteLater()
        if accepted and text:
            self._collect(lambda: problem_message(engine, root, patch, subject, text))

    def copy_warnings(self):
        """The new warnings of the last test for Claude."""
        report = self.test_result()
        if self.busy() or report is None or not report.fresh or not self.engine:
            return
        root, patch, subject = Path(self.target()), self.patch, self.subject()
        contents = {state.path: state.content for state in self.review.after}
        self._collect(lambda: build_message(self.engine, root, report, subject, patch, contents))

    def _collect(self, work, misfit: str = ""):
        def done(result):
            message, places = result
            QApplication.clipboard().setText(message)
            code = f", {places} code excerpts" if places > 1 else ""
            code = ", 1 code excerpt" if places == 1 else code
            self._status(f"Message copied{code}", "ok")
            if misfit:
                self._misfit = misfit

        self._run(
            "Collecting the code…",
            work,
            done,
            kind="read",
            root=self.target(),
        )

    # apply, commit, push

    def _message_changed(self):
        self._controls()

    def _copy_commit(self) -> bool:
        text = self.commit_panel.message().strip()
        if text:
            QApplication.clipboard().setText(text)
            self._status("Commit message copied", "ok")
            return True
        return False

    def primary(self):
        """Ctrl+Enter: the next step for this patch."""
        if self.busy():
            return
        if not self._applied:
            self.apply()
        elif self.offers_commit():
            self.commit()
        elif self.can_push():
            self.push()

    def go_through(self):
        """Apply, commit and push this one patch here, whatever the settings say."""
        if self.busy() or self._editing is not None or not self.can_go_through():
            return False
        if self._stage != "committed" and not self.has_message():
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self.commit_panel.editor.setFocus()
            self._status("Commit message missing", "warn")
            return False
        self._through = True
        if self._stage == "review":
            started = self.apply(chain=True)
        elif self._stage == "applied":
            started = self.commit()
        else:
            started = self.push()
        if not started and not self.busy():
            self._through = False
            self._controls()
        return bool(started)

    # builds

    def _look_for_hazards(self):
        """Warn about tables that would fill the memory, before anything is compiled."""
        review, self._hazards = self.review, ()

        def work():
            def texts(states):
                found = {s.path: source_text(s.content) for s in states if s.content}
                return {path: text for path, text in found.items() if text}

            return tuple(
                hazards.in_patch(review.repo.root, texts(review.before), texts(review.after))
            )

        job = Job(work, self)
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("flowcodr").info("Large tables: %s", job.error)
            elif job.value and self.review is review and not self._applied:
                self._hazards = job.value
                self._show_hazards()

        job.finished.connect(finished)
        job.start()

    def _show_hazards(self):
        first = self._hazards[0]
        text = "\n".join(f"{h.path}({h.line}): {h.text}" for h in self._hazards)
        self.diagnostics.appendPlainText(f"\nMay fill the memory while compiling:\n{text}")
        if self.busy() or not self._ready_shown or self._open_leaks():
            return
        name = PurePosixPath(first.path).name
        self._status(f"{name}:{first.line} may fill the memory while compiling", "warn")
        self.status.offer(
            "robot",
            "Copy for Claude",
            self.copy_for_agent,
            named("Copy the table with its code", "agent"),
        )

    # secrets

    def _search_patch(self):
        """A search through the new lines of the patch, for a job."""
        review, engine, key = self.review, self.engine, self._leak_key()
        return lambda: (key, engine.leaks_in_patch(review, key[2]))

    def _leak_key(self) -> tuple:
        """An earlier search only counts for the same patch, repository and wishes."""
        if self.review is None:
            return ()
        root = self.review.repo.root
        return self.review.patch.digest, path_key(root), self.host.protection(root)

    def _open_leaks(self, found=None) -> tuple[Leak, ...]:
        """Findings nobody has decided about yet."""
        if found is None:
            known = self.patch is not None and self._leaks[0][:1] == (self.patch.digest,)
            found = self._leaks[1] if known else ()
        decided = self._passed | self.host.ignored_secrets
        return tuple(leak for leak in found if leak.mark not in decided)

    def _look_for_leaks(self):
        """Point out secrets while the patch is reviewed, long before anything is committed."""
        review = self.review
        if not self.host.protection(review.repo.root):
            return
        job = Job(self._search_patch(), self)
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Secret check: %s", job.error)
            elif job.value[0] == self._leak_key():
                self._leaks = job.value
                if self.review is review and not self._applied:
                    self._show_leaks()

        job.finished.connect(finished)
        job.start()

    def _show_leaks(self):
        found = self._open_leaks()
        if not found:
            return
        # a private word itself stays out of every log
        listing = "\n".join(
            f"{leak.place}: {leak.kind} {'' if leak.private else leak.shown}".rstrip()
            for leak in found
        )
        self.diagnostics.appendPlainText(f"\nShould not get out:\n{listing}")
        if self.busy() or not self._ready_shown:
            return
        first = found[0]
        name = PurePosixPath(first.path).name
        place = f"{name}:{first.line}" if first.line else name
        more = f" and {len(found) - 1} more" if len(found) > 1 else ""
        what = "Private word" if first.private else "Possible secret"
        self._status(f"{what} in {place}{more}", "warn")
        self.status.offer("search", "Show", lambda: self.show_leak(first), first.kind)

    def show_leak(self, leak: Leak):
        if leak.line:
            self.show_line(leak.path, leak.line)
        elif (index := self.index_of(leak.path)) >= 0:
            self._select_file(index)

    def _after_secret_check(self, kind: str, search, proceed) -> bool:
        """Go on with `proceed` once nothing looks like a secret, or the user says so."""
        root = self.review.repo.root if self.review else self.repos.currentData()
        if not self.host.protection(root):
            return proceed()

        def failed(error):
            logging.getLogger("flowcodr").warning("Secret check: %s", error)
            self._ask_about_leaks(kind, (), proceed, str(error).splitlines()[0])

        return self._run(
            "Checking for secrets…",
            search,
            lambda found: self._ask_about_leaks(kind, found, proceed),
            failed,
            root=root,
        )

    def _ask_about_leaks(self, kind: str, found, proceed, problem: str = "") -> bool:
        """Every finding is asked about once per patch."""
        found = self._open_leaks(found)
        if not found and not problem:
            self._asking = False
            return proceed()
        if self.host.asking:
            # another patch is asking right now
            self._asking = True
            QTimer.singleShot(
                100,
                self,
                lambda: self._asking and self._ask_about_leaks(kind, found, proceed, problem),
            )
            return True
        self._asking = True
        try:
            accepted = self.host.ask_about_leaks(self, kind, found, problem)
        finally:
            self._asking = False
        if not accepted:
            private = bool(found) and all(leak.private for leak in found)
            what = "private word" if private else "possible secret"
            self._status(f"{kind.capitalize()} cancelled, {what}", "warn")
            self._chain_end(False)
            return False
        self._passed |= {leak.mark for leak in found}
        return proceed()

    def _check_patch_secrets(self, chain: bool | None, proceed) -> bool:
        """Ask before anything is written. The commit asks again only about what is new in it."""
        if not self.host.protection(self.review.repo.root):
            return proceed()
        if self._leaks[0] == self._leak_key():
            return self._ask_about_leaks("apply", self._leaks[1], proceed)

        def found(result):
            self._leaks = result
            return result[1]

        search = self._search_patch()
        return self._after_secret_check("apply", lambda: found(search()), proceed)

    def through(self) -> bool:
        """Applied, and nothing is left that the user could want to do with it."""
        return self._applied and not (self.offers_commit() or self.can_push() or self.busy())

    def can_test(self) -> bool:
        """Whether the files of the patch can be compiled in a copy of the repository."""
        if self._applied or self._editing is not None or self._draft_dirty:
            return False
        if not self.review or not self._review_target_matches():
            return False
        builds, root = self.host.builds, self.review.repo.root
        if not builds.matters(self.patch.paths) or not builds.prepared(root):
            return False
        return builds.plan(root).ready and not builds.leads_outside(root)

    def wants_test(self) -> bool:
        """Applying compiles the patch first, unless it already passed."""
        root = self.review.repo.root if self.review else None
        if not self.can_test() or not self.host.builds.tests(root, self._through):
            return False
        report = self.test_result()
        if report is None or not report.ok:
            return True
        wanted = self.host.builds.plan(root).wanted(TEST, self._through)
        return not set(wanted) <= set(report.modes)

    def _test_key(self) -> tuple:
        """What a test result is about. Something else needs a new test."""
        repo, setup = self.review.repo, self.host.builds.plan(self.review.repo.root)
        chosen = setup.solution, setup.studio, setup.toolset, setup.arguments
        return self.review.patch.digest, str(repo.root), repo.head, *chosen

    def test_result(self) -> Report | None:
        """The last test, as long as it is about these files."""
        if self._tested is None or not self.review:
            return None
        key, report = self._tested
        # the commit of the patch itself changes the repository, and nothing else matters then
        return report if self._applied or key == self._test_key() else None

    def failed_test(self) -> Report | None:
        report = self.test_result()
        return report if report is not None and not report.ok and not self._applied else None

    def _failed_build(self) -> Report | None:
        """The report that Copy for Claude is about."""
        if not self._applied:
            return self.failed_test()
        last = self.host.builds.report(self.review.repo.root) if self.review else None
        if last is None or last.ok or last.stopped == "cancelled":
            return None
        return last if self._applied_at and last.started >= self._applied_at else None

    def _stops_with(self, button) -> bool:
        """Whether this button stops the running build: the one whose click began it."""
        if self._ticket_of_build is None:
            return False
        own = {"test": self.test_button, "try": self.try_button}
        return button is own.get(self._begun_with, self.apply_button)

    def _stop_clicked(self):
        # the second half of a double click must not end what the first one began
        if time.monotonic() - self._build_began > SETTLE:
            self.stop_build()

    def _primary_clicked(self):
        if self._stops_with(self.apply_button):
            self._stop_clicked()
        else:
            self.primary()

    def _test_clicked(self):
        if self._stops_with(self.test_button):
            self._stop_clicked()
        else:
            self.test_build()

    def can_try(self) -> bool:
        """Whether the program of the repository can be started with the patch."""
        if self._applied or self._editing is not None or self._draft_dirty:
            return False
        if not self.review or not self._review_target_matches():
            return False
        builds, root = self.host.builds, self.review.repo.root
        if not builds.prepared(root) or not builds.plan(root).ready:
            return False
        if builds.leads_outside(root):
            return False
        return self.host.programs.has_program(root)

    def _try_clicked(self):
        root = self.review.repo.root if self.review else None
        if self._stops_with(self.try_button):
            self._stop_clicked()
        elif root is not None and self.host.programs.active(root, True):
            self.host.programs.stop(root, True)
        else:
            self.try_patch()

    def try_patch(self):
        """Start the program as it would be with the patch. Nothing is applied."""
        if self.busy() or not self.can_try():
            return
        review, key, builds = self.review, self._test_key(), self.host.builds
        root = review.repo.root
        builds.keep_plan(root)
        modes = builds.plan(root).wanted(TEST, self._through)

        def done(report: Report):
            self._ticket_of_build = None
            if report.stopped == "cancelled":
                self._status(report.summary)
            elif not report.ok:
                self._tested = key, report
                self._show_test(report)
                self._build_failed(report.summary)
            else:
                if len(modes) == 1 and Mode.parse(modes[0]).builds:
                    # the same build as before applying, so it is not made twice
                    self._tested = key, report
                    self._show_test(report)
                self._status("Starting", "busy")
                self.host.programs.start(
                    root, report.outputs, tried=True, owner=self, failed=self._not_started
                )
            self._build_over(False)

        self._begin("try")
        self._begun_with = "try"
        self._start_build(
            builds.start(
                root,
                action=TRY,
                test=True,
                modes=modes,
                patched=review.after,
                cause=self.patch,
                title=self.title(),
                done=done,
                owner=self,
            )
        )

    def _not_started(self, problem: str):
        self._status(problem, "error")

    def program_changed(self, running):
        """The program of this patch was started or is over."""
        if running is not None and not self.busy():
            failed = running.failed or running.crash is not None
            if not failed:
                self._status(running.summary, "ok" if not running.over.is_set() else "info")
            elif running.failed:
                self._status(running.summary, "error")
        self._controls()

    def program_crashed(self, report: Report):
        """Where it happened, with the code of the patch and a message for Claude."""
        self._crash = report
        self._show_problems(report)
        self.tabs.setCurrentIndex(TAB_BUILD)
        text = report.problems[0].text if report.problems else ""
        self._status(f"{report.title}: {text}"[:200], "error")
        tip = named("Copy the calls with their code", "agent")
        self.status.offer("robot", "Copy for Claude", self.copy_for_agent, tip)

    def shows_crash_of(self, root) -> bool:
        return self._crash is not None and self._crash.root == str(root)

    def test_build(self):
        """Compile the patched files in a copy. Nothing is applied."""
        if self.busy() or not self.can_test():
            return
        self.host.builds.keep_plan(self.review.repo.root)
        self._start_test(None)

    def stop_build(self):
        self.host.builds.cancel(self._ticket_of_build)
        self._controls()

    def apply_untested(self):
        """Apply although the test failed. The user has seen the errors."""
        if self.busy() or not self.review or not self.ack.isChecked():
            return
        self._untested = True
        if not self.apply() and not self.busy():
            self._untested = False

    def _test_first(self, chain: bool | None, held: str):
        builds = self.host.builds
        if self.review and not builds.prepared(self.review.repo.root):
            # the search for something to build has only just begun
            def known():
                if isValid(self):
                    self._searching, self._doing = False, ""
                    self._test_known(chain, held)

            self._begin("test")
            self._searching = True
            self._status("Looking for solutions", "busy")
            builds.when_prepared(self.review.repo.root, known)
            self._controls()
            return True
        return self._test_known(chain, held)

    def _test_known(self, chain: bool | None, held: str):
        if self._untested or not self.review or not self.wants_test():
            return self._apply_reviewed(chain, held)
        return self._start_test(lambda: self._apply_reviewed(chain, held))

    def _start_test(self, then) -> bool:
        """`then` goes on after a test without errors. None only tests."""
        review, key = self.review, self._test_key()
        modes = self.host.builds.plan(review.repo.root).wanted(TEST, self._through)

        def done(report: Report):
            self._ticket_of_build = None
            if report.stopped != "cancelled":
                self._tested = key, report
                self._show_test(report)
            if report.ok and then is not None:
                then()
                return
            if report.stopped == "cancelled":
                self._status(report.summary)
            elif report.ok:
                self._status(f"{report.summary}, {length(report.seconds)}", "ok")
                if report.fresh:
                    tip = "Copy the new warnings with their code"
                    self.status.offer("robot", "Copy for Claude", self.copy_warnings, tip)
            else:
                self._build_failed(report.summary)
            self._build_over(then is not None)

        self._begin("test")
        self._begun_with = "test" if then is None else "apply"
        return self._start_build(
            self.host.builds.start(
                review.repo.root,
                test=True,
                modes=modes,
                patched=review.after,
                cause=self.patch,
                title=self.title(),
                done=done,
                owner=self,
            )
        )

    def _start_build(self, ticket: Ticket | None) -> bool:
        if ticket is None:
            self._status("Build setup incomplete", "warn")
            self._chain_end(False)
            return False
        # a build that ended at once has called back already
        if ticket.over:
            return True
        self._ticket_of_build, self._build_began = ticket, time.monotonic()
        self.build_progressed(ticket)
        self._controls()
        return True

    def build_progressed(self, ticket: Ticket):
        if ticket is not self._ticket_of_build:
            return
        python = ticket.order is not None and ticket.order.setup.python
        what = "Test" if python else "Test build" if ticket.test else "Build"
        words = state_words(ticket.state)
        self.status.work(f"{what}: {words[:1].lower()}{words[1:]}")
        if ticket.test:
            self.tabs.setTabVisible(TAB_BUILD, True)
            self.name_pages()
            self.problems.say(ticket.state.file or words, "hammer", "signal")

    def _build_failed(self, text: str):
        self._fail()
        self._status(text, "error")
        tip = named("Copy the errors with their code", "agent")
        self.status.offer("robot", "Copy for Claude", self.copy_for_agent, tip)

    def _build_over(self, chained: bool):
        if chained:
            self._chain_end(False)
        else:
            self._doing = ""
            self.apply_button.setMinimumWidth(0)
            self._controls()
        self._catch_up()
        self.host.job_finished(self)

    def _show_problems(self, report: Report):
        contents = {}
        if self.review:
            root = self.review.repo.root
            for state in self.review.after:
                contents[path_key(root / state.path)] = state.content

        def load(path: str) -> bytes | None:
            key = path_key(path)
            return contents[key] if key in contents else from_disk(path)

        self.problems.show_report(report, load)
        count = report.errors or report.fresh
        tone = "error" if not report.ok else "warn" if report.fresh else "ok"
        self.tabs.setTabVisible(TAB_BUILD, True)
        self.tabs.setTabIcon(TAB_BUILD, icons.icon("hammer", tone))
        self.tabs.setTabText(TAB_BUILD, f"Build  {count}" if count else "Build")
        self.name_pages()

    def _show_test(self, report: Report):
        self._show_problems(report)
        if not report.ok:
            self.tabs.setCurrentIndex(TAB_BUILD)
        self.diagnostics.appendPlainText("\n".join(("", report.summary, *report.lines[-200:])))

    def _build_before_commit(self) -> bool:
        """The projects cannot be tested in a copy, so the real folder is built now and only
        a build without errors is committed. False when that is not wanted."""
        host, root = self.host, self.review.repo.root
        if not self._to_build or not host.builds.wants(root, TEST, self._through):
            return False
        if not host.builds.leads_outside(root):
            return False
        modes = host.builds.modes_after(root, self._through)

        def done(report: Report):
            self._ticket_of_build = None
            self._to_build = False
            if report.stopped != "cancelled":
                self._show_test(report)
            if report.ok:
                self.commit(chained=True)
                return
            if report.stopped == "cancelled":
                self._status("Build cancelled, applied but not committed", "warn")
            else:
                self._build_failed(f"{report.summary}, applied but not committed")
            self._build_over(True)

        self._begin("build")
        self._begun_with = "apply"
        # the files are written, so the other patches may look at them meanwhile
        ticket = host.builds.start(
            root, modes=modes, title=self.title(), done=done, owner=self, cause=self.patch
        )
        self._start_build(ticket)
        return True

    def _open_problem(self, path: str, line: int):
        file = Path(path)
        if file.is_file():
            self.open_file(file, line)
        else:
            self._status(f"File not created yet: {file.name}", "warn")

    def undo_apply(self):
        """Put back the files from before the apply, if nothing changed since."""
        if not self.can_undo():
            return
        engine, backup, review = self.engine, self._last_backup, self.review
        root = review.repo.root

        def done(saved):
            self._applied, self._stage, self._failed = False, "review", ""
            self._to_build = False
            self._plan = self._commit = self._last_backup = None
            self._held, self._history, self._left_shown = "", None, ""
            self.host.forget_states(root, saved.paths)
            self.host.update_history(self._history_id, undone=1)
            self._history_id = 0
            self.commit_panel.show_problem("")
            self.commit_panel.show_result("")
            self._show_commit_files()
            self.diagnostics.appendPlainText(f"\nUndone from {backup}")
            self.repository_written.emit(str(root))
            count = len(saved.paths)
            files = "1 file" if count == 1 else f"{count} files"
            self.revalidate(note=f"Apply undone, {files} restored")

        def failed(error):
            self._status(str(error).splitlines()[0], "warn")

        self._run(
            f"Undoing the apply in {root.name}…",
            lambda: engine.undo(backup),
            done,
            failed,
            kind="write",
            root=root,
        )

    def show_left_to_do(self):
        """Open the to-do list by itself, once everything else is done."""
        if self._left_shown == self._stage or not self.notes:
            return
        self._left_shown = self._stage
        self.notes_view.show_left_to_do(self.notes)
        self.tabs.setCurrentIndex(TAB_NOTES)

    def apply(self, chain: bool | None = None):
        if self._editing is not None:
            return False
        if self.busy() or not self.review or not self.ack.isChecked() or self._draft_dirty:
            return False
        if self._applied:
            return False
        if not self._review_target_matches():
            self._invalidate_review("Repository changed, check required")
            self._status("Repository changed, check required", "warn")
            return False
        self.needs_new_review = False
        return self._check_patch_secrets(
            chain,
            lambda: self._with_update_check("apply", lambda held: self._test_first(chain, held)),
        )

    def _apply_reviewed(self, chain: bool | None, held: str):
        if self.busy() or not self.review or not self.ack.isChecked():
            self._chain_end(False)
            return False
        self._untested = False
        review, engine, host = self.review, self.engine, self.host
        self.review = None
        self.ack.setChecked(False)
        if chain is None:
            chain = self.host.option("commit_after_apply") and not self.host.commits_elsewhere(
                review.repo.root
            )
        self._held = held if chain else ""
        self._chain = chain and not held
        self._wrote = str(review.repo.root)
        self._begin("apply")

        def work():
            applied = engine.apply(review, host.known_states(review.repo.root))
            try:
                # verified means that the repository is still in the state of the review
                now = applied.review or review
                plan = engine.commit_plan(now, now.repo) if applied.verified else None
            except Exception as exc:
                logging.getLogger("flowcodr").warning("Commit plan after apply: %s", exc)
                plan = None
            return applied, plan

        def done(result: tuple[Applied, CommitPlan | None]):
            applied, plan = result
            review = applied.review or checked
            self.review = review
            if applied.verified:
                host.remember_states(review)
            self._last_backup = applied.backup
            self._applied = True
            self._to_build = host.builds.matters(review.patch.paths)
            self._applied_at = time.time()
            self._stage = "applied"
            self._plan = plan
            self._history_id = host.record_apply(self, review, applied.backup)
            self._show_commit_files(plan)
            if plan:
                self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
                self.commit_panel.show_problem(
                    plan.problem or "\n".join(plan.warnings), "error" if plan.problem else "warn"
                )
            self.diagnostics.appendPlainText(
                f"\n{applied.diagnostics}\nRecovery bundle: {applied.backup}"
            )
            if not applied.verified:
                self._status(
                    "Applied, result differs from the preview",
                    "warn",
                )
                self._chain_end(False)
                return
            count = len(review.patch.files)
            files = "file" if count == 1 else "files"
            message = f"Applied {count} {files} to {review.repo.root.name}"
            copied = ""
            text = self.commit_panel.message().strip()
            alone = not host.in_batch()
            if text and alone and self.store.get("copy_commit_on_apply", True) is True:
                QApplication.clipboard().setText(text)
                copied = ", commit message copied"
            if self._chain:
                self._status(message, "ok")
                if not self._build_before_commit():
                    self.commit(chained=True)
                return
            message += ", not committed" + (f" ({self._held})" if self._held else "") + copied
            self._status(self._with_todo(message), "ok")
            self._chain_end(True)

        def failed(error):
            self._fail()
            text = str(error).splitlines()[0]
            untouched = isinstance(error, Outdated) or not isinstance(error, ApplyError)
            self.needs_new_review = isinstance(error, Outdated)
            if untouched:
                self._wrote = ""
            self._status(text, "error")
            self._chain_end(False)
            if untouched:
                self.review = checked
                self.revalidate("" if isinstance(error, Outdated) else text)

        checked = review
        return self._run(
            f"Applying to {review.repo.root.name}…",
            work,
            done,
            failed,
            kind="write",
            root=review.repo.root,
        )

    def _with_todo(self, message: str) -> str:
        """Remind about required to-do items from the report, such as a database script."""
        if not self.notes or not self.notes.required:
            return message
        count = self.notes.required
        return f"{message}, {count} open {'task' if count == 1 else 'tasks'} in Notes"

    def commit(self, chained: bool = False, held: str | None = None):
        if not chained:
            self._chain = False
        if not self.can_commit():
            if chained or held is not None:
                self._chain_end(False)
            return False
        try:
            text = commit_message(self.commit_panel.message())
        except CommitError as exc:
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self.commit_panel.editor.setFocus()
            self._status(str(exc), "warn")
            self._chain_end(False)
            return False
        if not chained and held is None:
            return self._with_update_check("commit", lambda held: self.commit(held=held))
        self._held = held or ""
        review, engine, root = self.review, self.engine, self.review.repo.root
        self._begin("commit")

        def planned(plan: CommitPlan, checked: bool = False):
            self._plan = plan
            self._show_commit_files(plan)
            self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
            if plan.problem:
                self.commit_panel.show_problem(plan.problem, "error")
                self.tabs.setCurrentIndex(TAB_COMMIT)
                self._fail()
                self._status(plan.problem, "error")
                self._chain_end(False)
                return
            if plan.empty:
                self.commit_panel.show_problem(
                    "Nothing to commit, the files match the last commit",
                    "warn",
                )
                self._status("Nothing to commit, the files match the last commit", "warn")
                self._chain_end(False)
                self.look_outside(force=True)
                return
            if not checked:
                wanted = self.host.protection(root)
                self._after_secret_check(
                    "commit",
                    lambda: engine.leaks_in_commit(plan, text, wanted),
                    lambda: planned(plan, True),
                )
                return
            self.commit_panel.show_problem("\n".join(plan.warnings), "warn")
            if plan.warnings and self.host.asking:
                # another patch of Patch all is asking right now
                self._asking = True
                QTimer.singleShot(100, self, lambda: self._asking and planned(plan, True))
                return
            self._asking = False
            if plan.warnings and not self._confirm_commit(plan):
                self._status("Commit cancelled", "info")
                self._chain_end(False)
                return

            def work():
                result = engine.commit(review, text, plan)
                try:
                    return result, engine.unpushed(root, plan.branch)
                except (PatchError, OSError) as exc:
                    logging.getLogger("flowcodr").warning("Unpushed commits: %s", exc)
                    return result, (plan.upstream, 1)

            self._run(
                f"Committing to {plan.branch}…",
                work,
                committed,
                failed,
                kind="write",
                root=root,
                files=False,
            )

        def committed(outcome: tuple[Committed, tuple[str, int]]):
            result, (upstream, self._ahead) = outcome
            self._plan = dataclasses.replace(self._plan, upstream=upstream)
            self._commit = result
            self._stage = "committed"
            self._wrote = str(root)
            self.diagnostics.appendPlainText(f"\n{result.output}")
            note = "" if result.clean else ", files changed by a commit hook"
            self.commit_panel.show_result(f"Committed {result.short} on {result.branch}.")
            self.commit_panel.show_problem("")
            self.host.update_history(self._history_id, commit_id=result.oid, subject=result.subject)
            chained_push = self.host.option("push_after_commit") and not self._held
            if self._through and not self._held:
                chained_push = bool(upstream)
                if not upstream:
                    note += ", no upstream branch"
            message = f"Committed {result.short} to {result.branch}{note}"
            if self._held:
                message += f", not pushed ({self._held})"
            elif not chained_push and self._has_unpushed():
                message += f", {self._unpushed()}"
            self._status(self._with_todo(message), "ok" if result.clean else "warn")
            if chained_push:
                self.push(chained=True)
                return
            self._chain_end(True)

        def failed(error):
            self._fail()
            self.commit_panel.show_problem(str(error), "error")
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)

        if chained and self._plan is not None:
            # just made by the apply, and the commit compares it once more before it writes
            planned(self._plan)
            return True
        return self._run(
            "Preparing the commit…",
            lambda: engine.commit_plan(review),
            planned,
            failed,
            kind="read",
            root=root,
        )

    def _unpushed(self) -> str:
        return f"{self._ahead} commits not pushed" if self._ahead > 1 else "not pushed"

    def _mark_history(self) -> tuple | None:
        if not self.review:
            return None
        repo = self.review.repo
        return history_mark(
            repo.git_dir,
            repo.branch.decode("utf-8", "replace").strip(),
            self._plan.upstream if self._plan else "",
        )

    def look_outside(self, force: bool = False):
        """Notice a commit or push of the applied patch made in another program."""
        if self._looking or self.busy() or not self.engine or not self.review:
            return
        if not self._applied or self._stage not in ("applied", "committed"):
            return
        if not self.host.may_start(self, "read", str(self.review.repo.root)):
            return
        mark = self._mark_history()
        if not force and mark == self._history:
            return
        self._history = mark
        self._looking = True
        engine, review, stage = self.engine, self.review, self._stage
        job = Job(lambda: engine.progress(review, stage == "committed"), self)
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            self._looking = False
            job.deleteLater()
            if self.busy() or self.review is not review or self._stage != stage:
                self._history = None
            elif job.error is not None:
                logging.getLogger("flowcodr").info("Look for commits: %s", job.error)
            else:
                self._take_progress(job.value)
            self.host.job_finished(self)

        job.finished.connect(finished)
        job.start()

    def looks_at(self, root: str) -> bool:
        return self._looking and same_root(self.review.repo.root if self.review else "", root)

    def _take_progress(self, progress: Progress):
        before = (self._stage, self._ahead)
        if self._plan:
            self._plan = dataclasses.replace(self._plan, upstream=progress.upstream)
        self._ahead = progress.ahead
        if progress.commit:
            self._commit, self._stage = progress.commit, "committed"
            self.commit_panel.show_problem("")
            self.host.update_history(
                self._history_id,
                commit_id=progress.commit.oid,
                subject=progress.commit.subject,
            )
        elif progress.left and self._stage == "applied":
            files = "1 file" if progress.left == 1 else f"{progress.left} files"
            self._status(f"Partly committed, {files} left")
        if self._stage == "committed" and progress.upstream and not progress.ahead:
            self._stage, self._push_failed = "pushed", False
            self.host.update_history(self._history_id, pushed=1)
        if (self._stage, self._ahead) != before and self._stage != "applied":
            commit = self._commit
            self.commit_panel.show_result(f"Committed {commit.short} on {commit.branch}.")
            message = f"Committed {commit.short} to {commit.branch}"
            if self._stage == "pushed":
                message = f"Pushed {commit.short} to {progress.upstream}"
            elif self._has_unpushed():
                message += f", {self._unpushed()}"
            else:
                message += ", no upstream branch"
            self._status(self._with_todo(message), "ok")
        self._controls()
        self.host.progress_seen(self)

    def _confirm_commit(self, plan: CommitPlan) -> bool:
        self.host.asking = True
        try:
            answer = QMessageBox.question(
                self,
                "Commit anyway?",
                f"{self.title()} → {plan.branch}\n\n" + "\n\n".join(plan.warnings),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
        finally:
            self.host.asking = False
        return answer == QMessageBox.StandardButton.Yes

    def push(self, chained: bool = False):
        if self.busy() or self._commit is None:
            if chained:
                self._chain_end(False)
            return False
        engine, root = self.engine, Path(self.repos.currentData() or self.review.repo.root)
        branch = self._commit.branch
        self._begin("push")

        def pushed(result: Pushed):
            self._pushed = result
            self._push_failed = False
            self._ahead = 0
            self._stage = "pushed"
            self.host.update_history(self._history_id, pushed=1)
            self.diagnostics.appendPlainText(f"\n{result.output}")
            self.commit_panel.show_result(
                f"Committed {self._commit.short} on {result.branch} and pushed to {result.upstream}."
            )
            message = f"Pushed {self._commit.short} to {result.upstream}"
            self._status(self._with_todo(message), "ok")
            self._chain_end(True)

        def failed(error):
            self._fail()
            self._push_failed = True
            self.commit_panel.show_problem(str(error), "error")
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)

        wanted = self.host.protection(root)
        # the commit that was checked is the one that is pushed
        head: list[str] = []

        def search():
            checked, found = engine.leaks_in_push(root, branch, wanted)
            head[:] = [checked]
            return found

        def send():
            return self._run(
                f"Pushing {self._commit.branch} to {self._plan.upstream}…"
                if self._plan and self._plan.upstream
                else f"Pushing {self._commit.branch}…",
                lambda: engine.push(root, branch, *head),
                pushed,
                failed,
                kind="write",
                root=root,
                files=False,
            )

        return self._after_secret_check("push", search, send)

    def _chain_end(self, success: bool):
        self._chain = False
        quick = self._through
        self._through = self._untested = False
        self._doing = ""
        self.apply_button.setMinimumWidth(0)
        wrote, self._wrote = self._wrote, ""
        if self._to_build and self._applied and self.review:
            self._to_build = False
            root = self.review.repo.root
            if modes := self.host.builds.modes_after(root, quick):
                self.host.builds.build_later(root, modes, self.patch)
        self._history = self._mark_history()
        self._controls()
        if wrote:
            self.repository_written.emit(wrote)
        self.chain_finished.emit(success)

    # events

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_steps()
        self._fit_dock()

    def _splitter_ready(self):
        self.host.panels.fit(self)

    def showEvent(self, event):
        super().showEvent(event)
        # the splitter has its real width only after the layout
        QTimer.singleShot(0, self, self._splitter_ready)
        if not self._dock_fits:
            self._fit_dock()

    def eventFilter(self, watched, event):
        if watched is self.files.viewport() and event.type() == QEvent.Type.MouseButtonPress:
            point = event.position().toPoint()
            index = self.files.index_at(point)
            item = self.files.item_of(index)
            if item is not None and self.review:
                if FileDelegate.state_hit(self.files.visualItemRect(item), point):
                    self._set_reviewed(index, index not in self._reviewed)
                    return True
            if item is not None and event.button() == Qt.MouseButton.LeftButton:
                # also for the file that is chosen already, behind an inspector or the log
                self.tabs.setCurrentIndex(TAB_COMPARE)
        if watched is self.files and event.type() == QEvent.Type.KeyPress:
            if event.key() in LIST_KEYS:
                self.tabs.setCurrentIndex(TAB_COMPARE)
            if event.key() == Qt.Key.Key_Space and not event.modifiers():
                self._toggle_mark()
                return True
        if event.type() == QEvent.Type.KeyPress and watched in self._glides:
            for name, work, direction in (
                ("look_on", self.look_on, 1),
                ("look_back", self.look_on, -1),
                ("file_below", self._go_beside, 1),
                ("file_above", self._go_beside, -1),
            ):
                if pressed(event, name):
                    work(direction)
                    return True
        if watched is self.file_filter and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Down:
                self._filter_accept()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.file_filter.clear()
                self._show_filter()
                self.files.setFocus()
                return True
        if event.type() == QEvent.Type.KeyPress and watched is self.find_text:
            if event.key() == Qt.Key.Key_Escape:
                self._close_find()
                return True
        return super().eventFilter(watched, event)
