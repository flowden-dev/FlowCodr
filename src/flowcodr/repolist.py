"""The list of the repositories, shared by the views of the repositories and of the builds: a
row for each one, in sections that can be closed."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from zlib import crc32

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QPoint,
    QRect,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QFrame,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
)

from . import icons
from .components import ROLE_INFO
from .projects import NONE, PALETTE, Project, Scope
from .storage import path_key
from .theme import C, mixed, project_shade

# the keys of the sections. Those of a project and of a kind of build have a number or name too
FAVORITES, UPDATES, PROBLEMS, REST, PROJECT = "favorites", "updates", "problems", "rest", "project"
# the state of a row as a dot at its left: something new, something to look at, or an error.
# Without one everything is fine
NEWS, LOOK, ERROR = "news", "look", "error"
DOTS = {NEWS: "SIGNAL", LOOK: "AMBER", ERROR: "REMOVED"}
# how much of its color is in the ground of a tile and a tag
TINT = 0.12
# so many colors of the palette are for repositories while there is no project
OWN_COLORS = 8


@dataclass(frozen=True)
class Row:
    """A repository in the list. `words` are short facts with their color."""

    root: str
    name: str = "All repositories"
    state: str = ""
    branch: str = ""
    words: tuple[tuple[str, str], ...] = ()
    # the button at the right end: its icon, and the commits it stands for
    button: str = "download"
    pull: int = 0
    turning: bool = False
    # whether the button can be used now
    ready: bool = True
    group: str = REST
    # the numbers in the bar that count it
    marks: frozenset[str] = frozenset()
    # what it is: a repository, a solution or a Python project
    kind: str = "repo"
    # an icon with its tone for what opens it, where no section says so
    sign: tuple[str, str] = ()
    favorite: bool = False
    projects: tuple[Project, ...] = ()
    # for sorting, the latest commit or build
    when: float = 0.0


@dataclass(frozen=True)
class Section:
    """The line above some repositories. A click closes and opens it."""

    key: str
    text: str
    color: str = ""
    count: int = 0
    closed: bool = False


def letter(name: str) -> str:
    """What stands on the tile of a repository, the name itself and not the folder before it."""
    own = name.rpartition("/")[2]
    return next((sign for sign in own if sign.isalnum()), "?").upper()


@lru_cache(maxsize=4096)
def own_color(name: str) -> str:
    """The same repository always has the same color."""
    return PALETTE[crc32(name.casefold().encode()) % OWN_COLORS]


def names_of(roots: list[str]) -> dict[str, str]:
    """What the repositories are called. Two with the same name get their folder in front."""
    names = {root: Path(root).name or root for root in roots}
    often = Counter(name.casefold() for name in names.values())
    return {
        root: name if often[name.casefold()] == 1 else f"{Path(root).parent.name}/{name}"
        for root, name in names.items()
    }


def counted(number: int, noun: str) -> str:
    if noun.endswith("y"):
        return f"{number:,} {noun if number == 1 else noun[:-1] + 'ies'}"
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def since(seconds: float) -> str:
    minutes = int(seconds // 60)
    return "just now" if not minutes else f"{minutes} min ago" if minutes < 60 else "a while ago"


def finds(row: Row, words: list[str]) -> bool:
    """Whether every word is in the name, the branch or a project of a repository."""
    text = " ".join((row.name, row.branch, *(p.name for p in row.projects))).casefold()
    return all(word in text for word in words)


def by_name(row: Row) -> str:
    return row.name.casefold()


def latest(row: Row) -> tuple[float, str]:
    return -row.when, row.name.casefold()


def by_state(row: Row) -> tuple[int, str]:
    """What can be pulled first, then what needs a look."""
    return {UPDATES: 0, PROBLEMS: 1}.get(row.group, 2), row.name.casefold()


def by_project(rows: Iterable[Row]) -> list[tuple[Section, list[Row]]]:
    """Each repository once, under the first of its projects."""
    found: dict[int, tuple[Section, list[Row]]] = {}
    rest: list[Row] = []
    for row in rows:
        if not row.projects:
            rest.append(row)
            continue
        first = row.projects[0]
        section = Section(f"{PROJECT}:{first.id}", first.name, first.color)
        found.setdefault(first.id, (section, []))[1].append(row)
    parts = sorted(found.values(), key=lambda part: part[0].text.casefold())
    return [*parts, (Section(f"{PROJECT}:{NONE}", "No project"), rest)]


def arranged(
    parts: Sequence[tuple[Section, list[Row]]], closed: Iterable[str] = ()
) -> list[Row | Section]:
    """The sections with something in them. A single one that says nothing new needs no line."""
    parts = [(section, rows) for section, rows in parts if rows]
    if len(parts) == 1 and not parts[0][0].key.startswith((FAVORITES, PROJECT)):
        return list(parts[0][1])
    listed: list[Row | Section] = []
    for section, rows in parts:
        shut = section.key in closed
        listed.append(replace(section, count=len(rows), closed=shut))
        if not shut:
            listed += rows
    return listed


class RepoDelegate(QStyledItemDelegate):
    """The state as a dot, a tile in the color of the project, the name with a star above a quiet
    line, the project, and a button at the right."""

    ROW, COMPACT, SECTION = 48, 28, 32
    TILE, SMALL_TILE = 26, 18
    STAR = 14
    # where the tile begins, and how far it is to the name
    TILE_LEFT, GAP, SIGN_GAP = 26, 10, 5
    # a shorter piece of a project says nothing
    LEAST_TAG = 44

    def __init__(self, parent):
        super().__init__(parent)
        self.frame = 0
        self.compact = False
        # what the list says already: the section above a row is its project, and everything
        # belongs to this one
        self.grouped = False
        self.apart = True
        self.only = NONE
        # without any project each repository has a color of its own
        self.own_colors = True
        # the row whose button or star is under the mouse
        self.over = -1
        self.over_star = -1
        self.set_fonts()

    def set_fonts(self):
        """Kept, because a new font has to look for its characters with every row."""
        self.plain = QFont(self.parent().font())
        self.bold = QFont(self.plain)
        self.bold.setPointSizeF(10)
        self.bold.setWeight(QFont.Weight.DemiBold)
        self.small = QFont(self.plain)
        self.small.setPointSizeF(9)
        self.tag = QFont(self.plain)
        self.tag.setPointSizeF(8)
        self.tag.setWeight(QFont.Weight.Medium)
        self.number = QFont(self.small)
        self.number.setBold(True)
        self.metrics = {
            name: QFontMetrics(getattr(self, name)) for name in ("bold", "small", "tag", "number")
        }

    def height(self, row) -> int:
        if isinstance(row, Section):
            return self.SECTION
        return self.COMPACT if self.compact else self.ROW if row.root else 40

    def sizeHint(self, option, index):
        return QSize(200, self.height(index.data(ROLE_INFO)))

    # where the parts are

    @staticmethod
    def pill(rect: QRect, row: Row) -> QRect:
        """The button of a row, empty without something to pull. The one for a build has no
        number, so it is always there and only seen under the mouse."""
        if row.root and row.button == "hammer":
            return QRect(rect.right() - 10 - 30, rect.center().y() - 10, 30, 22)
        if not row.pull or not row.root or row.button != "download":
            return QRect()
        wide = 30 + 8 * len(f"{row.pull:,}")
        return QRect(rect.right() - 10 - wide, rect.center().y() - 10, wide, 22)

    @property
    def side(self) -> int:
        return self.SMALL_TILE if self.compact else self.TILE

    def _shift(self, row: Row | None) -> int:
        """The room of the sign before the tile."""
        return self.side + self.SIGN_GAP if row is not None and row.sign else 0

    def sign(self, rect: QRect) -> QRectF:
        """What opens the repository. It is as large as the tile behind it."""
        top = rect.center().y() + 1 - self.side / 2
        return QRectF(rect.left() + self.TILE_LEFT, top, self.side, self.side)

    def tile(self, rect: QRect, row: Row | None = None) -> QRectF:
        return self.sign(rect).translated(self._shift(row), 0)

    def left(self, row: Row | None = None) -> int:
        return self.TILE_LEFT + self._shift(row) + self.side + self.GAP

    def _end(self, rect: QRect, row: Row) -> int:
        """Where the texts and the projects end."""
        pill = self.pill(rect, row) if row.button != "hammer" else QRect()
        return pill.left() - 8 if pill.isValid() else rect.right() - 10

    def _name(self, rect: QRect, row: Row) -> tuple[QRect, str, QRect]:
        """The place of the name, what fits of it, and the place of the star behind it."""
        left = rect.left() + self.left(row)
        top, tall = (rect.top(), rect.height()) if self.compact else (rect.top() + 5, 20)
        # the room of the star is always kept, so a name never changes under the mouse
        end = self.pill(rect, row).left() - 8 if row.button == "hammer" else self._end(rect, row)
        room = max(24, end - left - self.STAR - 6)
        metrics = self.metrics["bold"]
        text = metrics.elidedText(row.name, Qt.TextElideMode.ElideMiddle, room)
        wide = metrics.horizontalAdvance(text)
        star = QRect(left + wide + 6, top + (tall - self.STAR) // 2, self.STAR, self.STAR)
        return QRect(left, top, wide + 2, tall), text, star

    def star(self, rect: QRect, row: Row) -> QRect:
        """Where a click changes the favorite."""
        if not row.root:
            return QRect()
        return self._name(rect, row)[2].adjusted(-4, -4, 4, 4)

    def _tags(self, row: Row) -> tuple[Project, ...]:
        """The projects that nothing else on screen names."""
        found = row.projects
        if self.grouped and not (self.apart and row.favorite):
            found = found[1:]
        return tuple(project for project in found if project.id != self.only)

    def _loud(self, row: Row) -> list[tuple[str, str]]:
        return [word for word in row.words if word[1] != "dim"]

    def _wide(self, words) -> int:
        return sum(self.metrics["small"].horizontalAdvance(text) + 10 for text, _ in words)

    def tags(self, row: Row, room: int) -> list[tuple[Project | None, str, int]]:
        """What fits of the projects: each with its text and width. None stands for the number
        of those that are left out. The name and what is up come first."""
        projects, metrics = self._tags(row), self.metrics["tag"]
        if not projects:
            return []
        found, used = [], 0
        for at, project in enumerate(projects):
            rest = len(projects) - at - 1
            more = metrics.horizontalAdvance(f"+{rest}") + 6 if rest else 0
            wide = metrics.horizontalAdvance(project.name) + 14
            free = room - used - more
            if wide > free and (at or free < self.LEAST_TAG):
                break
            wide = min(wide, free)
            text = metrics.elidedText(project.name, Qt.TextElideMode.ElideRight, wide - 12)
            found.append((project, text, wide))
            used += wide + 4
        if found and len(found) < len(projects):
            text = f"+{len(projects) - len(found)}"
            found.append((None, text, metrics.horizontalAdvance(text) + 2))
        return found

    # painting

    def paint(self, painter, option, index):
        row = index.data(ROLE_INFO)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if isinstance(row, Section):
            self._paint_section(painter, option, row)
        else:
            self._paint_row(painter, option, index, row)
        painter.restore()

    def _paint_section(self, painter, option, row: Section):
        """The name, how many there are, and a line to the edge."""
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        line = QRect(rect.left(), rect.bottom() - 25, rect.width(), 24)
        left, right = line.left() + 12, line.right() - 10
        painter.setFont(self.small)
        painter.setPen(QColor(C.TEXT if hovered else C.DIM))
        metrics = self.metrics["small"]
        room = max(20, right - left - 80)
        text = metrics.elidedText(row.text, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRect(left, line.top(), room + 30, line.height()), middle, text)
        painter.setPen(QColor(C.FAINT))
        left += metrics.horizontalAdvance(text) + 8
        number = f"{row.count:,}"
        painter.drawText(QRect(left, line.top(), 60, line.height()), middle, number)
        left += metrics.horizontalAdvance(number) + 10
        if hovered or row.closed:
            place = QRect(right - 13, line.center().y() - 6, 14, 14)
            icon = "chevron-right" if row.closed else "chevron-down"
            icons.icon(icon, "text" if hovered else "dim").paint(painter, place)
            right -= 20
        if right > left:
            painter.fillRect(QRect(left, line.center().y() + 1, right - left, 1), QColor(C.LINE))

    def _paint_row(self, painter, option, index, row: Row):
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if chosen or hovered:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT if chosen else C.ROW))
        several = chosen and len(self.parent().selectedIndexes()) > 1
        if several and index == self.parent().currentIndex():
            # the one the pages beside the list are about
            painter.fillRect(QRect(rect.left(), rect.top(), 2, rect.height()), QColor(C.SIGNAL))
        ink = QColor(C.SIGNAL if chosen else C.TEXT)
        if not row.root:
            tile = self.tile(rect).toRect()
            icons.icon("layers", "signal" if chosen else "dim").paint(
                painter, QRect(tile.center().x() - 7, tile.center().y() - 7, 16, 16)
            )
            painter.setFont(self.bold)
            painter.setPen(ink)
            area = rect.adjusted(self.left(), 0, -10, 0)
            name = self.metrics["bold"].elidedText(
                row.name, Qt.TextElideMode.ElideRight, area.width()
            )
            painter.drawText(area, middle, name)
            return
        self._paint_dot(painter, rect, row)
        if row.sign:
            self._paint_sign(painter, self.sign(rect), *row.sign)
        self._paint_tile(painter, rect, row)
        place, name, star = self._name(rect, row)
        painter.setFont(self.bold)
        painter.setPen(ink)
        painter.drawText(place, middle, name)
        if row.favorite:
            icons.icon("star-full", "yellow").paint(painter, star)
        elif hovered:
            over = index.row() == self.over_star
            icons.icon("star-full" if over else "star", "yellow" if over else "faint").paint(
                painter, star
            )
        pill = self.pill(rect, row)
        builds = row.button == "hammer" and hovered and row.ready
        if row.button == "hammer" and not builds:
            pill = QRect()
        # the button for a build takes the place of the projects under the mouse
        end = pill.left() - 8 if builds else self._end(rect, row)
        if self.compact:
            loud = self._loud(row)[:1]
            left = star.right() + 10
            tags = [] if builds else self.tags(row, end - left - self._wide(loud))
            right = self._paint_tags(painter, rect, end, tags)
            left = max(left, right - self._wide(loud) + 8)
            self._paint_words(painter, QRect(left, rect.top(), right - left, rect.height()), loud)
        else:
            left = rect.left() + self.left(row)
            most = max(star.right() + 10, left + self._wide(self._loud(row)))
            tags = [] if builds else self.tags(row, end - most)
            right = self._paint_tags(painter, rect, end, tags)
            line = QRect(left, rect.top() + 25, right - left, 17)
            self._paint_words(painter, line, self._fitting(row, line.width()))
        if pill.isValid():
            self._paint_pill(painter, pill, row, index.row() == self.over)

    def _paint_dot(self, painter, rect: QRect, row: Row):
        color = getattr(C, DOTS.get(row.state, "OUTLINE"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(rect.left() + 9, rect.center().y() - 3, 8, 8))

    def _color(self, row: Row) -> str:
        if row.projects:
            return project_shade(row.projects[0].color)
        return project_shade(own_color(row.name)) if self.own_colors else ""

    @staticmethod
    def _paint_sign(painter, area: QRectF, icon: str, tone: str):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(mixed(icons.tone_color(tone), C.PANEL, TINT)))
        painter.drawRoundedRect(area, 5, 5)
        edge = round(area.width() * 0.15)
        icons.icon(icon, tone).paint(painter, area.toRect().adjusted(edge, edge, -edge, -edge))

    def _paint_tile(self, painter, rect: QRect, row: Row):
        """The first letter in the color of the project. While something runs it turns."""
        tile, color = self.tile(rect, row), self._color(row)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(mixed(color or C.TEXT, C.PANEL, TINT)))
        painter.drawRoundedRect(tile, 5, 5)
        if row.turning:
            place = QRect(0, 0, 14, 14)
            place.moveCenter(tile.center().toPoint())
            frames = icons.spinner("signal", 14, painter.device().devicePixelRatioF())
            painter.drawPixmap(place.topLeft(), frames[self.frame % icons.SPINNER_FRAMES])
            return
        painter.setFont(self.number if self.compact else self.bold)
        painter.setPen(QColor(color or C.DIM))
        painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, letter(row.name))

    def _fitting(self, row: Row, room: int) -> list[tuple[str, str]]:
        """What is up matters most, then the branch, and quiet words only with room for them."""
        loud = self._loud(row)
        used = self._wide(loud)
        branch = [(row.branch, "dim")] if row.branch else []
        # the gap behind the last word needs no room
        room += 8
        if branch and used + self._wide(branch) > room:
            free = room - used - 10
            cut = self.metrics["small"].elidedText(row.branch, Qt.TextElideMode.ElideMiddle, free)
            branch = [(cut, "dim")] if free > 40 else []
        used += self._wide(branch)
        kept = []
        for word in row.words:
            if word[1] == "dim":
                if used + self._wide([word]) > room:
                    break
                kept.append(word)
                used += self._wide([word])
        # as they were, with the branch in front
        return branch + [word for word in row.words if word in loud or word in kept]

    def _paint_words(self, painter, line: QRect, words):
        metrics, left = self.metrics["small"], line.left()
        painter.setFont(self.small)
        for text, tone in words:
            room = line.right() - left
            if room < 12:
                return
            painter.setPen(QColor(icons.tone_color(tone)))
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
            place = QRect(left, line.top(), room, line.height())
            painter.drawText(place, Qt.AlignmentFlag.AlignVCenter, text)
            left += metrics.horizontalAdvance(text) + 10

    def _paint_tags(self, painter, rect: QRect, end: int, tags) -> int:
        """The projects by name at the right. Tells where they begin."""
        if not tags:
            return end
        begin = left = end - sum(wide + 4 for _, _, wide in tags) + 4
        painter.setFont(self.tag)
        for project, text, wide in tags:
            place = QRect(left, rect.center().y() - 7, wide, 17)
            painter.setPen(QColor(C.DIM))
            if project is not None:
                color = project_shade(project.color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(mixed(color, C.PANEL, TINT)))
                painter.drawRoundedRect(place, 4, 4)
                painter.setPen(QColor(color))
            painter.drawText(place, Qt.AlignmentFlag.AlignCenter, text)
            left += wide + 4
        return begin - 8

    def _paint_pill(self, painter, pill: QRect, row: Row, over: bool):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.SIGNAL if over else C.SIGNAL_SOFT_OVER))
        painter.drawRoundedRect(pill, 4, 4)
        tone = "void" if over else "signal"
        place = QRect(pill.left() + 7, pill.center().y() - 6, 14, 14)
        if row.button == "hammer":
            place.moveCenter(pill.center())
        icons.icon(row.button, tone).paint(painter, place)
        if row.button == "download":
            painter.setFont(self.number)
            painter.setPen(QColor(C.ON_SIGNAL if over else C.SIGNAL))
            area = pill.adjusted(22, 0, -4, 0)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, f"{row.pull:,}")


class AddRow(QAbstractButton):
    """The last row of the list, which adds something to it."""

    HEIGHT = 36

    def __init__(self, parent, tip: str):
        super().__init__(parent)
        self.setText("Add")
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        # at the bottom edge while the list is longer than its place
        self.stuck = False

    def paintEvent(self, event):
        painter = QPainter(self)
        delegate, rect = self.parent().itemDelegate(), self.rect()
        over = self.underMouse() or self.hasFocus()
        painter.fillRect(rect, QColor(C.ROW if over else C.PANEL))
        if self.stuck:
            painter.fillRect(QRect(0, 0, rect.width(), 1), QColor(C.LINE))
        tile = delegate.tile(rect).toRect()
        place = QRect(tile.center().x() - 7, tile.center().y() - 7, 16, 16)
        icons.icon("plus", "text" if over else "dim").paint(painter, place)
        painter.setFont(delegate.plain)
        painter.setPen(QColor(C.TEXT if over else C.DIM))
        area = rect.adjusted(delegate.left(), 0, 0, 0)
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, self.text())

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()


class RepoList(QListWidget):
    """The repositories. The button in a row pulls or builds without choosing the row first,
    and the star makes it a favorite. Only what is on screen has an item."""

    section_clicked = Signal(str)
    section_menu = Signal(str, QPoint)
    # letters that were typed, which begin a search
    typed = Signal(str)

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setObjectName("buildRepos")
        self.setItemDelegate(RepoDelegate(self))
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAccessibleName("Repositories")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._items: dict[str, QListWidgetItem] = {}
        self._pressed = ("", "")
        # said instead of an empty list
        self.nothing = "No match"
        self._tall = 0
        self.add_row: AddRow | None = None

    def set_add(self, tip: str, add):
        self.add_row = AddRow(self, tip)
        self.add_row.clicked.connect(add)
        self._place_add()

    def _place_add(self):
        """Below the last row, or at the bottom edge when the list is longer than its place."""
        row = self.add_row
        if row is None:
            return
        tall = AddRow.HEIGHT
        stuck = self._tall + tall > self.height()
        self.setViewportMargins(0, 0, 0, tall if stuck else 0)
        if stuck != row.stuck:
            row.stuck = stuck
            row.update()
        top = self.height() - tall if stuck else self._tall
        row.setGeometry(0, top, self.viewport().width(), tall)

    def _measure(self):
        height = self.itemDelegate().height
        self._tall = sum(map(height, self.listed()))
        self._place_add()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_add()

    # rows

    def info(self, at: int) -> Row | Section:
        return self.item(at).data(ROLE_INFO)

    def listed(self) -> list[Row | Section]:
        return [self.info(i) for i in range(self.count())]

    def rows(self) -> list[Row]:
        """The repositories on screen, with the row for all of them."""
        return [row for row in self.listed() if isinstance(row, Row)]

    def roots(self) -> list[str]:
        return [row.root for row in self.rows() if row.root]

    def item_of(self, root) -> QListWidgetItem | None:
        return self._items.get(path_key(root) if root else "")

    def put(self, row: Row) -> bool:
        """New facts for one row. Tells whether it is on screen."""
        item = self.item_of(row.root)
        if item is not None and item.data(ROLE_INFO) != row:
            self._fill(item, row)
        return item is not None

    @staticmethod
    def _fill(item: QListWidgetItem, row: Row | Section):
        """The row, and in words what is drawn of it."""
        if isinstance(row, Section):
            words = [row.text, counted(row.count, "repository")]
        else:
            pull = [f"{counted(row.pull, 'commit')} to pull"] if row.pull else []
            words = [row.name, *(text for text, _ in row.words), *pull]
        item.setData(ROLE_INFO, row)
        item.setData(Qt.ItemDataRole.AccessibleTextRole, ", ".join(words))

    @staticmethod
    def _keys(rows) -> list:
        return [(type(row), row.key if isinstance(row, Section) else row.root) for row in rows]

    def show_rows(self, rows: list[Row | Section]) -> bool:
        """Take over a list. Tells whether it has other rows or another order, and then nothing
        is chosen any more."""
        known = self.listed()
        if known == rows:
            return False
        if self._keys(known) == self._keys(rows):
            for at, (old, new) in enumerate(zip(known, rows, strict=True)):
                if old != new:
                    self._fill(self.item(at), new)
            return False
        bar = self.verticalScrollBar()
        top = bar.value()
        with QSignalBlocker(self):
            self.clear()
            self._items = {}
            for row in rows:
                item = QListWidgetItem()
                self._fill(item, row)
                if isinstance(row, Section):
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                else:
                    self._items[path_key(row.root) if row.root else ""] = item
                self.addItem(item)
        self._hover(-1)
        self._measure()
        bar.setValue(top)
        return True

    # selection

    def select(self, roots: Iterable[str], current: str | None = None) -> list[str]:
        """Choose repositories without telling anybody. Returns those that are on screen."""
        items = [(root, self.item_of(root)) for root in dict.fromkeys(roots)]
        items = [(root, item) for root, item in items if item is not None]
        with QSignalBlocker(self):
            self.clearSelection()
            for _, item in items:
                item.setSelected(True)
            if items:
                front = next((item for root, item in items if root == current), items[0][1])
                self.setCurrentItem(front, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.viewport().update()
        return [root for root, _ in items]

    def selected_roots(self) -> list[str]:
        """The chosen repositories in the order of the list. The row for all is an empty one."""
        found = sorted(index.row() for index in self.selectedIndexes())
        rows = [self.info(at) for at in found]
        return [row.root for row in rows if isinstance(row, Row)]

    # drawing

    def set_compact(self, compact: bool):
        delegate = self.itemDelegate()
        if delegate.compact != compact:
            delegate.compact = compact
            self.scheduleDelayedItemsLayout()
            self._measure()
            self.viewport().update()

    def name_projects(self, grouped: bool, scope: Scope, some: bool):
        """Where the projects are named already, the rows leave them out. `some` tells whether
        there are projects at all."""
        delegate = self.itemDelegate()
        delegate.own_colors = not some
        delegate.grouped = grouped and not scope.single
        delegate.apart = not scope.favorites
        delegate.only = next(iter(scope.projects)) if scope.single else NONE
        self.viewport().update()

    def turn(self, frame: int):
        """The spinners go on."""
        self.itemDelegate().frame = frame
        area = self.viewport().rect()
        for item in self._items.values():
            row = item.data(ROLE_INFO)
            if row.turning and (place := self.visualItemRect(item)).intersects(area):
                self.viewport().update(place)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            delegate = self.itemDelegate()
            if isinstance(delegate, RepoDelegate):
                delegate.set_fonts()

    def paintEvent(self, event):
        super().paintEvent(event)
        if any(self._items) or not self.nothing or self.count() > 1:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(C.DIM))
        area = self.viewport().rect().adjusted(0, 0, 0, -self.viewport().height() // 3)
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.nothing)

    # mouse and keys

    def _at(self, point: QPoint) -> tuple[int, Row | Section | None, str]:
        """The row under a point, and which part of it: `button`, `star` or nothing."""
        item = self.itemAt(point)
        if item is None:
            return -1, None, ""
        row, at = item.data(ROLE_INFO), self.row(item)
        if isinstance(row, Row) and row.root:
            rect, delegate = self.visualItemRect(item), self.itemDelegate()
            if row.ready and delegate.pill(rect, row).contains(point):
                return at, row, "button"
            if delegate.star(rect, row).contains(point):
                return at, row, "star"
        return at, row, ""

    def _hover(self, at: int, part: str = "", section: bool = False):
        delegate = self.itemDelegate()
        button, star = at if part == "button" else -1, at if part == "star" else -1
        if (button, star) != (delegate.over, delegate.over_star):
            delegate.over, delegate.over_star = button, star
            self.viewport().update()
        hand = bool(part) or section
        shape = Qt.CursorShape.PointingHandCursor if hand else Qt.CursorShape.ArrowCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def mouseMoveEvent(self, event):
        at, row, part = self._at(event.position().toPoint())
        self._hover(at, part, isinstance(row, Section))
        if not any(self._pressed):
            super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover(-1)
        self.view.mouse_left()

    def _target(self, point: QPoint) -> tuple[str, str]:
        """What a click there does, apart from choosing a row."""
        _, row, part = self._at(point)
        if isinstance(row, Section):
            return "section", row.key
        return (part, row.root) if part else ("", "")

    def mousePressEvent(self, event):
        target = self._target(event.position().toPoint())
        self._pressed = ("", "")
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = target
        # a line between the rows never takes the selection away
        if not self._pressed[0] and target[0] != "section":
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, ("", "")
        if not pressed[0]:
            super().mouseReleaseEvent(event)
        elif self._target(event.position().toPoint()) == pressed:
            part, key = pressed
            if part == "section":
                self.section_clicked.emit(key)
            elif part == "star":
                self.view.host.projects.toggle_favorite([key])
            else:
                self.view.row_button(key)

    def mouseDoubleClickEvent(self, event):
        # two quick clicks on a part of the row are no double click on the row
        target = self._target(event.position().toPoint())
        if not target[0]:
            super().mouseDoubleClickEvent(event)
        elif event.button() == Qt.MouseButton.LeftButton:
            self._pressed = target

    def contextMenuEvent(self, event):
        _, row, _ = self._at(event.pos())
        if isinstance(row, Section):
            self.section_menu.emit(row.key, event.globalPos())
            return
        super().contextMenuEvent(event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Delete):
            self.view.remove_chosen()
            return
        if event.key() == Qt.Key.Key_Escape and self.view.end_filter():
            return
        text, keys = event.text(), event.modifiers()
        control = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        if text.strip() and text.isprintable() and not keys & control:
            self.typed.emit(text)
            return
        super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            at, row, part = self._at(event.pos())
            if part == "button":
                tip = f"Pull {counted(row.pull, 'commit')}" if row.pull else "Build"
            elif part == "star":
                tip = "Remove from favorites" if row.favorite else "Add to favorites"
            else:
                tip = self.view.tip(row) if isinstance(row, Row) else ""
            if at >= 0:
                self.item(at).setToolTip(tip)
        return super().viewportEvent(event)
