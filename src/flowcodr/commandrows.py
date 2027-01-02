"""The commands of the user for a repository, each with a name and a program."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout, QWidget

from . import icons
from .buildmodel import NO_PROJECT, Setup
from .solution import COMMAND, Mode

NAME_WIDTH = 150
_STEPS = ("modes", "test_modes", "later_modes", "quick_test_modes", "quick_later_modes")
_STEPS += ("after_modes",)


def with_commands(setup: Setup, rows: list[tuple[str, str, str]]) -> Setup:
    """`rows` has the name each command had before, its name and its program. The steps that use
    one go along with a new name, and without it when it is gone."""
    keys = {before: Mode(name, COMMAND).key for before, name, line in rows if before and line}
    old = {name: Mode(name, COMMAND).key for name, _ in setup.own_commands()}
    changes = {}
    for step in _STEPS:
        modes = []
        for key in getattr(setup, step):
            name = next((name for name, own in old.items() if own == key), None)
            modes.append(key if name is None else keys.get(name, ""))
        changes[step] = tuple(dict.fromkeys(key for key in modes if key))
    commands = tuple(f"{name} = {line}" for _, name, line in rows if name and line)
    fresh = replace(setup, commands=commands, **changes)
    if fresh.own_commands() and not fresh.modes and fresh.solution == NO_PROJECT:
        # the first command is what the button is for when there is nothing to build
        fresh = replace(fresh, modes=(fresh.own_modes()[0].key,))
    return fresh


class _Row(QWidget):
    def __init__(self, owner: CommandRows, name: str = "", line: str = ""):
        super().__init__(owner)
        self.before = name
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("Name")
        self.name.setAccessibleName("Name of the command")
        self.name.setFixedWidth(NAME_WIDTH)
        self.line = QLineEdit(line)
        self.line.setObjectName("path")
        self.line.setPlaceholderText("dotnet run --project Tools")
        self.line.setAccessibleName("Command")
        self.line.setToolTip("{output}  {folder}  {repository}")
        self.line.setCursorPosition(0)
        self.remove = QToolButton()
        self.remove.setIcon(icons.icon("x"))
        self.remove.setIconSize(QSize(16, 16))
        self.remove.setToolTip("Remove")
        self.remove.setAccessibleName("Remove the command")
        self.remove.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = self.remove.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.remove.setSizePolicy(policy)
        self.remove.clicked.connect(lambda: owner.drop(self))
        for part in (self.name, self.line):
            part.textEdited.connect(owner.grow)
            part.editingFinished.connect(owner.finish)
        row.addWidget(self.name)
        row.addWidget(self.line, 1)
        row.addWidget(self.remove)

    @property
    def values(self) -> tuple[str, str, str]:
        name = " ".join(self.name.text().replace("=", " ").replace("|", " ").split())
        return self.before, name, self.line.text().strip()

    @property
    def empty(self) -> bool:
        return not any(self.values[1:])


class CommandRows(QWidget):
    """There is always an empty row at the end for one more."""

    edited = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setup = Setup()
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(8, 0, 8, 0)
        self.column.setSpacing(8)
        self.rows: list[_Row] = []
        self.show_setup(self.setup)

    def show_setup(self, setup: Setup):
        """Show the commands of a setup. What somebody types at the moment stays."""
        before = self.setup.own_commands() if self.rows else None
        self.setup = setup
        if before == setup.own_commands():
            return
        for row in self.rows:
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        for name, line in setup.own_commands():
            self._append(name, line)
        self.grow()

    def _append(self, name: str = "", line: str = ""):
        row = _Row(self, name, line)
        self.rows.append(row)
        self.column.addWidget(row)
        row.show()

    def grow(self, *_):
        if not self.rows or not self.rows[-1].empty:
            self._append()
        for row in self.rows:
            row.remove.setVisible(row is not self.rows[-1])

    def drop(self, row: _Row):
        self.rows.remove(row)
        row.hide()
        row.deleteLater()
        self.grow()
        self.finish()

    def finish(self):
        values = [row.values for row in self.rows]
        names = [name for _, name, line in values if name and line]
        for row in self.rows:
            # of two with one name only the last one would count
            twice = names.count(row.values[1]) > 1
            row.name.setProperty("missing", twice)
            row.name.setToolTip("Another command has this name" if twice else "")
            row.name.style().unpolish(row.name)
            row.name.style().polish(row.name)
        fresh = with_commands(self.setup, values)
        for row, (_, name, line) in zip(self.rows, values, strict=True):
            row.before = name if name and line else ""
        if fresh != self.setup:
            self.setup = fresh
            self.edited.emit(fresh)

    def focus_first(self):
        self.rows[0].name.setFocus()
