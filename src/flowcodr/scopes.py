"""Choosing which repositories the views show, and making projects: the buttons of the lists,
the list of projects below them, the dialog for one project, and the entries in the menus."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildsetup import small_button
from .colorpicker import choose_color
from .components import ROLE_INFO, SearchField, rule
from .keys import in_menu
from .popups import Panel
from .projects import MAX_NAME, NONE, PALETTE, Project, Scope
from .repolist import counted, names_of
from .storage import path_key
from .theme import C, contrast, project_shade

# stands for all repositories in the list of the projects
ALL = -1
NO_PROJECT = "No project"


def project_icon(color: str, ticked: bool = False) -> QIcon:
    """A dot in the color of a project, for menus. `ticked` puts a check into it."""
    icon = QIcon()
    for scale in (1, 2):
        image = QPixmap(16 * scale, 16 * scale)
        image.setDevicePixelRatio(scale)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_box(painter, QRectF(1.5, 1.5, 13, 13), project_shade(color), ticked)
        painter.end()
        icon.addPixmap(image)
    return icon


def paint_box(painter, box: QRectF, color: str, ticked: bool):
    painter.setPen(QPen(QColor(color), 1.5))
    painter.setBrush(QColor(color) if ticked else Qt.BrushStyle.NoBrush)
    painter.drawEllipse(box)
    if ticked:
        icons.icon("check", C.CODE).paint(painter, box.toRect().adjusted(1, 1, -1, -1))


class Scopes(QObject):
    """Two buttons for the part of the repositories that is shown: only the favorites, or some
    projects. Every view has the same choice."""

    def __init__(self, host, parent):
        super().__init__(parent)
        self.host, self.projects = host, host.projects
        self.star_button = small_button("star", "Only favorites", self._star)
        self.filter_button = small_button("filter", "Filter by project", self.open)
        self.buttons = self.star_button, self.filter_button
        for button in self.buttons:
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.popup: ProjectPopup | None = None
        self.projects.changed.connect(self.renew)
        self.projects.scoped.connect(self.renew)
        self.renew()

    def renew(self):
        scope = self.projects.scope
        self.star_button.setChecked(scope.favorites)
        self.star_button.setIcon(
            icons.icon("star-full", "yellow") if scope.favorites else icons.icon("star")
        )
        self.star_button.setToolTip("All repositories" if scope.favorites else "Only favorites")
        self.filter_button.setChecked(bool(scope.projects))
        self.filter_button.setIcon(icons.icon("filter", "signal" if scope.projects else "dim"))
        names = [p.name for p in self.projects.all() if p.id in scope.projects]
        if NONE in scope.projects:
            names.append(NO_PROJECT)
        self.filter_button.setToolTip("\n".join(names) or "Filter by project")

    def _star(self):
        self.projects.show(Scope(favorites=not self.projects.scope.favorites))
        self.renew()

    def open(self):
        # the click checked the button, but only a choice does
        self.renew()
        # a popup that is gone may still be in the middle of its last click
        self.popup = ProjectPopup(self.host, self.filter_button)
        spot = self.filter_button.mapToGlobal(QPoint(0, 0))
        self.popup.place(QRect(spot, self.filter_button.size()), self.popup.wanted_size())
        self.popup.show()
        self.popup.list.setFocus()


class ProjectDelegate(QStyledItemDelegate):
    """A box in the color of the project, its name, how many repositories it has, and a pencil
    under the mouse."""

    def paint(self, painter, option, index):
        project, number = index.data(ROLE_INFO)
        rect, view = option.rect, self.parent()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        over = bool(
            option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus)
        )
        if over:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.HOVER))
            painter.drawRoundedRect(rect, 4, 4)
        ticked = project.id in view.projects.scope.projects
        if project.id == ALL:
            if not view.projects.scope:
                place = view.box(rect).toRect().adjusted(-1, -1, 2, 2)
                icons.icon("check", "signal").paint(painter, place)
        else:
            color = project_shade(project.color) if project.color else C.OUTLINE
            paint_box(painter, view.box(rect), color, ticked)
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(C.TEXT if project.id else C.DIM))
        metrics = option.fontMetrics
        room = rect.width() - 32 - 62
        text = metrics.elidedText(project.name, Qt.TextElideMode.ElideRight, room)
        painter.drawText(rect.adjusted(32, 0, 0, 0), middle, text)
        painter.setPen(QColor(C.FAINT))
        right = middle | Qt.AlignmentFlag.AlignRight
        painter.drawText(rect.adjusted(0, 0, -34, 0), right, f"{number:,}")
        if over and project.id > NONE:
            tone = "signal" if view.over_pencil == index.row() else "dim"
            icons.icon("edit", tone).paint(painter, view.pencil(rect).adjusted(5, 5, -5, -5))
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(120, ProjectList.ROW)


class ProjectList(QListWidget):
    """A name shows only this project, its box adds it to the others."""

    done = Signal()
    edit_wanted = Signal(int)
    ROW = 28
    BOX = 30

    def __init__(self, projects):
        super().__init__()
        self.projects = projects
        self.over_pencil = -1
        self.setObjectName("modes")
        self.setAccessibleName("Projects")
        self.setMouseTracking(True)
        self.setItemDelegate(ProjectDelegate(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        known = projects.all()
        rest = projects.members(NONE) if known else []
        entries = [Project(ALL, "All repositories", ""), *known]
        if rest:
            entries.append(Project(NONE, NO_PROJECT, ""))
        for project in entries:
            if project.id == ALL:
                count = len(projects.host.saved_repos())
            else:
                count = len(rest) if project.id == NONE else len(projects.members(project.id))
            item = QListWidgetItem()
            item.setData(ROLE_INFO, (project, count))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{project.name}, {count}")
            self.addItem(item)
            if project.id in projects.scope.projects and self.currentRow() < 0:
                self.setCurrentItem(item)
        if self.currentRow() < 0:
            self.setCurrentRow(0)

    @staticmethod
    def box(rect: QRect) -> QRectF:
        return QRectF(rect.left() + 9.5, rect.center().y() - 5.5, 13, 13)

    @staticmethod
    def pencil(rect: QRect) -> QRect:
        return QRect(rect.right() - 29, rect.center().y() - 11, 24, 24)

    def toggle(self, number: int):
        if number == ALL:
            self.pick(number)
            return
        chosen = self.projects.scope.projects
        self.projects.show(Scope(projects=chosen ^ {number}))
        self.viewport().update()

    def pick(self, number: int):
        self.done.emit()
        self.projects.show(Scope() if number == ALL else Scope(projects=frozenset((number,))))

    def _part(self, point: QPoint) -> tuple[int, int, str]:
        item = self.itemAt(point)
        if item is None:
            return -1, NONE, ""
        project, _ = item.data(ROLE_INFO)
        part = "box" if point.x() < self.BOX else "name"
        if project.id > NONE and self.pencil(self.visualItemRect(item)).contains(point):
            part = "pencil"
        return self.row(item), project.id, part

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        at, _, part = self._part(event.position().toPoint())
        over = at if part == "pencil" else -1
        if over != self.over_pencil:
            self.over_pencil = over
            self.viewport().update()

    def mouseReleaseEvent(self, event):
        at, number, part = self._part(event.position().toPoint())
        if at < 0 or event.button() != Qt.MouseButton.LeftButton:
            return
        if part == "pencil":
            self.done.emit()
            self.edit_wanted.emit(number)
        elif part == "box":
            self.toggle(number)
        else:
            self.pick(number)

    def keyPressEvent(self, event):
        item = self.currentItem()
        number = item.data(ROLE_INFO)[0].id if item is not None else NONE
        if item is not None and event.key() == Qt.Key.Key_Space:
            self.toggle(number)
        elif item is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.pick(number)
        elif number > NONE and event.key() == Qt.Key.Key_F2:
            self.done.emit()
            self.edit_wanted.emit(number)
        else:
            super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            _, _, part = self._part(event.pos())
            item = self.itemAt(event.pos())
            if item is not None:
                name = item.data(ROLE_INFO)[0].name
                item.setToolTip("Edit" if part == "pencil" else name)
        return super().viewportEvent(event)


class ProjectPopup(Panel):
    MAX_ROWS = 14

    def __init__(self, host, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(self.frame)
        column.setContentsMargins(5, 5, 5, 5)
        column.setSpacing(4)
        self.list = ProjectList(host.projects)
        self.list.done.connect(self.close)
        self.list.edit_wanted.connect(lambda number: edit_project(host, number))
        column.addWidget(self.list, 1)
        column.addWidget(rule())
        self.new_button = QPushButton(icons.icon("plus"), " New project")
        self.new_button.setObjectName("popupRow")
        self.new_button.clicked.connect(self._create)
        column.addWidget(self.new_button)
        self._host = host

    def _create(self):
        self.close()
        edit_project(self._host)

    def wanted_size(self) -> QSize:
        rows = min(self.MAX_ROWS, self.list.count())
        shown = rows == self.list.count()
        policy = Qt.ScrollBarPolicy
        self.list.setVerticalScrollBarPolicy(
            policy.ScrollBarAlwaysOff if shown else policy.ScrollBarAsNeeded
        )
        tall = self.new_button.sizeHint().height()
        return QSize(260, rows * ProjectList.ROW + tall + 21)


class Swatches(QWidget):
    """The colors for a project. Those of other projects have a dot. An own color has the last
    place."""

    picked = Signal(str)
    CELL, COLUMNS = 45, 8

    def __init__(self, color: str, taken: dict[str, str]):
        super().__init__()
        self.colors = list(PALETTE)
        if color not in self.colors:
            self.colors.append(color)
        self.color, self.taken = color, taken
        rows = len(PALETTE) // self.COLUMNS + 1
        self.setFixedSize(self.CELL * self.COLUMNS, 36 * rows)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Color")

    def _area(self, at: int) -> QRectF:
        row, column = divmod(at, self.COLUMNS)
        return QRectF(column * self.CELL + 4, row * 36 + 4, 34, 28)

    def at(self, point: QPoint) -> int:
        column, row = point.x() // self.CELL, point.y() // 36
        found = row * self.COLUMNS + column
        inside = 0 <= column < self.COLUMNS and 0 <= found < len(self.colors)
        return found if inside else -1

    def choose(self, color: str):
        if color not in self.colors:
            self.colors = [*PALETTE, color]
        self.color = color
        self.update()
        self.picked.emit(color)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for at, color in enumerate(self.colors):
            area = self._area(at)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(area, 5, 5)
            # what stands on it can be read on every color
            ink = "#161618" if contrast(color, "#161618") > 5 else "#ffffff"
            if color == self.color:
                icons.icon("check", ink).paint(painter, area.toRect().adjusted(8, 6, -8, -6))
                painter.setPen(QPen(QColor(C.SIGNAL if self.hasFocus() else C.TEXT), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(area.adjusted(-3, -3, 3, 3), 7, 7)
            elif color in self.taken:
                painter.setBrush(QColor(ink))
                painter.drawEllipse(area.center(), 3, 3)

    def mousePressEvent(self, event):
        at = self.at(event.position().toPoint())
        if at >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.choose(self.colors[at])

    def keyPressEvent(self, event):
        steps = {
            Qt.Key.Key_Left: -1,
            Qt.Key.Key_Right: 1,
            Qt.Key.Key_Up: -self.COLUMNS,
            Qt.Key.Key_Down: self.COLUMNS,
        }
        step = steps.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        self.choose(self.colors[(self.colors.index(self.color) + step) % len(self.colors)])

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            at = self.at(event.pos())
            self.setToolTip(self.taken.get(self.colors[at], "") if at >= 0 else "")
        return super().event(event)


class RepoTicks(QTreeWidget):
    """All saved repositories with a box for each."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("repoChoices")
        self.setAccessibleName("Repositories")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setMinimumHeight(220)
        self._before = None, None
        self.itemChanged.connect(lambda *_: self.changed.emit())
        self.itemPressed.connect(self._press)
        self.itemClicked.connect(self._clicked)

    def fill(self, saved, chosen):
        """The chosen ones first, so an existing project shows what is in it."""
        names, own = names_of(saved), {path_key(root) for root in chosen}
        with QSignalBlocker(self):
            self.clear()
            for root in sorted(saved, key=lambda r: (path_key(r) not in own, names[r].casefold())):
                item = QTreeWidgetItem([names[root]])
                item.setData(0, Qt.ItemDataRole.UserRole, root)
                item.setToolTip(0, root)
                item.setSizeHint(0, QSize(0, 28))
                ticked = path_key(root) in own
                item.setCheckState(0, Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
                self.addTopLevelItem(item)

    def _items(self) -> list[QTreeWidgetItem]:
        return [self.topLevelItem(i) for i in range(self.topLevelItemCount())]

    def _press(self, item: QTreeWidgetItem):
        self._before = item, item.checkState(0)

    def _clicked(self, item: QTreeWidgetItem):
        """A click beside the box ticks it too."""
        if (item, item.checkState(0)) == self._before:
            ticked = item.checkState(0) == Qt.CheckState.Checked
            item.setCheckState(0, Qt.CheckState.Unchecked if ticked else Qt.CheckState.Checked)

    def roots(self) -> list[str]:
        return [
            item.data(0, Qt.ItemDataRole.UserRole)
            for item in self._items()
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def find(self, text: str):
        words = text.casefold().split()
        for item in self._items():
            name = f"{item.text(0)} {item.toolTip(0)}".casefold()
            item.setHidden(not all(word in name for word in words))


class ProjectDialog(QDialog):
    """The name, the color and the repositories of a project."""

    def __init__(self, window, project: Project | None = None, roots=()):
        super().__init__(window)
        self.host, self.project = window, project
        self.deleted = False
        projects = window.projects
        self.setWindowTitle("Project" if project else "New project")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(6)
        layout.addWidget(self._section("Name"))
        self.name = QLineEdit(project.name if project else "")
        self.name.setMaxLength(MAX_NAME)
        self.name.setAccessibleName("Name")
        self.name.textChanged.connect(self._check)
        layout.addWidget(self.name)
        layout.addSpacing(10)
        row = QHBoxLayout()
        row.addWidget(self._section("Color"))
        row.addStretch()
        self.custom_button = QPushButton(icons.icon("palette", "signal"), " Custom")
        self.custom_button.setObjectName("batch")
        self.custom_button.setAutoDefault(False)
        self.custom_button.setToolTip("Any color, also as RGB")
        self.custom_button.clicked.connect(self._choose_color)
        row.addWidget(self.custom_button)
        layout.addLayout(row)
        taken = {p.color: p.name for p in projects.all() if project is None or p.id != project.id}
        self.swatches = Swatches(project.color if project else projects.next_color(), taken)
        layout.addWidget(self.swatches)
        layout.addSpacing(10)
        head = QHBoxLayout()
        self.count = self._section("Repositories")
        head.addWidget(self.count)
        head.addStretch()
        layout.addLayout(head)
        self.search = SearchField("search", "Search repositories")
        layout.addWidget(self.search)
        self.list = RepoTicks()
        own = [*roots, *(projects.members(project.id) if project else ())]
        self.list.fill(window.saved_repos(), own)
        self.search.textChanged.connect(self.list.find)
        self.list.changed.connect(self._count)
        layout.addWidget(self.list, 1)
        layout.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        if project:
            self.delete_button = QPushButton(icons.icon("trash", "error"), " Delete")
            self.delete_button.setToolTip("Delete the project. The repositories stay.")
            self.delete_button.setAutoDefault(False)
            self.delete_button.clicked.connect(self._delete)
            row.addWidget(self.delete_button)
        row.addStretch()
        self.save_button = QPushButton("Save" if project else "Create")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(self.save_button)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.save_button.setDefault(True)
        self.resize(402, 560)
        self._count()
        self._check()
        self.name.setFocus()
        self.name.selectAll()

    def _choose_color(self):
        color = choose_color(self, self.swatches.color)
        if color:
            self.swatches.choose(color)

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def roots(self) -> list[str]:
        return self.list.roots()

    def _count(self, *_):
        number = len(self.roots())
        self.count.setText(counted(number, "repository") if number else "Repositories")

    def _check(self, *_):
        name = self.name.text().strip()
        other = self.host.projects.named(name) if name else None
        double = other is not None and (self.project is None or other.id != self.project.id)
        self.save_button.setEnabled(bool(name) and not double)
        self.save_button.setToolTip(
            "" if name and not double else "Name in use" if name else "Name missing"
        )

    def _delete(self):
        self.deleted = True
        self.accept()


def edit_project(host, number: int = NONE, roots=()):
    """Make a project or change one. A new one with repositories comes from their menu."""
    projects = host.projects
    dialog = ProjectDialog(host, projects.get(number), roots)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        name, color = dialog.name.text(), dialog.swatches.color
        if dialog.deleted:
            undo = projects.remove(number)
            if undo is not None:
                host.offer_undo(f"{dialog.project.name} deleted", undo)
        elif dialog.project:
            projects.edit(number, name, color, dialog.roots())
        else:
            projects.create(name, color, dialog.roots())
    dialog.deleteLater()


def add_project_entries(menu: QMenu, host, roots: list[str]):
    """Favorite and projects, for one or several repositories."""
    projects = host.projects
    favorite = all(map(projects.is_favorite, roots))
    text = "Remove from favorites" if favorite else "Add to favorites"
    menu.addAction(
        icons.icon("star-full" if favorite else "star", "yellow" if favorite else "dim"),
        in_menu(text, "favorite"),
        lambda: projects.set_favorite(roots, not favorite),
    )
    more = menu.addMenu(icons.icon("disc"), "Projects")
    for project in projects.all():
        ticked = all(project.id in projects.ids(root) for root in roots)
        more.addAction(
            project_icon(project.color, ticked),
            project.name.replace("&", "&&"),
            lambda number=project.id, on=ticked: projects.assign(number, roots, not on),
        )
    if projects.all():
        more.addSeparator()
    more.addAction(icons.icon("plus"), "New project", lambda: edit_project(host, roots=roots))


def section_entries(menu: QMenu, host, key: str):
    """What the line of a project has in its menu."""
    kind, _, number = key.partition(":")
    if kind == "project" and int(number) != NONE:
        menu.addSeparator()
        menu.addAction(icons.icon("edit"), "Edit project", lambda: edit_project(host, int(number)))
