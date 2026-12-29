"""The pages that decide how a repository is built: its setup and the settings of its projects."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStyledItemDelegate,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import builder, icons, testcopy
from .builder import Setup
from .components import ElidedLabel, SearchField, Switch
from .patch import PatchError
from .solution import Mode, Solution, find, read
from .theme import C
from .toolchain import Studio, ToolError, installed
from .vcxproj import CATALOG, SETTINGS, ProjectFile, Setting, join_list, split_list

ROLE_KEY = Qt.ItemDataRole.UserRole


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("cardTitle")
    label.setContentsMargins(8, 10, 8, 0)
    return label


def small_button(icon_name: str, tip: str, slot) -> QToolButton:
    button = QToolButton()
    button.setIcon(icons.icon(icon_name))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(" (")[0])
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(slot)
    return button


class Dropdown(QComboBox):
    """The wheel scrolls the page, and only changes a value that has the focus."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


@dataclass(frozen=True)
class Facts:
    """What a job found out about a repository."""

    solutions: tuple[str, ...] = ()
    solution: Solution | None = None
    studios: tuple[Studio, ...] = ()
    studio: Studio | None = None
    toolsets: tuple[str, ...] = ()
    protected: bool = False
    outside: str = ""
    problem: str = ""


def look_at(root: Path, setup: Setup, options) -> Facts:
    """Everything the setup page shows. Reads files and asks for installations, so for a job."""
    names = [path.relative_to(root).as_posix() for path in find(root)]
    if setup.solution and setup.solution not in names:
        names.insert(0, setup.solution)
    if not names:
        return Facts(problem="No Visual Studio solution")
    studios = installed()
    problem, solution, studio, needed = "", None, None, set()
    try:
        solution = read(root / (setup.solution or names[0]))
        modes = [m for m in (solution.find_mode(key) for key in setup.modes) if m]
        needed = builder.needed_toolsets(solution, modes or solution.modes[:1])
        studio, problem = builder.studio_for(solution, modes, setup, options)
    except ToolError as exc:
        problem = str(exc)
    except PatchError as exc:
        return Facts(tuple(names), None, studios, problem=str(exc))
    return Facts(
        tuple(names),
        solution,
        studios,
        studio,
        tuple(sorted(needed)),
        builder.protects_itself(solution),
        testcopy.leads_outside(root, solution),
        problem,
    )


class ModeList(QListWidget):
    """The configurations of a solution. What is ticked is built, from top to bottom."""

    edited = Signal()
    ROW = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modes")
        self.setAccessibleName("Configurations")
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.itemChanged.connect(lambda *_: self.edited.emit())
        self.model().rowsMoved.connect(lambda *_: self.edited.emit())

    def show_modes(self, modes: tuple[Mode, ...], chosen: tuple[str, ...]):
        with QSignalBlocker(self):
            self.clear()
            by_key = {mode.key: mode for mode in modes}
            order = [key for key in chosen if key in by_key]
            order += [key for key in by_key if key not in order]
            for key in order:
                item = QListWidgetItem(icons.icon("grip"), str(by_key[key]))
                item.setData(ROLE_KEY, key)
                item.setSizeHint(QSize(100, self.ROW))
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsDragEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                ticked = key in chosen
                item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
                self.addItem(item)
        self.setFixedHeight(max(1, self.count()) * self.ROW + 2)

    def chosen(self) -> tuple[str, ...]:
        items = (self.item(i) for i in range(self.count()))
        return tuple(i.data(ROLE_KEY) for i in items if i.checkState() == Qt.CheckState.Checked)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step and event.modifiers() & Qt.KeyboardModifier.AltModifier:
            row = self.currentRow()
            if 0 <= row + step < self.count():
                item = self.takeItem(row)
                self.insertItem(row + step, item)
                self.setCurrentRow(row + step)
                self.edited.emit()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        before = item.checkState() if item else None
        super().mouseReleaseEvent(event)
        # the whole row ticks its box
        if item is not None and item is self.currentItem() and item.checkState() == before:
            if (event.position().toPoint() - self._pressed).manhattanLength() < 6:
                other = before == Qt.CheckState.Checked
                item.setCheckState(Qt.CheckState.Unchecked if other else Qt.CheckState.Checked)

    def mousePressEvent(self, event):
        self._pressed = event.position().toPoint()
        super().mousePressEvent(event)


class SetupPage(QScrollArea):
    """Every change is saved at once."""

    edited = Signal(object)
    refresh_wanted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("setupPage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.root = ""
        self.setup = Setup()
        self.facts = Facts()
        page = QWidget()
        page.setObjectName("setupBody")
        outer = QHBoxLayout(page)
        outer.setContentsMargins(16, 14, 16, 24)
        column = QVBoxLayout()
        column.setSpacing(6)
        outer.addLayout(column, 1)
        outer.addStretch(0)
        self.setWidget(page)
        self.note = QLabel()
        self.note.setObjectName("commitProblem")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.hide()
        column.addWidget(self.note)
        grid = self._grid(column)
        self.solution = self._dropdown(grid, 0, "Solution")
        self.studio = self._dropdown(grid, 1, "Visual Studio")
        self.toolset = self._dropdown(grid, 2, "Toolset")
        self.solution.activated.connect(self._solution_chosen)
        self.studio.activated.connect(lambda *_: self._edit(studio=self.studio.currentData()))
        self.toolset.activated.connect(lambda *_: self._edit(toolset=self.toolset.currentData()))
        column.addWidget(heading("Build"))
        self.modes = ModeList()
        self.modes.edited.connect(lambda: self._edit(modes=self.modes.chosen()))
        column.addWidget(self.modes)
        column.addWidget(heading("Patches"))
        self.test_first = Switch("Test build before applying")
        self.test_first.toggled.connect(lambda on: self._edit(test_first=on))
        self.build_after = Switch("Build after applying")
        self.build_after.toggled.connect(lambda on: self._edit(build_after=on))
        column.addWidget(self.test_first)
        column.addWidget(self.build_after)
        tests = self._grid(column)
        self.test_mode = self._dropdown(tests, 0, "Test with")
        self.test_mode.activated.connect(self._test_chosen)
        self.place = QLabel()
        self.place.setObjectName("dim")
        tests.addWidget(self.place, 1, 1)
        column.addWidget(heading("After the build"))
        more = self._grid(column)
        self.protect = QLineEdit()
        self.protect.setObjectName("path")
        self.protect.setAccessibleName("VMProtect project")
        self.protect.editingFinished.connect(self._protect_typed)
        self.protect_button = small_button("folder", "Browse", self._choose_protect)
        self._row(more, 0, "VMProtect", self.protect, self.protect_button)
        self.after = QLineEdit()
        self.after.setObjectName("path")
        self.after.setPlaceholderText('"C:\\Tools\\sign.exe" "{output}"')
        self.after.setToolTip("{output}  {folder}  {repository}  {configuration}  {platform}")
        self.after.setAccessibleName("Program")
        self.after.editingFinished.connect(lambda: self._edit(after=self.after.text().strip()))
        self._row(more, 1, "Program", self.after)
        self.arguments = QLineEdit()
        self.arguments.setObjectName("path")
        self.arguments.setPlaceholderText("-p:Name=Value")
        self.arguments.setAccessibleName("MSBuild options")
        self.arguments.editingFinished.connect(
            lambda: self._edit(arguments=self.arguments.text().strip())
        )
        column.addWidget(heading("MSBuild"))
        options = self._grid(column)
        self._row(options, 0, "Options", self.arguments)
        column.addStretch()
        page.setMaximumWidth(760)

    @staticmethod
    def _grid(column) -> QGridLayout:
        grid = QGridLayout()
        grid.setContentsMargins(8, 0, 8, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 110)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        return grid

    @staticmethod
    def _row(grid, row: int, name: str, field: QWidget, button: QWidget | None = None):
        grid.addWidget(QLabel(name), row, 0)
        grid.addWidget(field, row, 1, 1, 1 if button is not None else 2)
        if button is not None:
            grid.addWidget(button, row, 2)

    def _dropdown(self, grid, row: int, name: str) -> Dropdown:
        box = Dropdown()
        box.setAccessibleName(name)
        self._row(grid, row, name, box)
        return box

    # showing

    def show_setup(self, root: str, setup: Setup, facts: Facts):
        typing = root == self.root
        self.root, self.setup, self.facts = root, setup, facts
        blocked = (self.test_first, self.build_after, self.modes)
        for widget in blocked:
            widget.blockSignals(True)
        try:
            self._fill(typing)
        finally:
            for widget in blocked:
                widget.blockSignals(False)

    def _fill(self, typing: bool):
        setup, facts = self.setup, self.facts
        self.solution.clear()
        self.solution.addItems(facts.solutions)
        self.solution.setCurrentIndex(max(0, self.solution.findText(setup.solution)))
        self.solution.setEnabled(len(facts.solutions) > 1)
        self._fill_studios()
        self._fill_toolsets()
        modes = facts.solution.modes if facts.solution else ()
        self.modes.show_modes(modes, setup.modes)
        self.test_first.setChecked(setup.test_first)
        self.build_after.setChecked(setup.build_after)
        self.test_mode.clear()
        self.test_mode.addItem("Same configurations", ())
        for mode in modes:
            self.test_mode.addItem(str(mode), (mode.key,))
        index = next(
            (
                i
                for i in range(self.test_mode.count())
                if tuple(self.test_mode.itemData(i)) == setup.test_modes
            ),
            0,
        )
        self.test_mode.setCurrentIndex(index)
        self.test_mode.setEnabled(setup.test_first)
        self.place.setText("In the real folder, because the projects use files outside of it")
        self.place.setToolTip(facts.outside)
        self.place.setVisible(bool(facts.outside) and setup.test_first)
        # what is being typed stays
        for field, text in (
            (self.protect, setup.protect),
            (self.after, setup.after),
            (self.arguments, setup.arguments),
        ):
            if not (typing and field.hasFocus()):
                field.setText(text)
                field.setCursorPosition(0)
        self.protect.setPlaceholderText(
            "Runs in the project" if facts.protected else "Project file (.vmp)"
        )
        for widget in (self.protect, self.protect_button):
            widget.setEnabled(not facts.protected or bool(setup.protect))
        self.note.setText(facts.problem)
        self.note.setVisible(bool(facts.problem))

    def _fill_studios(self):
        found = self.facts.studio
        usual = f"Automatic ({found.name})" if found and not self.setup.studio else "Automatic"
        self.studio.clear()
        self.studio.addItem(usual, "")
        for studio in self.facts.studios:
            self.studio.addItem(f"{studio.name}  {studio.version}", str(studio.folder))
        index = self.studio.findData(self.setup.studio)
        if index < 0:
            self.studio.addItem(f"{self.setup.studio} (missing)", self.setup.studio)
            index = self.studio.count() - 1
        self.studio.setCurrentIndex(index)

    def _fill_toolsets(self):
        wanted = ", ".join(self.facts.toolsets)
        self.toolset.clear()
        self.toolset.addItem(f"As in the project ({wanted})" if wanted else "As in the project", "")
        have = sorted(self.facts.studio.toolsets) if self.facts.studio else []
        for name in dict.fromkeys([*have, *([self.setup.toolset] if self.setup.toolset else [])]):
            self.toolset.addItem(name, name)
        self.toolset.setCurrentIndex(max(0, self.toolset.findData(self.setup.toolset)))

    # editing

    def _edit(self, again: bool = True, **changes):
        setup = replace(self.setup, **changes)
        if setup == self.setup or not self.root:
            return
        self.setup = setup
        self.test_mode.setEnabled(setup.test_first)
        self.edited.emit(setup)
        if again:
            self.refresh_wanted.emit()

    def _solution_chosen(self, *_):
        name = self.solution.currentText()
        if name and name != self.setup.solution:
            # another solution has other configurations
            self._edit(solution=name, modes=(), test_modes=())

    def _test_chosen(self, *_):
        self._edit(test_modes=tuple(self.test_mode.currentData() or ()))

    def _protect_typed(self):
        text = self.protect.text().strip().strip('"')
        self._edit(protect=self._inside(text))

    def _inside(self, text: str) -> str:
        """Relative to the repository where possible, so it also holds after a move."""
        try:
            return Path(text).relative_to(self.root).as_posix() if text else ""
        except ValueError:
            return text

    def _choose_protect(self):
        start = str(Path(self.root))
        path, _ = QFileDialog.getOpenFileName(
            self, "VMProtect project", start, "VMProtect projects (*.vmp);;All files (*)"
        )
        if path:
            self.protect.setText(self._inside(str(Path(path))))
            self._protect_typed()


class ListDialog(QDialog):
    """One entry per line, for settings that hold a list or several commands."""

    def __init__(self, parent, setting: Setting, text: str):
        super().__init__(parent)
        self.setting = setting
        self.setWindowTitle(setting.label)
        self.setMinimumSize(560, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("commitEditor")
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setAccessibleName(setting.label)
        layout.addWidget(self.editor, 1)
        self.inherit = Switch("Keep inherited entries")
        layout.addWidget(self.inherit)
        self.inherit.setVisible(setting.kind == "list")
        if setting.kind == "list":
            entries, inherited = split_list(setting, text)
            self.editor.setPlainText("\n".join(entries))
            self.inherit.setChecked(inherited or not text)
        else:
            self.editor.setPlainText(text.replace("\r\n", "\n"))
        row = QHBoxLayout()
        row.addStretch()
        accept = QPushButton("OK")
        accept.setObjectName("primary")
        accept.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(accept)
        row.addWidget(cancel)
        layout.addLayout(row)

    def text(self) -> str:
        lines = self.editor.toPlainText().split("\n")
        if self.setting.kind == "list":
            return join_list(self.setting, lines, self.inherit.isChecked())
        return "\n".join(lines).strip()


@dataclass(frozen=True)
class Shown:
    """A setting as the table shows it."""

    setting: Setting
    text: str | None
    own: bool
    changed: bool = False
    # differs between the configurations that are edited together
    mixed: bool = False


def value_text(shown: Shown) -> str:
    if shown.mixed:
        return "Different"
    text = shown.text
    if text is None:
        text = shown.setting.usual
    if text is None or not text:
        return ""
    labels = {value.casefold(): label for value, label in shown.setting.choices}
    if text.casefold() in labels:
        return labels[text.casefold()]
    if shown.setting.kind == "list":
        entries, _ = split_list(shown.setting, text)
        return "; ".join(entries)
    return " ⏎ ".join(line.strip() for line in text.splitlines())


class ValueDelegate(QStyledItemDelegate):
    """The right field for each kind of setting, opened with one click."""

    def __init__(self, page):
        super().__init__(page.tree)
        self.page = page

    def sizeHint(self, option, index):
        return QSize(100, 28)

    def createEditor(self, parent, option, index):
        shown = index.data(ROLE_KEY)
        if shown is None or index.column() != 1:
            return None
        setting = shown.setting
        if setting.kind in ("list", "lines"):
            QTimer.singleShot(0, self.page, lambda: self.page.edit_list(shown))
            return None
        if setting.kind == "text":
            field = QLineEdit(parent)
            field.setObjectName("cell")
            return field
        box = QComboBox(parent)
        box.setObjectName("cell")
        box.addItem("Not set", None)
        for value, label in self.page.choices(setting):
            box.addItem(label, value)
        current = (shown.text or "").casefold()
        if shown.text and all(
            str(box.itemData(i) or "").casefold() != current for i in range(box.count())
        ):
            box.addItem(shown.text, shown.text)
        box.activated.connect(lambda *_: (self.commitData.emit(box), self.closeEditor.emit(box)))
        QTimer.singleShot(0, box, box.showPopup)
        return box

    def setEditorData(self, editor, index):
        shown = index.data(ROLE_KEY)
        text = "" if shown.mixed else shown.text or ""
        if isinstance(editor, QLineEdit):
            editor.setText(text)
            editor.selectAll()
            return
        rows = range(editor.count())
        found = next(
            (i for i in rows if str(editor.itemData(i) or "").casefold() == text.casefold()), 0
        )
        editor.setCurrentIndex(-1 if shown.mixed else found)

    def setModelData(self, editor, model, index):
        shown = index.data(ROLE_KEY)
        if isinstance(editor, QLineEdit):
            text = editor.text().strip()
            if text == (shown.text or "") and not shown.mixed:
                return
            self.page.set_value(shown.setting, text or None)
        elif editor.currentIndex() >= 0:
            self.page.set_value(shown.setting, editor.currentData())


class ProjectPage(QWidget):
    """The compiler and linker settings of a project. Changes become a patch."""

    edited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("content")
        self.root = ""
        self.solution: Solution | None = None
        self.studio: Studio | None = None
        # the files as they are, and with the changes
        self.saved: dict[Path, ProjectFile] = {}
        self._wanted = ""
        # changes in other repositories that wait for a review
        self._parked: dict[str, tuple[dict, dict]] = {}
        self.files: dict[Path, ProjectFile] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("fileBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(16)
        self.project = Dropdown()
        self.project.setAccessibleName("Project")
        self.project.currentIndexChanged.connect(self._project_chosen)
        self.mode = Dropdown()
        self.mode.setAccessibleName("Configuration")
        self.mode.currentIndexChanged.connect(lambda *_: self._show_values())
        self.search = SearchField("search", "Search settings")
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.project)
        row.addWidget(self.mode)
        row.addStretch(1)
        row.addWidget(self.search)
        layout.addWidget(bar)
        self.note = ElidedLabel()
        self.note.setObjectName("diffNote")
        self.note.hide()
        layout.addWidget(self.note)
        self.tree = QTreeWidget()
        self.tree.setObjectName("settings")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.setUniformRowHeights(True)
        self.tree.setAccessibleName("Project settings")
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.tree.setItemDelegateForColumn(1, ValueDelegate(self))
        self.tree.itemClicked.connect(self._clicked)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.installEventFilter(self)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(0, 260)
        layout.addWidget(self.tree, 1)
        self._rows: dict[str, QTreeWidgetItem] = {}
        self._build_rows()

    def _build_rows(self):
        bold = QFont(self.tree.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for title, icon_name, settings in CATALOG:
            group = QTreeWidgetItem([title, ""])
            group.setIcon(0, icons.icon(icon_name, "signal"))
            group.setFont(0, bold)
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(group)
            group.setFirstColumnSpanned(True)
            for setting in settings:
                item = QTreeWidgetItem([setting.label, ""])
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEditable
                )
                item.setToolTip(0, setting.name)
                group.addChild(item)
                self._rows[setting.key] = item
            group.setExpanded(True)

    # showing

    def show_solution(self, root: str, facts: Facts, wanted: str = ""):
        """`wanted` is the configuration that is built, so its settings are shown first."""
        same = root == self.root
        if same and self.changes():
            self.renew()
            return
        chosen = (self.project.currentData(), self.mode.currentText()) if same else None
        if self.changes():
            self._parked[self.root] = self.saved, self.files
        self.root, self.solution, self.studio = root, facts.solution, facts.studio
        self.saved, self.files = self._parked.pop(root, ({}, {}))
        self._wanted = wanted
        projects = [p for p in facts.solution.projects if p.native] if facts.solution else []
        with QSignalBlocker(self.project):
            self.project.clear()
            for project in projects:
                self.project.addItem(project.name, project.path)
            if chosen and chosen[0] is not None:
                self.project.setCurrentIndex(max(0, self.project.findData(chosen[0])))
        self.project.setEnabled(len(projects) > 1)
        self._project_chosen()
        if self.changes():
            self.renew()
        if chosen and self.mode.findText(chosen[1]) >= 0:
            self.mode.setCurrentIndex(self.mode.findText(chosen[1]))

    def _project_chosen(self, *_):
        path = self.project.currentData()
        self.note.hide()
        file = None
        if path is not None:
            try:
                file = self.files.get(path) or ProjectFile.read(path)
            except PatchError as exc:
                self.note.setText(str(exc))
                self.note.show()
        with QSignalBlocker(self.mode):
            self.mode.clear()
            if file is not None:
                self.saved.setdefault(path, file)
                self.files.setdefault(path, file)
                self.mode.addItem("All configurations", None)
                for mode in file.modes:
                    self.mode.addItem(str(mode), mode)
                self.mode.setCurrentIndex(max(0, self._wanted_index(file)))
        self._show_values()

    def _wanted_index(self, file: ProjectFile) -> int:
        mode = self.solution.find_mode(self._wanted) if self.solution and self._wanted else None
        if mode is None:
            return 0
        path = self.project.currentData()
        chosen = next((m for p, m in self.solution.built(mode) if p.path == path), None)
        return next((i for i, m in enumerate(file.modes, 1) if chosen and m == chosen), 0)

    def _modes(self) -> tuple[Mode, ...]:
        file, mode = self.current_file(), self.mode.currentData()
        if file is None:
            return ()
        return (mode,) if mode is not None else file.modes

    def current_file(self) -> ProjectFile | None:
        return self.files.get(self.project.currentData())

    def _shown(self, setting: Setting) -> Shown:
        file, before = self.current_file(), self.saved.get(self.project.currentData())
        values = [file.value(setting, mode) for mode in self._modes()]
        old = [before.value(setting, mode) for mode in self._modes()]
        texts = [value.text if value else None for value in values]
        same = len({(t or "").casefold() for t in texts}) <= 1
        return Shown(
            setting,
            texts[0] if texts and same else None,
            any(value is not None and value.own for value in values),
            texts != [value.text if value else None for value in old],
            not same,
        )

    def _show_values(self):
        usable = self.current_file() is not None
        self.tree.setEnabled(usable)
        for key, item in self._rows.items():
            if not usable:
                item.setText(1, "")
                item.setData(1, ROLE_KEY, None)
                continue
            shown = self._shown(SETTINGS[key])
            item.setData(1, ROLE_KEY, shown)
            text = value_text(shown)
            item.setText(1, text)
            item.setToolTip(1, (shown.text or "").replace(";", "\n") if shown.text else "")
            tone = C.SIGNAL if shown.changed else C.TEXT if shown.own else C.FAINT
            item.setForeground(1, QColor(tone))
            item.setForeground(0, QColor(C.SIGNAL if shown.changed else C.TEXT))
        self.edited.emit()

    def choices(self, setting: Setting) -> list[tuple[str, str]]:
        if setting.kind != "toolset":
            return list(setting.choices)
        names = sorted(self.studio.toolsets) if self.studio else []
        return [(name, name) for name in names]

    # editing

    def set_value(self, setting: Setting, text: str | None):
        path = self.project.currentData()
        file = self.current_file()
        if file is None:
            return
        try:
            for mode in self._modes():
                file = file.changed(setting, mode, text)
        except PatchError as exc:
            self.note.setText(str(exc))
            self.note.show()
            return
        self.files[path] = file
        self._show_values()

    def edit_list(self, shown: Shown):
        dialog = ListDialog(self, shown.setting, shown.text or "")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            text = dialog.text()
            if text != (shown.text or "") or shown.mixed:
                self.set_value(shown.setting, text or None)
        dialog.deleteLater()

    def _clicked(self, item, column: int):
        if item.data(1, ROLE_KEY) is not None:
            self.tree.editItem(item, 1)
        elif item.childCount():
            item.setExpanded(not item.isExpanded())

    def eventFilter(self, watched, event):
        if watched is self.tree and event.type() == QEvent.Type.KeyPress:
            item = self.tree.currentItem()
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and item is not None:
                self._clicked(item, 1)
                return True
        return super().eventFilter(watched, event)

    def _menu(self, point):
        item = self.tree.itemAt(point)
        shown = item.data(1, ROLE_KEY) if item is not None else None
        if shown is None:
            return
        menu = QMenu(self)
        action = menu.addAction(
            icons.icon("undo"), "Undo change", lambda: self._undo(shown.setting)
        )
        action.setEnabled(shown.changed)
        action = menu.addAction(
            icons.icon("x"), "Not set", lambda: self.set_value(shown.setting, None)
        )
        action.setEnabled(shown.own)
        menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _undo(self, setting: Setting):
        path = self.project.currentData()
        file, before = self.current_file(), self.saved[path]
        for mode in self._modes():
            file = file.changed(setting, mode, before.own_text(setting, mode))
        self.files[path] = file
        self._show_values()

    def _filter(self, text: str):
        words = text.casefold().split()
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            some = False
            for j in range(group.childCount()):
                item = group.child(j)
                content = f"{item.text(0)} {item.toolTip(0)} {item.text(1)}".casefold()
                hit = all(word in content for word in words)
                item.setHidden(not hit)
                some = some or hit
            group.setHidden(not some)

    # the result

    def changes(self) -> int:
        """How many settings are different from the files."""
        count = 0
        for path, file in self.files.items():
            before = self.saved[path]
            if file.data == before.data:
                continue
            for setting in SETTINGS.values():
                count += any(file.value(setting, m) != before.value(setting, m) for m in file.modes)
        return count

    def contents(self) -> dict[str, bytes]:
        """The changed project files, by their path in the repository."""
        root = Path(self.root).resolve()
        return {
            path.resolve().relative_to(root).as_posix(): file.data
            for path, file in self.files.items()
            if file.data != self.saved[path].data
        }

    def message(self) -> str:
        """A commit message that says what is different."""
        names, lines = [], []
        for path, file in self.files.items():
            before = self.saved[path]
            if file.data == before.data:
                continue
            names.append(path.stem)
            for setting in SETTINGS.values():
                by_text: dict[str, list[str]] = {}
                for mode in file.modes:
                    new, old = file.value(setting, mode), before.value(setting, mode)
                    if new != old:
                        text = value_text(Shown(setting, new.text if new else None, True))
                        by_text.setdefault(text or "not set", []).append(str(mode))
                for text, modes in by_text.items():
                    where = (
                        "all configurations" if len(modes) == len(file.modes) else ", ".join(modes)
                    )
                    lines.append(f"- {setting.label}: {text} ({where})")
        subject = f"Change build settings of {' and '.join(names[:3])}"
        return "\n".join((subject[:72], "", *lines))

    def pending(self) -> list[str]:
        """Repositories with changes that were not reviewed yet."""
        return [*([self.root] if self.changes() else []), *self._parked]

    def forget(self, paths):
        gone = {str(path) for path in paths}
        self._parked = {root: files for root, files in self._parked.items() if root not in gone}

    def discard(self):
        self.files = dict(self.saved)
        self._show_values()

    def renew(self) -> str:
        """Move the changes onto files that something else changed meanwhile. Otherwise the
        patch would take that back. Returns a problem, or nothing."""
        for path, file in list(self.files.items()):
            before = self.saved[path]
            if file.data == before.data:
                continue
            try:
                fresh = ProjectFile.read(path)
                if fresh.data == before.data:
                    continue
                result = fresh
                for setting in SETTINGS.values():
                    for mode in file.modes:
                        text = file.own_text(setting, mode)
                        if text != before.own_text(setting, mode) and mode in fresh.modes:
                            result = result.changed(setting, mode, text)
            except PatchError as exc:
                return str(exc)
            self.saved[path], self.files[path] = fresh, result
        self._show_values()
        return ""
