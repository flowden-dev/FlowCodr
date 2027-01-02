"""Settings, About and keyboard shortcut dialogs."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QUrl, qVersion
from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from . import __version__, guard, icons
from .buildmodel import LATER, TEST
from .builds import ALL, OFF, STUDIO
from .components import (
    Stepper,
    Switch,
    app_pixmap,
    explained,
    file_tag,
    icon_label,
    linked_options,
    mono,
    rule,
)
from .desktop import DETECTED, LABELS, PRESETS, resolve_editor
from .hotkeypage import HotkeyPage
from .integration import KIND_LABELS, KINDS
from .jobs import Job
from .leaks import AUTHOR, MESSAGE
from .notifications import SETTING as NOTIFICATIONS
from .notifypage import NotifyPage
from .projectsettings import ProjectsPage
from .reviewpage import ReviewPage
from .rulepage import RulePage
from .theme import FONT_SIZES, C, code_family
from .wordpage import WordPage

REPOSITORY_URL = "https://github.com/flowden-dev/FlowCodr"
COL_PATH, COL_UPDATES, COL_ONLY = range(3)
PAGES = (
    "General",
    "Hotkeys",
    "Projects",
    "Notifications",
    "Review",
    "Rules",
    "Private words",
    "Commit",
    "Build",
    "Code-Patcher",
    "System",
)
THEMES = (("system", "System"), ("dark", "Dark"), ("light", "Light"))
OPTION_GROUPS = (
    (
        "Before applying",
        (
            (
                "confirm_when_reviewed",
                "Auto-confirm review",
                "The review counts as done when every change was on screen",
            ),
            (
                "check_secrets",
                "Secret check",
                "Look for passwords and keys before apply, commit and push",
            ),
        ),
    ),
    (
        "After applying",
        (
            ("commit_after_apply", "Commit", ""),
            ("push_after_commit", "Push", ""),
            ("close_after_apply", "Close the tab", ""),
            ("close_after_all", "Close after Patch all", ""),
            ("copy_commit_on_apply", "Copy the commit message to clipboard", ""),
        ),
    ),
)
PICTURE_VIEWS = (("beside", "Side by side"), ("slider", "Slider"))
ON_BY_DEFAULT = ("copy_commit_on_apply", "check_secrets", "close_after_all")
REPORT_SWITCHES = (
    ("use_reports", "Use reports", "Notes, commit messages and patch order from __README.html"),
    (
        "stay_for_notes",
        "Keep the program open for notes",
        "Required to-do items stay on screen after the last step",
    ),
    (
        "use_changed_files",
        "Use changed files",
        "Full code from the changed-files folder when no repository fits",
    ),
)


def _heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("cardTitle")
    label.setContentsMargins(8, 8, 8, 0)
    return label


def _browse(slot) -> QToolButton:
    button = QToolButton()
    button.setIcon(icons.icon("folder", "text"))
    button.setIconSize(QSize(16, 16))
    button.setToolTip("Browse")
    button.setAccessibleName("Browse")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def _note(text: str = "", name: str = "faint") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _wordmark(size: float = 13) -> QLabel:
    label = QLabel(
        f'<span style="color:{C.TEXT}">Flow</span><span style="color:{C.SIGNAL}">Codr</span>'
    )
    label.setObjectName("wordmark")
    if size != 13:
        label.setStyleSheet(f"font-size: {size}pt;")
    return label


def _fields() -> QGridLayout:
    """Names at the left, their fields in one column, a small button at the right."""
    grid = QGridLayout()
    grid.setContentsMargins(8, 0, 8, 4)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    grid.setColumnMinimumWidth(0, 100)
    grid.setColumnStretch(1, 1)
    return grid


class SettingsDialog(QDialog):
    def __init__(self, window, page: str = ""):
        super().__init__(window)
        self.window = window
        store = window.store
        self.setWindowTitle("Settings")
        self.setMinimumSize(720, 480)
        self.resize(780, 620)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.categories = QListWidget()
        self.categories.setObjectName("categories")
        self.categories.setFixedWidth(176)
        self.categories.setIconSize(QSize(16, 16))
        self.categories.setAccessibleName("Categories")
        self.pages = QStackedWidget()
        self.categories.currentRowChanged.connect(self._show_page)
        outer.addWidget(self.categories)
        outer.addWidget(self.pages, 1)
        self._editor_paths = dict(store.get("editor_paths", {}) or {})

        layout = self._add_page("General", "gears")
        layout.addWidget(_heading("Appearance"))
        look = _fields()
        self.theme = QComboBox()
        self.theme.setAccessibleName("Theme")
        for key, label in THEMES:
            self.theme.addItem(label, key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(store.get("theme", "system"))))
        self.theme.activated.connect(self._preview_theme)
        look.addWidget(QLabel("Theme"), 0, 0)
        look.addWidget(self.theme, 0, 1)
        layout.addLayout(look)
        self.faces = Switch(
            "Profile pictures", "Of the people behind commits, downloaded from GitHub"
        )
        self.faces.setChecked(window.option("profile_pictures"))
        layout.addWidget(self.faces)
        layout.addWidget(_heading("Git"))
        git_row = _fields()
        current = window.engine.git.executable if window.engine else ""
        self.git_path = QLineEdit(store.get("git", current) or current)
        self.git_path.setPlaceholderText(
            "Found automatically when empty" if window.engine else "Git not found, choose git.exe"
        )
        self.git_path.setObjectName("path")
        git_row.addWidget(QLabel("Path"), 0, 0)
        git_row.addWidget(self.git_path, 0, 1)
        git_row.addWidget(_browse(self._choose_git), 0, 2)
        layout.addLayout(git_row)

        layout.addWidget(_heading("Code review"))
        grid = _fields()
        self.code_font = QFontComboBox()
        self.code_font.setFontFilters(QFontComboBox.FontFilter.MonospacedFonts)
        self.code_font.setCurrentFont(QFont(code_family(store.get("code_font", ""))))
        low, usual, high = FONT_SIZES
        self.font_size = Stepper(low, high, store.get("font_size", usual), "pt", "Font size")
        grid.addWidget(QLabel("Font"), 0, 0)
        grid.addWidget(self.code_font, 0, 1)
        grid.addWidget(self.font_size, 0, 2)
        self.picture_view = QComboBox()
        self.picture_view.setAccessibleName("Pictures")
        for key, label in PICTURE_VIEWS:
            self.picture_view.addItem(label, key)
        chosen = self.picture_view.findData(store.get("picture_view", "beside"))
        self.picture_view.setCurrentIndex(max(0, chosen))
        grid.addWidget(QLabel("Pictures"), 1, 0)
        grid.addWidget(self.picture_view, 1, 1)
        layout.addLayout(grid)

        layout.addWidget(_heading("Editor"))
        rows = _fields()
        self.editor = QComboBox()
        for key, label in PRESETS:
            self.editor.addItem(label, key)
        self.editor.setCurrentIndex(max(0, self.editor.findData(store.get("editor", "auto"))))
        rows.addWidget(QLabel("Default editor"), 0, 0)
        rows.addWidget(self.editor, 0, 1)
        self.editor_command = QLineEdit(store.get("editor_command", ""))
        self.editor_command.setPlaceholderText('"C:\\Tools\\editor.exe" --line {line} "{file}"')
        self.editor_command.setObjectName("path")
        self.command_label = QLabel("Command")
        rows.addWidget(self.command_label, 1, 0)
        rows.addWidget(self.editor_command, 1, 1)
        self.editor_path = QLineEdit()
        self.editor_path.setObjectName("path")
        self._found_editor = ""
        self.editor_browse = _browse(self._choose_editor)
        self.program_label = QLabel("Path")
        rows.addWidget(self.program_label, 2, 0)
        rows.addWidget(self.editor_path, 2, 1)
        rows.addWidget(self.editor_browse, 2, 2)
        layout.addLayout(rows)
        self.editor_problem = _note(name="warnNote")
        layout.addWidget(self.editor_problem)
        self.editor.currentIndexChanged.connect(self._editor_selected)
        self.editor_command.textChanged.connect(self._check_editor)
        self.editor_path.textChanged.connect(self._editor_path_changed)
        self.editor_path.editingFinished.connect(self._show_program)
        layout.addStretch()

        layout = self._add_page("Hotkeys", "keyboard")
        self.hotkeys = HotkeyPage()
        layout.addWidget(self.hotkeys, 1)

        # made when somebody looks at them, so the window opens at once
        self._parts: dict[str, QWidget] = {}
        self._later = {}
        for name, icon_name, kind in (
            ("Projects", "disc", ProjectsPage),
            ("Notifications", "bell", NotifyPage),
            ("Review", "columns", ReviewPage),
            ("Rules", "flag", RulePage),
            ("Private words", "lock", WordPage),
        ):
            layout = self._add_page(name, icon_name, scrolls=True)
            self._later[name] = (layout, kind)

        layout = self._add_page("Commit", "commit")
        self.options = {}
        self.report_options = {}
        for title, switches in OPTION_GROUPS:
            layout.addWidget(_heading(title))
            for key, text, tip in switches:
                box = Switch(text, tip)
                box.setChecked(store.get(key, key in ON_BY_DEFAULT) is True)
                layout.addWidget(box)
                self.options[key] = box
                box.toggled.connect(lambda on, key=key: self._link_options(key, on))
        self._ignored = sorted(window.ignored_secrets)
        self.ignored_row = QWidget()
        row = QHBoxLayout(self.ignored_row)
        row.setContentsMargins(8, 4, 8, 0)
        row.addWidget(QLabel(f"Ignored findings: {len(self._ignored)}"))
        row.addStretch()
        clear = QPushButton("Clear")
        clear.setAutoDefault(False)
        clear.clicked.connect(self._clear_ignored)
        row.addWidget(clear)
        self.ignored_row.setVisible(bool(self._ignored))
        layout.addWidget(self.ignored_row)
        layout.addStretch()

        self._build_page(store)

        layout = self._add_page("Code-Patcher", "notes")
        for key, text, tip in REPORT_SWITCHES:
            box = Switch(text, tip)
            box.setChecked(store.get(key, True) is True)
            layout.addWidget(box)
            self.report_options[key] = box
        stay = self.report_options["stay_for_notes"]
        stay.setEnabled(self.report_options["use_reports"].isChecked())
        self.report_options["use_reports"].toggled.connect(stay.setEnabled)
        layout.addStretch()

        layout = self._add_page("System", "plug")
        layout.addWidget(_heading("Context menu installation"))
        state, detail = window.integration_state()
        self._menu_installed = state in ("installed", "broken")
        self.menu_kinds = {}
        chosen = window.menu_kinds()
        for kind in KINDS:
            box = Switch(KIND_LABELS[kind])
            box.setChecked(kind in chosen)
            box.setEnabled(sys.platform == "win32")
            layout.addWidget(box)
            self.menu_kinds[kind] = box
        if state == "broken":
            layout.addWidget(_note(detail, "warnNote"))
        integration = QHBoxLayout()
        integration.setSpacing(4)
        self.install = QPushButton(
            icons.icon("plug", "signal"), " Repair" if self._menu_installed else " Install"
        )
        self.remove = QPushButton(icons.icon("unplug"), " Remove")
        self.install.clicked.connect(lambda: window._integration(True, self, self._chosen_kinds()))
        self.remove.clicked.connect(lambda: window._integration(False, self))
        self.install.setEnabled(sys.platform == "win32")
        self.remove.setEnabled(sys.platform == "win32" and self._menu_installed)
        for button in (self.install, self.remove):
            integration.addWidget(button)
        integration.addStretch()
        layout.addLayout(integration)
        layout.addWidget(_heading("FlowCodr"))
        self.self_update = Switch(
            "Self-update", "Install FlowCodr again after a patch for its own repository"
        )
        self.self_update.setChecked(store.get("self_update", True) is not False)
        layout.addWidget(self.self_update)
        layout.addWidget(_heading("App data"))
        data_row = _fields()
        path = QLineEdit(str(window.store.folder))
        path.setObjectName("path")
        path.setReadOnly(True)
        path.setCursorPosition(0)
        data = _browse(window.open_data_folder)
        data.setToolTip("Open folder")
        data.setAccessibleName("Open folder")
        data_row.addWidget(QLabel("Path"), 0, 0)
        data_row.addWidget(path, 0, 1)
        data_row.addWidget(data, 0, 2)
        layout.addLayout(data_row)
        layout.addStretch()

        self.categories.setCurrentRow(PAGES.index(page) if page in PAGES else 0)
        self._editor_selected()

    def part(self, name: str) -> QWidget:
        """One of the larger pages."""
        if name not in self._parts:
            layout, kind = self._later[name]
            self._parts[name] = kind(self.window, _heading)
            layout.addWidget(self._parts[name], name == "Projects")
            if name != "Projects":
                layout.addStretch()
        return self._parts[name]

    @property
    def projects(self) -> ProjectsPage:
        return self.part("Projects")

    @property
    def notifications(self) -> NotifyPage:
        return self.part("Notifications")

    @property
    def review(self) -> ReviewPage:
        return self.part("Review")

    @property
    def rules(self) -> RulePage:
        return self.part("Rules")

    @property
    def words(self) -> WordPage:
        return self.part("Private words")

    def _build_page(self, store):
        layout = self._add_page("Build", "hammer")
        options = self.window.builds.options()
        layout.addWidget(_heading("Patches"))
        steps = _fields()
        self.auto = {}
        for row, (step, name) in enumerate(
            ((TEST, "Test before applying"), (LATER, "Build after applying"))
        ):
            box = QComboBox()
            box.setAccessibleName(name)
            for scope, text in (
                (OFF, "Off"),
                (STUDIO, "C++ and .NET repositories"),
                (ALL, "All repositories"),
            ):
                box.addItem(text, scope)
            box.setCurrentIndex(max(0, box.findData(self.window.builds.scope(step))))
            self.auto[step] = box
            tip = "Each repository can have its own choice under Builds, Setup"
            steps.addWidget(explained(QLabel(name), tip), row, 0)
            steps.addWidget(box, row, 1)
        layout.addLayout(steps)
        layout.addWidget(
            explained(
                _heading("Build guard"),
                "Watches every build and test, also those of .NET, Python and own commands",
            )
        )
        limits = _fields()
        self.build_memory = Stepper(*guard.SHARES, options.share, "%", "Memory limit")
        self.build_memory.box.setSingleStep(5)
        self.memory_text = _note(name="dim")
        self.build_memory.box.valueChanged.connect(self._show_limit)
        cores = os.cpu_count() or 1
        self.build_jobs = Stepper(0, max(cores, options.jobs), options.jobs, "", "Compilers")
        self.build_jobs.box.setSpecialValueText("Auto")
        limits.addWidget(
            explained(QLabel("Memory limit"), "A build ends before it uses more of the memory"),
            0,
            0,
        )
        limits.addWidget(self.memory_text, 0, 1)
        limits.addWidget(self.build_memory, 0, 2)
        tip = "Files that are compiled at the same time. Auto looks at the free memory."
        limits.addWidget(explained(QLabel("Compilers at once"), tip), 1, 0)
        limits.addWidget(self.build_jobs, 1, 2)
        layout.addLayout(limits)
        layout.addWidget(_heading("Programs"))
        programs = _fields()
        self.msbuild = QLineEdit(options.msbuild)
        self.msbuild.setObjectName("path")
        self.msbuild.setPlaceholderText("Found automatically when empty")
        self.build_variables = QLineEdit(store.get("build_variables", "") or "")
        self.build_variables.setObjectName("path")
        self.build_variables.setPlaceholderText("NAME=value; OTHER=value")
        for row, (name, field) in enumerate(
            (("MSBuild", self.msbuild), ("Variables", self.build_variables))
        ):
            field.setAccessibleName(name)
            label = QLabel(name)
            tip = "Environment variables for every build" if field is self.build_variables else ""
            programs.addWidget(explained(label, tip) if tip else label, row, 0)
            programs.addWidget(field, row, 1)
        programs.addWidget(_browse(self._choose_msbuild), 0, 2)
        layout.addLayout(programs)
        self.catch_crashes = Switch(
            "Crash catcher", "Find the line and the calls when a started program crashes"
        )
        self.catch_crashes.setChecked(store.get("catch_crashes", True) is not False)
        layout.addWidget(self.catch_crashes)
        layout.addWidget(
            explained(_heading("Test copies"), "Patches are tested here before they are applied")
        )
        copies = _fields()
        self.test_copies = QLineEdit(store.get("test_copies", "") or "")
        self.test_copies.setObjectName("path")
        self.test_copies.setPlaceholderText(str(self.window.builds.copies))
        self.test_copies.setAccessibleName("Folder of the test copies")
        self.clear_copies = QPushButton(icons.icon("trash"), " Delete")
        self.clear_copies.setToolTip("They are made again when needed")
        self.clear_copies.clicked.connect(self._clear_copies)
        copies.addWidget(QLabel("Folder"), 0, 0)
        copies.addWidget(self.test_copies, 0, 1)
        copies.addWidget(_browse(self._choose_copies), 0, 2)
        layout.addLayout(copies)
        row = QHBoxLayout()
        row.addWidget(self.clear_copies)
        row.addStretch()
        layout.addLayout(row)
        layout.addStretch()
        self._show_limit()
        self._space_job = None
        self._measure()

    def _show_limit(self, *_):
        share = self.build_memory.value()
        total = guard.memory().total
        self.memory_text.setText(
            f"{total * share / 100 / guard.GB:.0f} of {total / guard.GB:.0f} GB" if total else ""
        )

    def _measure(self):
        """Counting the files of all copies takes a moment."""
        if self._space_job is not None:
            return
        builds = self.window.builds
        job = Job(builds.space, self.window)
        self._space_job = job

        def finished():
            # the window may be gone by now
            if job.abandoned or not isValid(self) or self._space_job is not job:
                return
            self._space_job = None
            size = job.value or 0
            text = f" Delete ({size / guard.GB:.1f} GB)" if size >= guard.GB // 20 else " Delete"
            self.clear_copies.setText(text)
            self.clear_copies.setEnabled(size > 0 and not builds.testing())
            job.deleteLater()

        self.clear_copies.setEnabled(False)
        job.finished.connect(finished)
        job.start()

    def _clear_copies(self):
        if self._space_job is not None or self.window.builds.testing():
            return
        builds = self.window.builds
        job = Job(builds.clear_copies, self.window)
        self._space_job = job

        def finished():
            # the window may be gone by now
            if job.abandoned or not isValid(self) or self._space_job is not job:
                return
            self._space_job = None
            job.deleteLater()
            self._measure()

        self.clear_copies.setText(" Deleting…")
        self.clear_copies.setEnabled(False)
        job.finished.connect(finished)
        job.start()

    def _clear_ignored(self):
        self._ignored = []
        self.ignored_row.hide()

    def _choose_msbuild(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Locate MSBuild", "", "MSBuild (MSBuild.exe);;All files (*)"
        )
        if path:
            self.msbuild.setText(str(Path(path)))

    def _choose_copies(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder for test copies")
        if folder:
            self.test_copies.setText(str(Path(folder)))

    def _preview_theme(self, *_):
        """The theme changes at once, and is saved with the other settings."""
        appearance = getattr(QApplication.instance(), "_appearance", None)
        if appearance is not None:
            appearance.choose(self.theme.currentData())

    def _show_page(self, index: int):
        if PAGES[index] == "Hotkeys":
            self.hotkeys.build()
        elif PAGES[index] in self._later:
            self.part(PAGES[index])
        self.pages.setCurrentIndex(index)

    def _add_page(self, name: str, icon_name: str, scrolls: bool = False) -> QVBoxLayout:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(4)
        title = QLabel(name)
        title.setObjectName("pageTitle")
        title.setContentsMargins(8, 0, 8, 4)
        layout.addWidget(title)
        if scrolls:
            area = QScrollArea()
            area.setObjectName("settingsScroll")
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.Shape.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(page)
            self.pages.addWidget(area)
        else:
            self.pages.addWidget(page)
        self.categories.addItem(QListWidgetItem(icons.icon(icon_name), name))
        return layout

    def _link_options(self, key: str, on: bool):
        current = {name: box.isChecked() for name, box in self.options.items()}
        for name, state in linked_options(key, on, current).items():
            self.options[name].setChecked(state)

    def _choose_git(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Locate Git", "", "Git (git.exe git);;All files (*)"
        )
        if path:
            self.git_path.setText(path)

    def _choose_editor(self):
        key = self.editor.currentData()
        label = LABELS.get(key, "editor")
        path, _ = QFileDialog.getOpenFileName(
            self, f"Locate {label}", "", "Programs (*.exe);;All files (*)"
        )
        if path:
            self.editor_path.setText(str(Path(path)))

    def _editor_selected(self, *_):
        key = self.editor.currentData()
        custom = key == "custom"
        for widget in (self.command_label, self.editor_command):
            widget.setVisible(custom)
        for widget in (self.program_label, self.editor_path):
            widget.setVisible(not custom)
        self.editor_browse.setVisible(key in DETECTED)
        self.editor_path.setReadOnly(key not in DETECTED)
        self.editor_path.setPlaceholderText(
            "Not found. Choose the program with Browse." if key in DETECTED else "No editor found"
        )
        found = None if custom else resolve_editor(key, "", self._other_paths(key))
        self._found_editor = found.executable if found else ""
        self._show_program()

    def _other_paths(self, key: str) -> dict:
        """Auto picks between all editors, so it knows the chosen files too."""
        return self._editor_paths if key not in DETECTED else {}

    def _show_program(self):
        """The program in use: the chosen file, otherwise the one that was found."""
        chosen = self._editor_paths.get(self.editor.currentData(), "")
        with QSignalBlocker(self.editor_path):
            self.editor_path.setText(chosen or self._found_editor)
            self.editor_path.setCursorPosition(0)
        self._check_editor()

    def _editor_path_changed(self, text):
        key = self.editor.currentData()
        if key in DETECTED:
            value = text.strip().strip('"')
            # a program that was found is looked up again next time, because it may move
            if value and value != self._found_editor:
                self._editor_paths[key] = value
            else:
                self._editor_paths.pop(key, None)
        self._check_editor()

    def _check_editor(self, *_):
        key = self.editor.currentData()
        problem = ""
        chosen = self._editor_paths.get(key, "")
        if key in DETECTED and chosen and not Path(chosen).is_file():
            problem = "This file does not exist."
        elif key == "custom":
            try:
                resolve_editor(key, self.editor_command.text())
            except ValueError as exc:
                problem = str(exc)
        self.editor_problem.setText(problem)
        self.editor_problem.setVisible(bool(problem))

    def done(self, result):
        # a field that is still open takes what was typed in it
        if (focused := self.focusWidget()) is not None:
            focused.clearFocus()
        if "Projects" in self._parts:
            self.projects.finish()
        if "Private words" in self._parts:
            self.words.words.add_typed()
            self.words.close_jobs()
        job, self._space_job = self._space_job, None
        if job is not None:
            job.token.cancel()
            self.window.retire(job)
        super().done(result)

    def _chosen_kinds(self) -> list[str]:
        return [kind for kind, box in self.menu_kinds.items() if box.isChecked()]

    def _part_values(self) -> dict:
        """Of a page that nobody opened the values stay as they are."""
        window, opened = self.window, self._parts
        wishes, order, moves = window.notifier.wishes, window.review_order, window.moved_code
        rules, groups, checks = window.own_rules, window.private_words, window.option("check_words")
        if "Notifications" in opened:
            wishes = self.notifications.wishes()
        if "Review" in opened:
            order, moves = self.review.order(), self.review.moves()
        if "Rules" in opened:
            rules = self.rules.rules()
        if "Private words" in opened:
            groups, checks = self.words.groups(), self.words.on.isChecked()
        return {
            NOTIFICATIONS: wishes.dump(),
            "review_order": order.dump(),
            "moved_code": moves.dump(),
            "own_rules": [rule.dump() for rule in rules],
            "check_words": checks,
            "private_words": [group.dump() for group in groups],
        }

    def values(self) -> dict:
        paths = {
            key: value
            for key, value in self._editor_paths.items()
            if key in DETECTED and isinstance(value, str) and value
        }
        return {
            "git": self.git_path.text().strip(),
            "theme": self.theme.currentData(),
            "profile_pictures": self.faces.isChecked(),
            **{f"auto_{step}": box.currentData() for step, box in self.auto.items()},
            "build_memory": self.build_memory.value(),
            "catch_crashes": self.catch_crashes.isChecked(),
            "self_update": self.self_update.isChecked(),
            "build_jobs": self.build_jobs.value(),
            "msbuild": self.msbuild.text().strip().strip('"'),
            "build_variables": self.build_variables.text().strip(),
            "test_copies": self.test_copies.text().strip().strip('"'),
            "font_size": self.font_size.value(),
            "code_font": self.code_font.currentFont().family(),
            "picture_view": self.picture_view.currentData(),
            "editor": self.editor.currentData(),
            "editor_command": self.editor_command.text().strip(),
            "editor_paths": paths,
            "menu_kinds": self._chosen_kinds(),
            "ignored_secrets": self._ignored,
            "hotkeys": dict(self.hotkeys.chosen),
            **self._part_values(),
            **{key: box.isChecked() for key, box in self.options.items()},
            **{key: box.isChecked() for key, box in self.report_options.items()},
        }


def _shown(names, limit: int = 3) -> str:
    text = ", ".join(names[:limit])
    return text + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def describe_update(state) -> str:
    """One or two sentences about a repository that is not simply up to date."""
    if state.status == "failed":
        return f"{state.problem} So the repository may be out of date."
    if state.status == "diverged":
        own = "1 commit" if state.ahead == 1 else f"{state.ahead} commits"
        return (
            f"{state.branch} has {own} the server does not have, and {state.upstream} has "
            f"{state.missing} you don't have. FlowCodr does not merge them. Pull in your Git "
            "program."
        )
    return f"{state.branch} is {state.missing} behind {state.upstream}."


class UpdateDialog(QDialog):
    """Asks what to do about repositories that are not up to date.

    `items` holds (state, outlook, files the update shares with the patch)."""

    def __init__(self, window, kind: str, items: list):
        super().__init__(window)
        self.choice = "cancel"
        self.setMinimumWidth(520)
        states = [state for state, _, _ in items]
        behind = [state for state in states if state.status == "behind"]
        failed = [state for state in states if state.status == "failed"]
        single = states[0] if len(states) == 1 else None
        if single is None:
            title = f"{len(states)} repositories need a look"
        elif single.status == "behind":
            title = f"{single.name} has an update"
        elif single.status == "diverged":
            title = f"{single.name} and its server differ"
        else:
            title = f"{single.name} could not be checked"
        self.setWindowTitle("Updates")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("bigTitle")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        can_update = bool(behind)
        for state, outlook, shared in items:
            text = describe_update(state)
            layout.addWidget(self._text(text if single else f"{state.name}: {text}", "text"))
            if single and state.commits:
                layout.addWidget(self._commits(state))
            if state.status == "behind":
                layout.addWidget(self._text(self._effect(kind, outlook, shared, single), "dim"))
                if kind == "commit" and shared:
                    can_update = False
        held = [state for state in states if state.behind]
        if kind == "apply" and held and window and window.option("commit_after_apply"):
            skipped = "Apply only" if single else "Apply without updating"
            text = f"{skipped} changes the files and leaves the commit to you, because a push "
            layout.addWidget(self._text(text + "would be refused.", "dim"))
        self.stop = QCheckBox(f"Don't check {single.name} for updates again" if single else "")
        layout.addSpacing(4)
        layout.addWidget(self.stop)
        self.stop.setVisible(single is not None)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        again = any(shared for _, _, shared in items)
        verb = "commit" if kind == "commit" else "review again" if single and again else "apply"
        if failed and not behind:
            self._choice(row, "Try again", "retry", "refresh")
        skip = f"{kind.capitalize()} anyway" if failed and single else f"{kind.capitalize()} only"
        if single is None:
            skip = f"{kind.capitalize()} without updating"
        self._choice(row, skip, "skip", "commit" if kind == "commit" else "bolt")
        if can_update:
            main = self._choice(row, f"Update and {verb}", "update", "save")
            main.setObjectName("primary")
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        layout.addLayout(row)
        first = "update" if can_update else "retry" if failed and not behind else ""
        self._focus = next((b for b in self.buttons() if b.property("choice") == first), cancel)
        self._focus.setDefault(True)
        self._focus.setFocus()

    @staticmethod
    def _text(text: str, name: str) -> QLabel:
        label = _note(text, name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _commits(self, state) -> QLabel:
        lines = [
            f"{c.short}  {_cut(c.subject, 38)}  ({_cut(c.author, 14)})" for c in state.commits[:6]
        ]
        if state.behind > len(lines):
            lines.append(f"and {state.behind - len(lines)} more")
        label = QLabel("\n".join(lines))
        label.setObjectName("commitText")
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    @staticmethod
    def _effect(kind: str, outlook: str, shared: list, single) -> str:
        if not shared:
            return f"The update does not touch the files of {'this patch' if single else 'your patches'}."
        if kind == "commit":
            return (
                f"The update also changes {_shown(shared)}, which you have changed here. So it "
                "cannot be installed before this commit. Commit, then pull in your Git program."
            )
        if outlook == "applied":
            return "The update already contains this patch."
        if outlook == "conflict":
            return (
                f"The update also changes {_shown(shared)}, and the patch does not fit that "
                "version. After the update you need a new patch."
            )
        return f"The update also changes {_shown(shared)}, so you review the patch once more."

    def _choice(self, row, text: str, choice: str, icon_name: str) -> QPushButton:
        button = QPushButton(icons.icon(icon_name, "void" if choice == "update" else "dim"), "")
        button.setText(f" {text}")
        button.setProperty("choice", choice)
        button.clicked.connect(lambda: self._choose(choice))
        row.addWidget(button)
        return button

    def buttons(self) -> list[QPushButton]:
        return [b for b in self.findChildren(QPushButton) if b.property("choice")]

    def _choose(self, choice: str):
        self.choice = choice
        self.accept()

    def stops_checking(self) -> bool:
        return self.stop.isVisibleTo(self) and self.stop.isChecked()


class PatchAllDialog(QDialog):
    """The one question before every open patch is applied, committed and pushed."""

    ROWS = 12

    def __init__(self, window, tabs: list, left_out: list[tuple[str, str]], single: bool = False):
        super().__init__(window)
        name = "Patch" if single else "Patch all"
        self.setWindowTitle(name)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        noun = "1 patch" if len(tabs) == 1 else f"{len(tabs)} patches"
        heading = QLabel(f"Apply, commit and push {noun}?")
        heading.setObjectName("bigTitle")
        layout.addWidget(heading)
        rows = [(tab.title(), Path(tab.patch_root()).name, "") for tab in tabs]
        rows += [(title, problem, "left out") for title, problem in left_out]
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(2, 1)
        for i, (title, place, out) in enumerate(rows[: self.ROWS]):
            grid.addWidget(
                icon_label("alert" if out else "patch", "warn" if out else "dim", 14), i, 0
            )
            grid.addWidget(self._line(_cut(title, 44), "dim" if out else "text", title), i, 1)
            text = f"Left out, {place}" if out else place
            grid.addWidget(self._line(text, "warnNote" if out else "dim", text), i, 2)
        layout.addLayout(grid)
        if len(rows) > self.ROWS:
            layout.addWidget(_note(f"and {len(rows) - self.ROWS} more", "dim"))
        files = sum(len(tab.patch.files) for tab in tabs if tab.stage == "review")
        seen = sum(len(tab._reviewed) for tab in tabs if tab.stage == "review")
        facts = []
        if seen < files:
            facts.append(f"{files - seen} of {files} files not reviewed")
        if any(tab.stage == "review" for tab in tabs):
            facts.append("outdated repositories are updated first")
        text = ", ".join(facts)
        if text:
            layout.addWidget(_note(text[0].upper() + text[1:], "dim"))
        layout.addSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        self.accept_button = QPushButton(icons.icon("bolt", "ink", None), f" {name}")
        self.accept_button.setObjectName("patchAll")
        self.accept_button.clicked.connect(self.accept)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.accept_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.accept_button.setDefault(True)
        self.accept_button.setFocus()

    @staticmethod
    def _line(text: str, name: str, tip: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setToolTip(tip)
        return label


class LeakDialog(QDialog):
    """What looks like a secret or is private, before it gets into a commit or to the server."""

    ROWS = 8

    def __init__(self, window, name: str, kind: str, leaks, problem: str = ""):
        super().__init__(window)
        self.window = window
        self.kind = kind
        # the finding to show in the comparison instead of an answer
        self.place = None
        self.rows: dict[str, list[QWidget]] = {}
        self._private = {leak.mark for leak in leaks if leak.private}
        only_words = bool(leaks) and all(leak.private for leak in leaks)
        self.setWindowTitle("Private words" if only_words else "Secret check")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(icon_label("alert", "warn", 20))
        self.title = QLabel()
        self.title.setObjectName("bigTitle")
        head.addWidget(self.title)
        head.addStretch()
        target = QLabel(_cut(name, 40))
        target.setObjectName("dim")
        target.setTextFormat(Qt.TextFormat.PlainText)
        target.setToolTip(name)
        head.addWidget(target)
        layout.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(2, 1)
        for i, leak in enumerate(leaks[: self.ROWS]):
            text = QLabel(leak.kind)
            value = QLabel(leak.shown)
            value.setFont(mono(9.5))
            value.setObjectName("dim" if not leak.private else "warnText")
            where = QToolButton()
            where.setObjectName("statusAction")
            where.setText(_cut_middle(leak.place, 52))
            where.setToolTip(leak.place)
            where.setCursor(Qt.CursorShape.PointingHandCursor)
            where.clicked.connect(lambda _=False, leak=leak: self._show(leak))
            # a line of an earlier commit is not on screen
            where.setEnabled(
                not leak.commit and bool(leak.line) and leak.path not in (MESSAGE, AUTHOR)
            )
            ignore = QPushButton("Ignore")
            ignore.setObjectName("ghost")
            ignore.setAutoDefault(False)
            ignore.setToolTip("Allow in this repository" if leak.private else "Not a secret")
            ignore.setAccessibleName(f"Ignore {leak.kind} in {leak.place}")
            ignore.clicked.connect(lambda _=False, leak=leak: self._ignore(leak))
            for column, part in enumerate((text, value, where, ignore)):
                if isinstance(part, QLabel):
                    part.setTextFormat(Qt.TextFormat.PlainText)
                grid.addWidget(part, i, column, Qt.AlignmentFlag.AlignLeft)
            self.rows.setdefault(leak.mark, []).extend((text, value, where, ignore))
        layout.addLayout(grid)
        self.more = max(0, len(leaks) - self.ROWS)
        self.unknown = bool(problem)
        if self.more:
            layout.addWidget(_note(f"and {self.more} more", "dim"))
        if problem:
            layout.addWidget(_note(problem, "dim"))
        self.risk = _note(
            "Once pushed it stays in the history, also when it is deleted later.", "dim"
        )
        layout.addWidget(self.risk)
        self.risk.setVisible(bool(leaks))
        layout.addSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        self.go = QPushButton()
        self.go.setAutoDefault(False)
        self.go.clicked.connect(self.accept)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        row.addWidget(self.go)
        row.addWidget(self.cancel)
        layout.addLayout(row)
        self.cancel.setDefault(True)
        self.cancel.setFocus()
        self._count()

    def _count(self):
        left = len(self.rows) + self.more
        private = bool(self.rows) and self.rows.keys() <= self._private
        found = "Private word" if private else "Possible secret"
        found += "" if left == 1 else "s"
        self.title.setText(found if left else "Not checked" if self.unknown else "Nothing found")
        verb = self.kind.capitalize()
        self.go.setText(f"{verb} anyway" if left or self.unknown else verb)
        self.risk.setVisible(bool(left))

    def _ignore(self, leak):
        self.window.ignore_secret(leak.mark)
        for part in self.rows.pop(leak.mark, ()):
            part.hide()
        self._count()

    def _show(self, leak):
        self.place = leak
        self.reject()


def _cut_middle(text: str, limit: int) -> str:
    half = (limit - 1) // 2
    return text if len(text) <= limit else f"{text[:half]}…{text[-half:]}"


class CleanupDialog(QDialog):
    """The comments a patch adds, all ticked, to take them out. `found` holds the files."""

    def __init__(self, window, found: list):
        super().__init__(window)
        self.found = found
        self.setWindowTitle("Remove new comments")
        rows = sum(len(item.comments) + 1 for item in found)
        self.resize(760, max(260, min(560, 170 + 28 * rows)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(4)
        title = QLabel("New comments")
        title.setObjectName("bigTitle")
        head.addWidget(title)
        head.addStretch()
        self.all_button = QToolButton()
        self.all_button.setObjectName("ghost")
        self.all_button.setIcon(icons.icon("check"))
        self.all_button.setToolTip("Tick or untick everything")
        self.all_button.setAccessibleName("Tick or untick everything")
        self.all_button.clicked.connect(self._toggle_all)
        head.addWidget(self.all_button)
        layout.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setObjectName("repoChoices")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(18)
        self.tree.setUniformRowHeights(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        for item in found:
            folder, _, name = item.path.rpartition("/")
            row = QTreeWidgetItem([f"{name}  ({folder})" if folder else name])
            row.setData(0, Qt.ItemDataRole.UserRole, item.index)
            row.setFont(0, mono(9, True))
            row.setToolTip(0, item.path)
            _, color = file_tag(item.path)
            row.setIcon(0, icons.icon("file-code", color))
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsAutoTristate)
            row.setSizeHint(0, QSize(0, 28))
            for comment in item.comments:
                text = " ".join(comment.text.split())
                child = QTreeWidgetItem([f"{comment.line:>5}   {text}"])
                child.setData(0, Qt.ItemDataRole.UserRole, comment)
                child.setFont(0, mono(9))
                child.setForeground(0, QColor(C.DIM))
                child.setToolTip(0, comment.text)
                child.setCheckState(0, Qt.CheckState.Checked)
                row.addChild(child)
            self.tree.addTopLevelItem(row)
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._count)
        layout.addWidget(self.tree, 1)
        bottom = QHBoxLayout()
        bottom.addStretch()
        self.remove = QPushButton(icons.icon("comment-off", "void"), "")
        self.remove.setObjectName("primary")
        self.remove.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.remove)
        bottom.addWidget(cancel)
        layout.addLayout(bottom)
        self._count()
        self.remove.setDefault(True)
        self.remove.setFocus()

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def chosen(self) -> dict[int, tuple]:
        """The ticked comments by file."""
        result = {}
        for row in self._rows():
            ticked = tuple(
                row.child(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(row.childCount())
                if row.child(i).checkState(0) == Qt.CheckState.Checked
            )
            if ticked:
                result[row.data(0, Qt.ItemDataRole.UserRole)] = ticked
        return result

    def _count(self, *_):
        count = sum(len(comments) for comments in self.chosen().values())
        noun = "comment" if count == 1 else "comments"
        self.remove.setText(f" Remove {count} {noun}")
        self.remove.setEnabled(count > 0)

    def _toggle_all(self):
        rows = self._rows()
        full = all(row.checkState(0) == Qt.CheckState.Checked for row in rows)
        state = Qt.CheckState.Unchecked if full else Qt.CheckState.Checked
        for row in rows:
            for i in range(row.childCount()):
                row.child(i).setCheckState(0, state)


class ProblemDialog(QDialog):
    """Asks what went wrong, to put it into a message for an agent."""

    def __init__(self, window, name: str, text: str = ""):
        super().__init__(window)
        self.setWindowTitle("Message for Claude")
        self.resize(720, 400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("What went wrong?")
        title.setObjectName("bigTitle")
        head.addWidget(title)
        head.addStretch()
        target = QLabel(name)
        target.setObjectName("hoverPlace")
        target.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(target)
        layout.addLayout(head)
        self.editor = QPlainTextEdit(text)
        self.editor.setObjectName("commitEditor")
        self.editor.setPlaceholderText(
            "Paste the build output or the error, or describe the problem.\n\n"
            "The code it names and the changes of the patch are added for you."
        )
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.textChanged.connect(self._changed)
        layout.addWidget(self.editor, 1)
        bottom = QHBoxLayout()
        self.clear = QPushButton(icons.icon("x"), " Clear")
        self.clear.setObjectName("ghost")
        self.clear.clicked.connect(self.editor.clear)
        bottom.addWidget(self.clear)
        bottom.addStretch()
        self.copy = QPushButton(icons.icon("copy", "void"), " Copy message")
        self.copy.setObjectName("primary")
        self.copy.setToolTip("Copy the message with the code (Ctrl+Enter)")
        self.copy.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.copy)
        bottom.addWidget(cancel)
        layout.addLayout(bottom)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self._accept)
        self._changed()
        (self.copy if text else self.editor).setFocus()

    def _changed(self):
        filled = bool(self.text())
        self.copy.setEnabled(filled)
        self.clear.setVisible(filled)

    def _accept(self):
        if self.copy.isEnabled():
            self.accept()

    def text(self) -> str:
        return self.editor.toPlainText().strip()


class AboutDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("About")
        self.setFixedWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(16)
        logo = QLabel()
        logo.setPixmap(app_pixmap(64, self.devicePixelRatioF()))
        top.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)
        head = QVBoxLayout()
        head.setSpacing(4)
        head.addStretch()
        head.addWidget(_wordmark(16))
        version = QLabel(f"Version {__version__}")
        version.setObjectName("dim")
        head.addWidget(version)
        head.addStretch()
        top.addLayout(head, 1)
        layout.addLayout(top)
        layout.addWidget(rule())
        facts = QGridLayout()
        facts.setHorizontalSpacing(14)
        facts.setVerticalSpacing(5)
        rows = (
            ("Git", window.git_version or "not found"),
            ("Qt", f"{qVersion()}  (PySide6 {pyside_version})"),
            ("Python", f"{platform.python_version()}  {platform.machine() or ''}".strip()),
            ("Data", str(window.store.folder)),
        )
        for i, (name, value) in enumerate(rows):
            key = QLabel(name)
            key.setObjectName("faint")
            text = QLabel(value)
            text.setObjectName("mono")
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            facts.addWidget(key, i, 0, Qt.AlignmentFlag.AlignTop)
            facts.addWidget(text, i, 1)
        facts.setColumnStretch(1, 1)
        layout.addLayout(facts)
        layout.addWidget(rule())
        bottom = QHBoxLayout()
        credit = QLabel("Made by flowden. MIT license.")
        credit.setObjectName("faint")
        bottom.addWidget(credit, 1)
        source = QPushButton(icons.icon("external"), " GitHub")
        source.setToolTip(REPOSITORY_URL)
        source.setAutoDefault(False)
        source.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        source.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPOSITORY_URL)))
        bottom.addWidget(source)
        layout.addLayout(bottom)
        self.setFocus()
