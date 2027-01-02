"""The page that decides how a repository is built, and what happens around its patches."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import builder, dotnet, icons, pythonproject, testcopy
from .buildmodel import LATER, NO_PROJECT, TEST, Setup
from .commandrows import CommandRows
from .components import IconLabel
from .patch import PatchError
from .solution import Mode, Solution
from .theme import C
from .toolchain import Studio, ToolError, installed

ROLE_KEY = Qt.ItemDataRole.UserRole
LABEL_WIDTH = 150
CHOICE_WIDTH = 190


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
    sdk: dotnet.Sdk | None = None
    toolsets: tuple[str, ...] = ()
    pythons: tuple[str, ...] = ()
    outside: str = ""
    problem: str = ""


def _part(what: str, work, default):
    """One fact. When it fails the others are still worth showing."""
    try:
        return work()
    except (PatchError, OSError, ValueError) as exc:
        logging.getLogger("flowcodr").warning("%s: %s", what, exc)
    except Exception:
        logging.getLogger("flowcodr").exception(what)
    return default


def look_at(root: Path, setup: Setup, options) -> Facts:
    """Everything the setup page shows. Reads files and asks for installations, so for a job."""
    names = _part("Solutions", lambda: builder.solutions(root), [])
    if setup.solution and setup.solution not in names:
        names.insert(0, setup.solution)
    if setup.commands and NO_PROJECT not in names:
        names.append(NO_PROJECT)
    if not names:
        return Facts(problem="Nothing to build")
    path = root / (setup.solution or names[0])
    try:
        solution = builder.open_solution(path, setup)
    except PatchError as exc:
        return Facts(tuple(names), problem=str(exc))
    if pythonproject.is_python(path.name):
        return _look_at_python(root, setup, tuple(names), solution)
    if path == root:
        return Facts(tuple(names), solution, problem=_missing(setup, solution))
    studios = _part("Visual Studio", installed, ())
    sdk = _part(".NET SDK", dotnet.find, None) if solution.managed else None
    problem, studio, needed = "", None, set()
    modes = [m for m in (solution.find_mode(key) for key in setup.modes) if m]
    if not (solution.managed and builder.uses_dotnet(setup, solution)):
        try:
            needed = builder.needed_toolsets(solution, modes or solution.usable[:1])
            studio, problem = builder.studio_for(solution, modes, setup, options)
        except ToolError as exc:
            problem = str(exc)
    elif sdk is None:
        problem = "The .NET SDK is not installed"
    return Facts(
        solutions=tuple(names),
        solution=solution,
        studios=studios,
        studio=studio,
        sdk=sdk,
        toolsets=tuple(sorted(needed)),
        outside=_part("Paths", lambda: testcopy.leads_outside(root, solution), ""),
        problem=problem or _missing(setup, solution),
    )


def _missing(setup: Setup, solution: Solution) -> str:
    """A chosen configuration that is not there any more."""
    gone = [str(Mode.parse(key)) for key in setup.modes if solution.find_mode(key) is None]
    return f"{', '.join(gone)} is not in {solution.path.name} any more" if gone else ""


def _look_at_python(root: Path, setup: Setup, names, solution: Solution) -> Facts:
    problem = ""
    try:
        pythonproject.interpreter(root, setup.studio)
    except PatchError as exc:
        problem = str(exc)
    found = tuple(p.relative_to(root).as_posix() for p in pythonproject.interpreters(root))
    return Facts(names, solution, pythons=found, problem=problem)


class ModeDelegate(QStyledItemDelegate):
    """A box, the configuration, and its place in the order when several are built."""

    def sizeHint(self, option, index):
        return QSize(120, ModeList.ROW)

    def paint(self, painter: QPainter, option, index):
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inside = option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus)
        if inside:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.HOVER))
            painter.drawRoundedRect(rect, 4, 4)
        key = index.data(ROLE_KEY)
        chosen = self.parent().chosen()
        ticked = key in chosen if key else not chosen
        if key:
            box = QRectF(rect.left() + 9.5, rect.center().y() - 6.5, 14, 14)
            painter.setPen(QColor(C.SIGNAL if ticked else C.OUTLINE))
            painter.setBrush(QColor(C.SIGNAL) if ticked else Qt.BrushStyle.NoBrush)
            painter.drawEllipse(box)
        if ticked:
            place = QRect(rect.left() + 10, rect.center().y() - 6, 13, 13)
            icons.icon("check", "void" if key else "signal").paint(painter, place)
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(C.SIGNAL if ticked else C.TEXT))
        painter.drawText(rect.adjusted(34, 0, -30, 0), middle, index.data())
        if ticked and len(chosen) > 1:
            painter.setPen(QColor(C.DIM))
            number = str(chosen.index(key) + 1)
            painter.drawText(
                rect.adjusted(0, 0, -12, 0), middle | Qt.AlignmentFlag.AlignRight, number
            )
        painter.restore()


class ModeList(QListWidget):
    """The configurations of a solution. A name picks only this one, a box adds it. Several
    are built in the order they were added."""

    edited = Signal()
    picked = Signal()
    ROW = 28
    BOX = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modes")
        self.setAccessibleName("Configurations")
        self.setMouseTracking(True)
        self.setItemDelegate(ModeDelegate(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._chosen: list[str] = []
        self.above = ""

    def chosen(self) -> tuple[str, ...]:
        return tuple(self._chosen)

    def show_modes(self, modes: tuple[Mode, ...], chosen: tuple[str, ...], above: str = ""):
        """`above` is the entry for no choice of its own."""
        current = self.currentRow()
        self.clear()
        self.above = above
        rows = [(above, "")] if above else []
        # one that is gone stays visible until it is unticked
        known = {mode.key: str(mode) for mode in modes}
        known |= {key: f"{Mode.parse(key)} (missing)" for key in chosen if key not in known}
        for text, key in [*rows, *((name, key) for key, name in known.items())]:
            item = QListWidgetItem(text)
            item.setData(ROLE_KEY, key)
            self.addItem(item)
        self._chosen = list(chosen)
        self.setCurrentRow(min(current, self.count() - 1))

    def toggle(self, item: QListWidgetItem):
        key = item.data(ROLE_KEY)
        if not key:
            self._chosen = []
        elif key not in self._chosen:
            self._chosen.append(key)
        elif len(self._chosen) > 1 or self.above:
            self._chosen.remove(key)
        else:
            # something has to be built
            return
        self.viewport().update()
        self.edited.emit()

    def pick(self, item: QListWidgetItem):
        key = item.data(ROLE_KEY)
        chosen = [key] if key else []
        if chosen != self._chosen:
            self._chosen = chosen
            self.edited.emit()
        self.picked.emit()

    def mouseReleaseEvent(self, event):
        spot = event.position().toPoint()
        item = self.itemAt(spot)
        if item is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if item.data(ROLE_KEY) and spot.x() < self.BOX:
            self.toggle(item)
        else:
            self.pick(item)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item is not None and event.key() == Qt.Key.Key_Space:
            self.toggle(item)
        elif item is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.pick(item)
        else:
            super().keyPressEvent(event)


class ModePicker(Dropdown):
    """A dropdown for one or several configurations."""

    edited = Signal()
    MAX_ROWS = 12

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.addItem("")
        self.popup = QFrame(self, Qt.WindowType.Popup)
        self.popup.setObjectName("modePopup")
        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(5, 5, 5, 5)
        self.list = ModeList()
        self.list.edited.connect(self._changed)
        self.list.picked.connect(self.hidePopup)
        layout.addWidget(self.list)

    def show_modes(self, modes, chosen: tuple[str, ...], above: str = ""):
        self.list.show_modes(modes, chosen, above)
        self._name()

    def chosen(self) -> tuple[str, ...]:
        return self.list.chosen()

    def _name(self):
        names = [str(Mode.parse(key)) for key in self.chosen()]
        text = ", ".join(names) or self.list.above or "None"
        self.setItemText(0, text)
        self.setToolTip(text if len(names) > 1 else "")

    def _changed(self):
        self._name()
        self.edited.emit()

    def showPopup(self):
        rows = min(self.MAX_ROWS, self.list.count())
        policy = Qt.ScrollBarPolicy
        all_fit = rows == self.list.count()
        self.list.setVerticalScrollBarPolicy(
            policy.ScrollBarAlwaysOff if all_fit else policy.ScrollBarAsNeeded
        )
        self.popup.setFixedSize(max(220, self.width()), rows * ModeList.ROW + 12)
        spot = self.mapToGlobal(QPoint(0, self.height() + 2))
        room = self.screen().availableGeometry()
        if spot.y() + self.popup.height() > room.bottom():
            spot = self.mapToGlobal(QPoint(0, -self.popup.height() - 2))
        self.popup.move(spot)
        self.popup.show()
        self.list.setFocus()
        self.list.setCurrentRow(0)

    def hidePopup(self):
        self.popup.hide()


class Step:
    """One row of the setup: a step, whether it runs, and with what."""

    def __init__(self, page: SetupPage, grid, row: int, name: str, step: str, quick: bool = False):
        self.page, self.step, self.quick = page, step, quick
        self.field = f"quick_{step}" if quick else step
        self.label = QLabel(name)
        self.when = Dropdown()
        self.when.setAccessibleName(name)
        self.when.setFixedWidth(CHOICE_WIDTH)
        self.when.activated.connect(self._chosen)
        self.modes = ModePicker(f"{name} with")
        self.modes.edited.connect(self._picked)
        grid.addWidget(self.label, row, 0)
        grid.addWidget(self.when, row, 1)
        grid.addWidget(self.modes, row, 2)

    def _chosen(self, *_):
        self.page.edit(**{self.field: self.when.currentData()})

    def _picked(self):
        self.page.edit(**{f"{self.field}_modes": self.modes.chosen()})

    def fill(self, setup: Setup, modes, usual: bool, active: bool):
        """`usual` is what holds without a choice, `active` whether the step runs."""
        above = "As above" if self.quick else "As in Settings"
        self.when.clear()
        self.when.addItem(f"{above} ({'on' if usual else 'off'})", "")
        self.when.addItem("On", "on")
        self.when.addItem("Off", "off")
        self.when.setCurrentIndex(max(0, self.when.findData(getattr(setup, self.field))))
        same = "As above" if self.quick else "As the button"
        self.modes.show_modes(modes, getattr(setup, f"{self.field}_modes"), same)
        self.modes.setEnabled(active)


class SetupPage(QScrollArea):
    """Every change is saved at once."""

    edited = Signal(object)
    refresh_wanted = Signal()
    # another solution has other configurations, and somebody has to read them
    solution_wanted = Signal(str)

    def __init__(self, builds, parent=None):
        super().__init__(parent)
        self.setObjectName("setupPage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.builds = builds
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
        self.setWidget(page)
        self.note = QLabel()
        self.note.setObjectName("commitProblem")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.hide()
        column.addWidget(self.note)
        self._add_programs(column)
        self._add_steps(column)
        self._add_start(column)
        self._add_commands(column)
        self._add_more(column)
        column.addStretch()
        page.setMaximumWidth(780)

    def _add_programs(self, column):
        grid = self._grid(column)
        self.solution = self._dropdown(grid, 0, "Solution")
        self.studio = self._dropdown(grid, 1, "Visual Studio")
        self.toolset = self._dropdown(grid, 2, "Toolset")
        self.solution_label, self.studio_label, self.toolset_label = (
            grid.itemAtPosition(row, 0).widget() for row in range(3)
        )
        self.solution.activated.connect(self._solution_chosen)
        self.studio.activated.connect(lambda *_: self.edit(studio=self.studio.currentData()))
        self.toolset.activated.connect(lambda *_: self.edit(toolset=self.toolset.currentData()))

    def _add_steps(self, column):
        self.button_heading = heading("Build button")
        column.addWidget(self.button_heading)
        grid = self._grid(column, wide=True)
        self.pull = QCheckBox("Pull first")
        self.pull.setToolTip("Get new commits before every build, and build nothing without them")
        self.pull.clicked.connect(lambda on: self.edit(pull=on))
        grid.addWidget(self.pull, 0, 0, 1, 3)
        column.addWidget(heading("One patch"))
        grid = self._grid(column, wide=True)
        self.test = Step(self, grid, 0, "Test before applying", TEST)
        self.later = Step(self, grid, 1, "Build after applying", LATER)
        self.place = QLabel("Tested in the real folder, because the projects use files outside")
        self.place.setObjectName("dim")
        grid.addWidget(self.place, 2, 1, 1, 2)
        quick = QHBoxLayout()
        quick.setSpacing(4)
        title = heading("Quick apply")
        title.setContentsMargins(8, 10, 0, 0)
        quick.addWidget(title)
        info = IconLabel("info", "dim", 14)
        info.setToolTip("Apply, commit, push in one click, and Patch all")
        quick.addWidget(info, 0, Qt.AlignmentFlag.AlignBottom)
        quick.addStretch()
        column.addLayout(quick)
        grid = self._grid(column, wide=True)
        self.quick_test = Step(self, grid, 0, "Test before applying", TEST, True)
        self.quick_later = Step(self, grid, 1, "Build after applying", LATER, True)
        self.steps = (self.test, self.later, self.quick_test, self.quick_later)

    def _add_commands(self, column):
        title = QHBoxLayout()
        title.setSpacing(4)
        name = heading("Commands")
        name.setContentsMargins(8, 10, 0, 0)
        title.addWidget(name)
        info = IconLabel("info", "dim", 14)
        info.setToolTip("Programs that can be chosen like a configuration")
        title.addWidget(info, 0, Qt.AlignmentFlag.AlignBottom)
        title.addStretch()
        column.addLayout(title)
        self.commands = CommandRows()
        self.commands.edited.connect(self._commands_edited)
        column.addWidget(self.commands)

    def _add_start(self, column):
        column.addWidget(heading("Start"))
        grid = self._grid(column)
        self.start = self._text_field("Start", "Automatic", "start")
        self.start.setToolTip("{output}  {folder}  {repository}")
        self._row(grid, 0, "Program", self.start)
        self.start_in = self._text_field("Start in", "Folder of the program", "start_in")
        self._row(grid, 1, "Folder", self.start_in)
        self.crashes = self._dropdown(grid, 2, "Crash catcher")
        self.crashes.activated.connect(lambda *_: self.edit(crashes=self.crashes.currentData()))

    def _add_more(self, column):
        self.end_heading = heading("After the build")
        column.addWidget(self.end_heading)
        grid = self._grid(column)
        self.after = self._text_field("Program", '"C:\\Tools\\sign.exe" "{output}"', "after")
        self.after.setToolTip("{output}  {folder}  {repository}  {configuration}  {platform}")
        self._row(grid, 0, "Program", self.after)
        self.after_modes = ModePicker("Program for")
        self.after_modes.edited.connect(lambda: self.edit(after_modes=self.after_modes.chosen()))
        self._row(grid, 1, "Runs for", self.after_modes)
        self.options_heading = heading("MSBuild")
        column.addWidget(self.options_heading)
        self.arguments = self._text_field("Options", "-p:Name=Value", "arguments")
        self.options_row = QWidget()
        inside = QVBoxLayout(self.options_row)
        inside.setContentsMargins(0, 0, 0, 0)
        self._row(self._grid(inside), 0, "Options", self.arguments)
        column.addWidget(self.options_row)

    def _text_field(self, name: str, hint: str, field: str) -> QLineEdit:
        line = QLineEdit()
        line.setObjectName("path")
        line.setPlaceholderText(hint)
        line.setAccessibleName(name)
        line.editingFinished.connect(lambda: self.edit(**{field: line.text().strip()}))
        return line

    @staticmethod
    def _grid(column, wide: bool = False) -> QGridLayout:
        grid = QGridLayout()
        grid.setContentsMargins(8, 0, 8, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, LABEL_WIDTH)
        grid.setColumnStretch(2 if wide else 1, 1)
        column.addLayout(grid)
        return grid

    @staticmethod
    def _row(grid, row: int, name: str, field: QWidget):
        grid.addWidget(QLabel(name), row, 0)
        grid.addWidget(field, row, 1)

    def _dropdown(self, grid, row: int, name: str) -> Dropdown:
        box = Dropdown()
        box.setAccessibleName(name)
        self._row(grid, row, name, box)
        return box

    # showing

    def show_setup(self, root: str, setup: Setup, facts: Facts):
        typing = root == self.root
        self.root, self.setup, self.facts = root, setup, facts
        python = setup.python
        self.solution.clear()
        for name in facts.solutions:
            self.solution.addItem("Commands only" if name == NO_PROJECT else name, name)
        self.solution.setCurrentIndex(max(0, self.solution.findData(setup.solution)))
        self.solution.setEnabled(len(facts.solutions) > 1)
        self.solution_label.setText("Project" if python else "Solution")
        managed = bool(facts.solution and facts.solution.managed)
        self.studio_label.setText(
            "Python" if python else "Built with" if managed else "Visual Studio"
        )
        own = setup.solution == NO_PROJECT
        for widget in (self.toolset, self.toolset_label):
            widget.setVisible(bool(facts.solution and facts.solution.native))
        for widget in (self.studio, self.studio_label, self.options_heading, self.options_row):
            widget.setVisible(not own)
        if python:
            self._fill_pythons()
        else:
            self._fill_studios()
            self._fill_toolsets()
        self._fill_steps()
        self.commands.show_setup(setup)
        usual = self.builds.host.store.get("catch_crashes", True) is not False
        self.crashes.clear()
        self.crashes.addItem(f"As in Settings ({'on' if usual else 'off'})", "")
        self.crashes.addItem("On", "on")
        self.crashes.addItem("Off", "off")
        self.crashes.setCurrentIndex(max(0, self.crashes.findData(setup.crashes)))
        runs = python or own
        self.button_heading.setText("Run button" if runs else "Build button")
        self.end_heading.setText("After the run" if runs else "After the build")
        for step in (self.later, self.quick_later):
            step.label.setText("Run after applying" if runs else "Build after applying")
        self.after.setPlaceholderText(
            '"C:\\Tools\\copy.exe" "{repository}"' if python else '"C:\\Tools\\sign.exe" "{output}"'
        )
        dotnet_builds = managed and builder.uses_dotnet(setup, facts.solution)
        self.options_heading.setText(
            "pytest" if python else "dotnet" if dotnet_builds else "MSBuild"
        )
        self.arguments.setPlaceholderText(
            "-x -k name"
            if python
            else "-p:Name=Value --filter Name~Login"
            if dotnet_builds
            else "-p:Name=Value"
        )
        # what is being typed stays
        for field, text in (
            (self.after, setup.after),
            (self.arguments, setup.arguments),
            (self.start, setup.start),
            (self.start_in, setup.start_in),
        ):
            if not (typing and field.hasFocus()):
                field.setText(text)
                field.setCursorPosition(0)
        self.note.setText(facts.problem)
        self.note.setVisible(bool(facts.problem))

    def _fill_steps(self):
        setup, facts = self.setup, self.facts
        modes = facts.solution.usable if facts.solution else ()
        self.pull.setChecked(setup.pull)
        every = "Every step" if setup.python else "Every configuration"
        self.after_modes.show_modes(modes, setup.after_modes, every)
        self.after_modes.setEnabled(bool(setup.after))
        without = replace(setup, test="", later="", quick_test="", quick_later="")
        for step in self.steps:
            if step.quick:
                usual = self.builds.wants(self.root, step.step, setup=setup)
            else:
                usual = self.builds.wants(self.root, step.step, setup=without)
            active = self.builds.wants(self.root, step.step, step.quick, setup=setup)
            step.fill(setup, modes, usual, active)
        self.place.setToolTip(facts.outside)
        self.place.setVisible(bool(facts.outside) and self.builds.wants(self.root, TEST))

    def _fill_studios(self):
        found, sdk = self.facts.studio or self.facts.sdk, self.facts.sdk
        usual = f"Automatic ({found.name})" if found and not self.setup.studio else "Automatic"
        self.studio.clear()
        self.studio.addItem(usual, "")
        if sdk is not None:
            self.studio.addItem(sdk.name, dotnet.CHOSEN)
        for studio in self.facts.studios:
            self.studio.addItem(f"{studio.name}  {studio.version}", str(studio.folder))
        self._pick_studio()

    def _fill_pythons(self):
        found = self.facts.pythons
        self.studio.clear()
        self.studio.addItem(f"Automatic ({found[0] if found else 'no .venv'})", "")
        for name in found:
            self.studio.addItem(name, name)
        self._pick_studio()

    def _pick_studio(self):
        index = self.studio.findData(self.setup.studio)
        if index < 0:
            name = ".NET SDK" if self.setup.studio == dotnet.CHOSEN else self.setup.studio
            self.studio.addItem(f"{name} (missing)", self.setup.studio)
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

    def edit(self, **changes):
        setup = replace(self.setup, **changes)
        if setup == self.setup or not self.root:
            return
        self.setup = setup
        self.edited.emit(setup)
        self._fill_steps()
        self.refresh_wanted.emit()

    def _commands_edited(self, setup: Setup):
        names = ("commands", "modes", "test_modes", "later_modes", "after_modes")
        names += ("quick_test_modes", "quick_later_modes")
        self.edit(**{name: getattr(setup, name) for name in names})

    def _solution_chosen(self, *_):
        name = self.solution.currentData()
        if name and name != self.setup.solution:
            self.solution_wanted.emit(name)
