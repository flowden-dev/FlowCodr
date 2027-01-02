"""The page of the settings for the projects: their names, colors and repositories. A change is
saved at once, like in the lists of the other views."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .colorpicker import choose_color
from .components import SearchField
from .entries import EntryList, fields, problem_label
from .projects import MAX_NAME, Project
from .repolist import counted
from .scopes import RepoTicks, Swatches
from .theme import project_shade


class ProjectEntries(EntryList):
    """The projects by name. They are kept elsewhere, so this list only shows them."""

    def __init__(self, page):
        super().__init__("Projects", "project", switches=False)
        self.page = page
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)

    def remove(self):
        self.page.remove()

    def move(self, step: int):
        """They are sorted by name."""


class ProjectsPage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        self.host, self.projects = window, window.projects
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.list = ProjectEntries(self)
        self.list.look = self._look
        self.list.add_button("plus", "Add", self.add)
        self.remove_button = self.list.add_button("trash", "Remove (Del)", self.remove)
        self.list.bar.addStretch()
        self.list.empty.clicked.connect(lambda: self.add())
        layout.addWidget(self.list)
        self.form = QWidget()
        layout.addWidget(self.form, 1)
        column = QVBoxLayout(self.form)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        grid = fields()
        grid.setContentsMargins(8, 8, 8, 4)
        self.name = QLineEdit()
        self.name.setMaxLength(MAX_NAME)
        self.name.setAccessibleName("Name")
        # the lists behind this window are only filled again when the name is complete
        self.name.textEdited.connect(self._check)
        self.name.editingFinished.connect(self._save)
        grid.addWidget(QLabel("Name"), 0, 0)
        grid.addWidget(self.name, 0, 1)
        column.addLayout(grid)
        self.problem = problem_label()
        self.problem.setContentsMargins(8, 0, 8, 0)
        column.addWidget(self.problem)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 8, 0)
        row.addWidget(heading("Color"))
        row.addStretch()
        self.custom_button = QPushButton(icons.icon("palette", "signal"), " Custom")
        self.custom_button.setObjectName("batch")
        self.custom_button.setAutoDefault(False)
        self.custom_button.setToolTip("Any color, also as RGB")
        self.custom_button.clicked.connect(self._choose_color)
        row.addWidget(self.custom_button)
        column.addLayout(row)
        self.colors = QHBoxLayout()
        self.colors.setContentsMargins(8, 0, 8, 0)
        column.addLayout(self.colors)
        self.swatches: Swatches | None = None
        self.count = heading("Repositories")
        column.addWidget(self.count)
        holder = QVBoxLayout()
        holder.setContentsMargins(8, 0, 8, 0)
        holder.setSpacing(4)
        self.search = SearchField("search", "Search repositories")
        self.ticks = RepoTicks()
        self.search.textChanged.connect(self.ticks.find)
        self.ticks.changed.connect(self._save)
        holder.addWidget(self.search)
        holder.addWidget(self.ticks, 1)
        column.addLayout(holder, 1)
        self.list.chosen.connect(self._chosen)
        self._fill()

    def _look(self, project: Project):
        number = len(self.projects.members(project.id))
        words = counted(number, "repository") if number else "Empty"
        return project.name, words, ("disc-full", project_shade(project.color)), False

    def _fill(self, number: int = 0):
        """The projects as they are now, with one of them chosen."""
        known = self.projects.all()
        at = next((i for i, project in enumerate(known) if project.id == number), 0)
        self.list.set_entries(known, at)

    def _chosen(self, row: int):
        project = self.list.current() if row >= 0 else None
        self.form.setVisible(project is not None)
        if project is None:
            return
        self.name.setText(project.name)
        self.problem.hide()
        taken = {p.color: p.name for p in self.projects.all() if p.id != project.id}
        if self.swatches is not None:
            self.colors.removeWidget(self.swatches)
            self.swatches.hide()
            self.swatches.deleteLater()
        self.swatches = Swatches(project.color, taken)
        self.swatches.picked.connect(self._save)
        self.colors.insertWidget(0, self.swatches)
        if self.colors.count() == 1:
            self.colors.addStretch()
        with QSignalBlocker(self.search):
            self.search.clear()
        self.ticks.fill(self.host.saved_repos(), self.projects.members(project.id))
        self._say_count()

    def _say_count(self):
        number = len(self.ticks.roots())
        self.count.setText(counted(number, "repository") if number else "Repositories")

    # changes

    def _problem(self) -> str:
        project, name = self.list.current(), self.name.text().strip()
        if not name:
            return "Name missing"
        other = self.projects.named(name)
        return "Name in use" if other is not None and other.id != project.id else ""

    def _check(self, *_):
        problem = self._problem()
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))

    def _save(self, *_):
        project = self.list.current()
        if project is None:
            return
        # a name that cannot be used does not keep back the other changes
        name = project.name if self._problem() else self.name.text().strip()
        fresh = Project(project.id, name, self.swatches.color)
        roots = self.ticks.roots()
        self._say_count()
        if fresh == project and set(roots) == set(self.projects.members(project.id)):
            return
        if not self.projects.edit(fresh.id, name, fresh.color, roots):
            return
        if name != project.name:
            # it may have another place now
            focus = self.focusWidget()
            self._fill(fresh.id)
            if focus is not None:
                focus.setFocus()
        else:
            self.list.replace(fresh)
            self.list.renew()

    def finish(self):
        """The window closes while the name is still being typed."""
        if self.name.isModified():
            self._save()

    def _choose_color(self):
        color = choose_color(self.window(), self.swatches.color)
        if color:
            self.swatches.choose(color)

    def add(self):
        names = {project.name.casefold() for project in self.projects.all()}
        tries = ("New project", *(f"New project {number}" for number in range(2, 1000)))
        made = self.projects.create(next(n for n in tries if n.casefold() not in names))
        if made is not None:
            self._fill(made.id)
            self.list.say("")
            self.name.setFocus()
            self.name.selectAll()

    def remove(self):
        project = self.list.current()
        undo = self.projects.remove(project.id) if project is not None else None
        if undo is None:
            return
        row = self.list.row()
        self.list.set_entries(self.projects.all(), row)

        def back():
            undo()
            self._fill(project.id)

        self.list.say(f"{project.name} removed", back)
