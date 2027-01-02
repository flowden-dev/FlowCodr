"""The page with the compiler, linker and other settings of a project."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildsetup import ROLE_KEY, Dropdown, Facts
from .catalog import CATALOG, Setting, join_list, split_list
from .components import ElidedLabel, IconLabel, SearchField, Switch
from .csproj import PACKAGE, SharpProject
from .patch import PatchError
from .solution import Mode, Solution, project_file
from .theme import C
from .toolchain import Studio
from .vcxproj import ProjectFile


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


class PackageDialog(QDialog):
    """The name and the version of one more package."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Add package")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.name, self.version = QLineEdit(), QLineEdit()
        self.name.setMinimumWidth(320)
        self.name.setPlaceholderText("Serilog")
        self.version.setPlaceholderText("Newest")
        for row, (text, field) in enumerate((("Name", self.name), ("Version", self.version))):
            field.setAccessibleName(text)
            grid.addWidget(QLabel(text), row, 0)
            grid.addWidget(field, row, 1)
        layout.addLayout(grid)
        row = QHBoxLayout()
        row.addStretch()
        self.add = QPushButton("Add")
        self.add.setObjectName("primary")
        self.add.setEnabled(False)
        self.add.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(self.add)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.name.textChanged.connect(lambda *_: self.add.setEnabled(self._fits()))

    def _fits(self) -> bool:
        return bool(re.fullmatch(r"\w[\w.-]*", self.name.text().strip()))

    def values(self) -> tuple[str, str]:
        return self.name.text().strip(), self.version.text().strip() or "*"


# groups that are open from the start
OPEN = ("General", "Compiler")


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
    if not text:
        return "Not set"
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


def _settings(file: ProjectFile) -> tuple[Setting, ...]:
    return (*file.settings.values(), *file.others())


def _all_settings(file: ProjectFile, before: ProjectFile) -> tuple[Setting, ...]:
    """Also those that only one of the two states has."""
    return tuple(dict.fromkeys((*_settings(before), *file.others())))


class ProjectPage(QWidget):
    """The settings of a project for C++ or .NET. Changes become a patch."""

    edited = Signal()
    refresh_wanted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("content")
        self.root = ""
        self.solution: Solution | None = None
        self.studio: Studio | None = None
        # the files as they are, and with the changes
        self.saved: dict[Path, ProjectFile] = {}
        self._wanted = ""
        # which groups were open before a search
        self._opened: list[bool] | None = None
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
        self.stack = QStackedWidget()
        self.stack.addWidget(self.tree)
        self.stack.addWidget(self._build_empty())
        layout.addWidget(self.stack, 1)
        self._rows: dict[str, tuple[Setting, QTreeWidgetItem]] = {}
        self._catalog = ()
        self._sharp = False
        self._use_catalog(CATALOG)

    def _build_empty(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.addStretch(2)
        column.addWidget(IconLabel("sliders", "faint", 40), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(10)
        self.empty_text = QLabel("No project")
        self.empty_text.setObjectName("dim")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setWordWrap(True)
        self.empty_text.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.empty_text)
        column.addSpacing(12)
        again = QPushButton(icons.icon("refresh"), " Try again")
        again.clicked.connect(self.refresh_wanted)
        column.addWidget(again, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(3)
        return page

    def _use_catalog(self, catalog):
        """The rows for a kind of project. Most solutions have only one kind."""
        if catalog is self._catalog:
            return
        self._catalog, self._opened = catalog, None
        self.tree.clear()
        self._rows = {}
        for title, icon_name, settings in catalog:
            group = self._add_group(title, icon_name)
            for setting in settings:
                self._add_row(group, setting)
            group.setExpanded(title in OPEN)
        self._known = frozenset(self._rows)
        self._packages = self._add_group("Packages", "archive")
        # what a project has and the catalog does not know
        self._more = self._add_group("Other", "inspect")
        for group in (self._packages, self._more):
            group.setHidden(True)

    def _add_group(self, title: str, icon_name: str) -> QTreeWidgetItem:
        bold = QFont(self.tree.font())
        bold.setWeight(QFont.Weight.DemiBold)
        group = QTreeWidgetItem([title, ""])
        group.setIcon(0, icons.icon(icon_name, "signal"))
        group.setFont(0, bold)
        group.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.tree.addTopLevelItem(group)
        group.setFirstColumnSpanned(True)
        return group

    def _add_row(self, group: QTreeWidgetItem, setting: Setting):
        item = QTreeWidgetItem([setting.label, ""])
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable
        )
        item.setToolTip(0, setting.name)
        group.addChild(item)
        self._rows[setting.key] = setting, item

    def _show_others(self, file: ProjectFile | None):
        """The rows for settings that only this project has."""
        others = file.others() if file is not None else ()
        self._sharp = isinstance(file, SharpProject)
        self._packages.setHidden(not self._sharp)
        shown = [key for key in self._rows if key not in self._known]
        if [setting.key for setting in others] == shown and self._packages.childCount():
            return
        for key in shown:
            del self._rows[key]
        for group in (self._packages, self._more):
            group.takeChildren()
        for setting in others:
            self._add_row(self._packages if setting.place == PACKAGE else self._more, setting)
        more = QTreeWidgetItem(["Add package", ""])
        more.setIcon(0, icons.icon("plus", "signal"))
        more.setForeground(0, QColor(C.SIGNAL))
        more.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self._packages.addChild(more)
        self._more.setHidden(not any(setting.place != PACKAGE for setting in others))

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
        own = facts.solution.projects if facts.solution else ()
        projects = [p for p in own if p.native or p.managed]
        self.empty_text.setText(facts.problem if facts.solution is None else "No project")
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
                file = self.files.get(path) or project_file(path)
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
        file = self.current_file()
        self.stack.setCurrentIndex(0 if file is not None else 1)
        self.search.setEnabled(file is not None)
        if file is not None:
            self._use_catalog(file.catalog)
        self._show_others(self._with_all(file))
        for setting, item in self._rows.values() if file is not None else ():
            shown = self._shown(setting)
            item.setData(1, ROLE_KEY, shown)
            text = value_text(shown)
            item.setText(1, text)
            item.setToolTip(1, (shown.text or "").replace(";", "\n") if shown.text else "")
            tone = C.SIGNAL if shown.changed else C.TEXT if shown.own else C.FAINT
            item.setForeground(1, QColor(tone))
            item.setForeground(0, QColor(C.SIGNAL if shown.changed else C.TEXT))
        if self.search.text():
            self._filter(self.search.text())
        self.edited.emit()

    def _with_all(self, file: ProjectFile | None) -> ProjectFile | None:
        """The state whose own settings are listed. One that was removed stays until the review."""
        before = self.saved.get(self.project.currentData())
        if file is None or before is None:
            return before
        return file if len(file.others()) >= len(before.others()) else before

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
            file = file.changed_for(setting, self._modes(), text)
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

    def add_package(self):
        dialog = PackageDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, version = dialog.values()
            self.set_value(Setting(name, name, PACKAGE), version)
            found = self._rows.get(Setting(name, name, PACKAGE).key)
            if found is not None:
                self._packages.setExpanded(True)
                self.tree.setCurrentItem(found[1])
        dialog.deleteLater()

    def _clicked(self, item, column: int):
        if item.parent() is self._packages and item.data(1, ROLE_KEY) is None:
            self.add_package()
        elif item.data(1, ROLE_KEY) is not None:
            self.tree.editItem(item, 1)
        elif item.childCount():
            item.setExpanded(not item.isExpanded())

    def eventFilter(self, watched, event):
        if watched is self.tree and event.type() == QEvent.Type.KeyPress:
            item = self.tree.currentItem()
            if self.tree.state() == QAbstractItemView.State.EditingState:
                # the key that ends the input arrives here as well
                return False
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
        package = shown.setting.place == PACKAGE
        action = menu.addAction(
            icons.icon("trash" if package else "x"),
            "Remove package" if package else "Not set",
            lambda: self.set_value(shown.setting, None),
        )
        action.setEnabled(shown.own)
        menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _undo(self, setting: Setting):
        path = self.project.currentData()
        before = self.saved[path]
        file = self.current_file().restored(setting, self._modes(), before)
        same = all(
            file.value(one, mode) == before.value(one, mode)
            for one in _all_settings(file, before)
            for mode in file.modes
        )
        # nothing is left of a change that was taken back, not even an empty group
        self.files[path] = before if same else file
        self._show_values()

    def _filter(self, text: str):
        words = text.casefold().split()
        groups = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        if words and self._opened is None:
            self._opened = [group.isExpanded() for group in groups]
        for group in groups:
            some = False
            for item in (group.child(i) for i in range(group.childCount())):
                content = f"{item.text(0)} {item.toolTip(0)} {item.text(1)}".casefold()
                hit = all(word in f"{group.text(0).casefold()} {content}" for word in words)
                item.setHidden(not hit)
                some = some or hit
            group.setHidden(not some or (group is self._packages and not self._sharp))
            if words:
                group.setExpanded(True)
        if not words and self._opened is not None:
            for group, opened in zip(groups, self._opened, strict=True):
                group.setExpanded(opened)
            self._opened = None

    # the result

    def changes(self) -> int:
        """How many settings are different from the files."""
        count = 0
        for path, file in self.files.items():
            before = self.saved[path]
            if file.data == before.data:
                continue
            for setting in _all_settings(file, before):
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
            for setting in _all_settings(file, before):
                by_text: dict[str, list[str]] = {}
                for mode in file.modes:
                    new, old = file.value(setting, mode), before.value(setting, mode)
                    if new != old:
                        text = value_text(Shown(setting, new.text if new else None, True))
                        by_text.setdefault(text, []).append(str(mode))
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
                fresh = project_file(path)
                if fresh.data == before.data:
                    continue
                result = fresh
                for setting in _all_settings(file, before):
                    by_text: dict[str | None, list[Mode]] = {}
                    for mode in file.modes:
                        text = file.own_text(setting, mode)
                        if text != before.own_text(setting, mode) and mode in fresh.modes:
                            by_text.setdefault(text, []).append(mode)
                    for text, modes in by_text.items():
                        result = result.changed_for(setting, tuple(modes), text)
            except PatchError as exc:
                return str(exc)
            self.saved[path], self.files[path] = fresh, result
        self._show_values()
        return ""
