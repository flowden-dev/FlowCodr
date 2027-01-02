"""The commits of one or several repositories: the list, one commit, and what it changed."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path, PurePosixPath

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QMenu,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import commits, excerpt, helpers, icons
from .changefeed import ChangeFeed
from .commits import WORK, Changed, Commit, Details
from .components import (
    ROLE_INFO,
    ElidedLabel,
    ProjectDots,
    mono,
    paint_day,
    rule,
)
from .days import ago, day_begins, day_date, day_name, exact, full_date
from .glide import COMPLETE, WRAPPED
from .hints import Hint, hint, pressed
from .jobs import Job
from .popups import tool_button
from .sidepanel import PanelHeader
from .theme import C, project_shade, shown
from .widgets import DiffView, prepared

# rows of a list with many repositories. Older ones are in the list of their repository
SHOWN = 2000
# the colors of the people, readable in both themes. Red and green mean something else
PEOPLE = ("#3fdcf5", "#c792ea", "#ffd166", "#8fc7ff", "#ff8f6b")
# commits that are shown again without asking Git
KEPT = 40
# after so many characters a message is only in the repository
MAX_MESSAGE = 20_000


@dataclass(frozen=True)
class Head:
    """A line between the rows of a list, such as a day."""

    text: str
    date: str = ""
    note: str = ""
    day: date | None = None


@dataclass(frozen=True)
class Older:
    """The last line while there are more commits."""

    root: str


def initials(name: str) -> str:
    words = [word for word in name.replace("-", " ").replace("_", " ").split() if word[0].isalnum()]
    if not words:
        return "?"
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


@lru_cache(maxsize=512)
def person_color(name: str) -> str:
    """The same person has the same color everywhere."""
    return PEOPLE[hashlib.md5(name.casefold().encode(), usedforsecurity=False).digest()[0] % 5]


_circles: dict[tuple, QPixmap] = {}


def _circle(size: float, ratio: float, filling: QPixmap | str) -> QPixmap:
    """A round picture or a soft color. Both are in every row of a list, and a circle with smooth
    edges is the slowest thing in it, so each one is painted once."""
    pictured = isinstance(filling, QPixmap)
    key = (size, ratio, filling.cacheKey() if pictured else filling)
    if (found := _circles.get(key)) is not None:
        return found
    if len(_circles) > 400:
        _circles.clear()
    side = max(1, round(size * ratio))
    found = QPixmap(side, side)
    found.setDevicePixelRatio(ratio)
    found.fill(Qt.GlobalColor.transparent)
    if pictured:
        brush = QBrush(filling)
        scale = size / filling.width()
        brush.setTransform(QTransform(scale, 0, 0, scale, 0, 0))
    else:
        color = QColor(filling)
        color.setAlpha(44)
        brush = QBrush(color)
    painter = QPainter(found)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(brush)
    painter.drawEllipse(QRectF(0, 0, size, size))
    painter.end()
    _circles[key] = found
    return found


def paint_person(painter: QPainter, area: QRectF, name: str, picture: QPixmap | None = None):
    """The picture of a person, or the first letters of the name."""
    ratio = painter.device().devicePixelRatioF()
    color = shown(person_color(name))
    painter.drawPixmap(area.topLeft(), _circle(area.width(), ratio, picture or color))
    if picture is None:
        painter.setPen(QColor(color))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, initials(name))


class Person(QWidget):
    """The round sign of a person."""

    def __init__(self, avatars, size: int = 36, parent=None):
        super().__init__(parent)
        self.avatars = avatars
        self.name = self.email = ""
        self.setFixedSize(size, size)
        avatars.arrived.connect(self.update)

    def show_person(self, name: str, email: str):
        self.name, self.email = name, email
        self.update()

    def paintEvent(self, event):
        if self.name:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            font = QFont(self.font())
            font.setPointSizeF(self.width() * 0.33)
            font.setBold(True)
            painter.setFont(font)
            side = round(self.width() * self.devicePixelRatioF())
            picture = self.avatars.picture(self.email, side)
            paint_person(painter, QRectF(self.rect()), self.name, picture)


class Balance(QWidget):
    """How much of a commit was added and how much was removed."""

    def __init__(self):
        super().__init__()
        self.removed = self.added = 0
        self.setFixedSize(64, 6)

    def show_counts(self, removed: int, added: int):
        self.removed, self.added = removed, added
        self.setVisible(bool(removed or added))
        self.update()

    def paintEvent(self, event):
        total = self.removed + self.added
        if not total:
            return
        painter = QPainter(self)
        wide = self.width() if not self.added else round(self.width() * self.removed / total)
        if self.removed and self.added:
            wide = max(3, min(self.width() - 3, wide))
        painter.fillRect(QRect(0, 0, wide, self.height()), QColor(C.REMOVED))
        gap = 1 if self.removed and self.added else 0
        rest = QRect(wide + gap, 0, self.width() - wide - gap, self.height())
        painter.fillRect(rest, QColor(C.ADDED))


def head_of_day(day: date, today: date, note: str = "") -> Head:
    return Head(day_name(day, today), day_date(day, today), note, day)


def with_heads(
    found: Sequence[Commit],
    single: bool,
    older: str = "",
    work: Sequence[Commit] = (),
    today: date | None = None,
) -> list:
    """The commits under their days. In one repository those that are not here yet come first,
    and the changed files before everything."""
    today = today or date.today()
    rows: list = []
    if work:
        rows += [Head("Not committed"), *work]
    waiting = [commit for commit in found if commit.incoming] if single else []
    here = [commit for commit in found if not commit.incoming] if single else found
    for group, note in ((waiting, "Not pulled"), (here, "")):
        # thousands of commits have few days, so only the ends of a day are worked out
        begin = end = 0.0
        for commit in group:
            if not begin <= commit.when < end:
                day = min(datetime.fromtimestamp(commit.when).date(), today)
                begin, end = day_begins(day), day_begins(day + timedelta(days=1))
                if day == today:
                    # a clock that is ahead
                    end = float("inf")
                rows.append(head_of_day(day, today, note))
            rows.append(commit)
    if older:
        rows.append(Older(older))
    return rows


class CommitModel(QAbstractListModel):
    """Holds plain rows, so thousands of commits need no object of Qt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list = []

    def set_rows(self, rows: list):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def flags(self, index):
        if not index.isValid() or isinstance(self.rows[index.row()], Head):
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == ROLE_INFO:
            return row
        if isinstance(row, Commit):
            if role == Qt.ItemDataRole.ToolTipRole:
                if row.oid == WORK:
                    return f"{row.root}\n{row.subject}"
                state = "\nNot pulled" if row.incoming else "\nNot pushed" if row.outgoing else ""
                tags = f"\nTag {', '.join(row.tags)}" if row.tags else ""
                line = f"{row.author}, {exact(row.when)}\n{row.oid[:10]}"
                return f"{row.subject}\n{line}{tags}{state}"
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
                return ", ".join(filter(None, (row.subject, row.author, ago(row.when))))
        elif role == Qt.ItemDataRole.DisplayRole:
            return f"{row.text} {row.date}".strip() if isinstance(row, Head) else "Older commits"
        return None


class CommitDelegate(QStyledItemDelegate):
    """Who, what, where and when on one line."""

    HEIGHT = 32
    FACE = 22
    MAX_TAGS = 2
    # what a message has at least before other columns are shown
    SUBJECT = 150

    def __init__(self, avatars, parent=None):
        super().__init__(parent)
        self.avatars = avatars
        self.several = False
        self.widths = 0, 0
        # where the repositories are on the web, by their folder
        self.pages: dict[str, str] = {}
        # how the repositories are called in the list beside this one
        self.names: dict[str, str] = {}
        # and the colors of their projects
        self.colors: dict[str, str] = {}
        # new commits the user looked at
        self.read: set[str] = set()
        self.set_fonts()

    def name_of(self, root: str) -> str:
        return self.names.get(root) or Path(root).name

    def set_fonts(self):
        """Kept, because a new font has to look for its characters with every row."""
        self.font = QFont(self.parent().font())
        self.small = QFont(self.font)
        self.small.setPointSizeF(9)
        self.strong = QFont(self.small)
        self.strong.setBold(True)
        self.code = mono(8.75)
        self.sign = QFont(self.font)
        self.sign.setPointSizeF(6.6)
        self.sign.setBold(True)
        self.metrics, self.code_metrics = QFontMetrics(self.font), QFontMetrics(self.code)
        self.small_metrics = QFontMetrics(self.small)

    def measure(self, rows: list, several: bool):
        """The names of people and repositories form two columns."""
        self.several = several
        # the style sheet sets the font of the list only now
        self.parent().ensurePolished()
        self.set_fonts()
        metrics, small = self.metrics, self.small_metrics
        found = [row for row in rows if isinstance(row, Commit) and row.oid != WORK]
        people = {commit.author for commit in found}
        places = {self.name_of(root) for root in {c.root for c in found}} if several else ()
        self.widths = (
            min(150, max(map(metrics.horizontalAdvance, people), default=0) + 2),
            min(170, max(map(small.horizontalAdvance, places), default=0) + 2),
        )

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        row, rect = index.data(ROLE_INFO), option.rect
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font, small, metrics = self.font, self.small, self.metrics
        if isinstance(row, Head):
            paint_day(painter, rect, row, self.strong, small)
            painter.restore()
            return
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        if isinstance(row, Older):
            painter.setFont(font)
            painter.setPen(QColor(C.SIGNAL))
            painter.drawText(rect.adjusted(66, 0, -12, 0), middle, "Older commits")
            painter.restore()
            return
        y, work = rect.center().y(), row.oid == WORK
        self._paint_state(painter, QRect(rect.left() + 14, y - 6, 13, 13), row)
        face = QRectF(rect.left() + 35, y - self.FACE / 2 + 0.5, self.FACE, self.FACE)
        if work:
            icons.icon("edit", "warn").paint(painter, face.toRect().adjusted(3, 3, -3, -3))
        else:
            self.avatars.want(row, self.pages.get(row.root, ""))
            painter.setFont(self.sign)
            side = round(self.FACE * painter.device().devicePixelRatioF())
            paint_person(painter, face, row.author, self.avatars.picture(row.email, side))
        people, places = self.widths
        painter.setFont(font)
        left, right = rect.left() + 66, rect.right() - 14
        # the message comes first, then the repository, and a picture says the person as well
        room = right - left - 88 - self.SUBJECT
        beside = places + (34 if self.colors else 18)
        with_place = self.several and room >= beside
        if with_place:
            room -= beside
        if people and room >= people + 18 and not work:
            painter.setPen(QColor(C.TEXT if chosen else C.DIM))
            name = metrics.elidedText(row.author, Qt.TextElideMode.ElideRight, people)
            painter.drawText(QRect(left, rect.top(), people, rect.height()), middle, name)
            left += people + 18
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        # the day is above it already
        when = ago(row.when) if row.when else ""
        if not work and not when.endswith(("now", "min ago", "h ago")):
            when = f"{datetime.fromtimestamp(row.when):%H:%M}"
        wide = 74
        far = middle | Qt.AlignmentFlag.AlignRight
        painter.drawText(QRect(right - wide, rect.top(), wide, rect.height()), far, when)
        right -= wide + 14
        if with_place:
            name = self.small_metrics.elidedText(
                self.name_of(row.root), Qt.TextElideMode.ElideMiddle, places
            )
            painter.drawText(QRect(right - places, rect.top(), places, rect.height()), far, name)
            if color := self.colors.get(row.root):
                end = right - self.small_metrics.horizontalAdvance(name) - 9
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(project_shade(color)))
                painter.drawEllipse(QRectF(end - 7, y - 3, 7, 7))
            right -= beside
        # one that is not pulled has its arrow
        if row.new and not row.incoming and row.oid not in self.read:
            right = self._paint_new(painter, right, rect)
        if row.tags and right - left > 240:
            left = self._paint_tags(painter, left, rect, row.tags)
        painter.setFont(font)
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        room = max(0, right - left)
        text = metrics.elidedText(row.subject, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRect(left, rect.top(), room, rect.height()), middle, text)
        painter.restore()

    def _paint_tags(self, painter: QPainter, left: int, rect: QRect, tags: tuple[str, ...]) -> int:
        """Releases stand out before the message. Returns where that begins."""
        painter.setFont(self.code)
        names = list(tags[: self.MAX_TAGS])
        if len(tags) > self.MAX_TAGS:
            names[-1] = f"+{len(tags) - self.MAX_TAGS + 1}"
        for name in names:
            name = self.code_metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, 110)
            wide = self.code_metrics.horizontalAdvance(name) + 26
            area = QRectF(left, rect.center().y() - 8.5, wide, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.AMBER_SOFT))
            painter.drawRoundedRect(area, 4, 4)
            icons.icon("tag", "warn").paint(painter, QRect(left + 6, rect.center().y() - 5, 11, 11))
            painter.setPen(QColor(C.AMBER))
            text = area.adjusted(20, 0, 0, 0)
            painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, name)
            left += wide + 8
        return left

    def _paint_new(self, painter: QPainter, right: int, rect: QRect) -> int:
        """Somebody else made it since the last visit. Returns where the message ends."""
        painter.setFont(self.small)
        painter.setPen(QColor(C.SIGNAL))
        wide = self.small_metrics.horizontalAdvance("New")
        place = QRect(right - wide, rect.top(), wide + 2, rect.height())
        painter.drawText(place, Qt.AlignmentFlag.AlignVCenter, "New")
        return right - wide - 12

    @staticmethod
    def _paint_state(painter: QPainter, place: QRect, commit: Commit):
        if commit.incoming:
            icons.icon("download", "signal").paint(painter, place)
        elif commit.outgoing:
            icons.icon("upload", "warn").paint(painter, place)


class CommitList(QListView):
    picked = Signal(object)
    opened = Signal(object)
    older_wanted = Signal(str)

    def __init__(self, avatars, parent=None):
        super().__init__(parent)
        self.setObjectName("commits")
        self.setAccessibleName("Commits")
        self.setModel(CommitModel(self))
        self.setItemDelegate(CommitDelegate(avatars, self))
        avatars.arrived.connect(self.viewport().update)
        self.verticalScrollBar().valueChanged.connect(lambda _: self._pin_day())
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # until the user chose a commit, the latest one is shown
        self.touched = False
        self.clicked.connect(self._clicked)
        self.activated.connect(self._activated)

    def rows(self) -> list:
        return self.model().rows

    def current(self) -> Commit | None:
        row = self.currentIndex().data(ROLE_INFO)
        return row if isinstance(row, Commit) else None

    def show_rows(self, rows: list, several: bool):
        """Keeps the chosen commit and what is on screen, also when others came above it."""
        if rows == self.rows() and several == self.itemDelegate().several:
            return
        before, bar = self.current(), self.verticalScrollBar()
        line = self.itemDelegate().HEIGHT
        at = self.currentIndex().row() * line - bar.value() if before is not None else 0
        top = bar.value() == 0
        self.itemDelegate().measure(rows, several)
        self.model().set_rows(rows)
        found = None
        if before is not None and self.touched:
            found = next(
                (
                    i
                    for i, row in enumerate(rows)
                    if isinstance(row, Commit)
                    and row.oid == before.oid
                    and (row.oid != WORK or row.root == before.root)
                ),
                None,
            )
        # the changed files are above it, and only shown when somebody chooses them
        own = [i for i, row in enumerate(rows) if isinstance(row, Commit)]
        first = next((i for i in own if rows[i].oid != WORK), own[0] if own else None)
        wanted = first if found is None else found
        if wanted is not None:
            self.setCurrentIndex(self.model().index(wanted))
        if found is None or top:
            self.scrollToTop()
        else:
            self.updateGeometries()
            bar.setValue(found * line - at)
        if wanted is None:
            self.picked.emit(None)
        self._pin_day()

    # the day of the first row stays in sight

    def _pin_day(self):
        self.viewport().update(QRect(0, 0, self.viewport().width(), self.LINE * 2))

    LINE = CommitDelegate.HEIGHT

    def pinned(self) -> Head | None:
        """The day that scrolled away above the rows on screen."""
        top = self.verticalScrollBar().value()
        at, rows = top // self.LINE, self.rows()
        if not top or at >= len(rows):
            return None
        for i in range(at, -1, -1):
            if isinstance(rows[i], Head):
                return rows[i] if i * self.LINE < top else None
        return None

    def paintEvent(self, event):
        super().paintEvent(event)
        head = self.pinned()
        if head is None:
            return
        top, rows = self.verticalScrollBar().value(), self.rows()
        after = top // self.LINE + 1
        # the next day pushes this one out
        shift = after * self.LINE - top - self.LINE
        if after >= len(rows) or not isinstance(rows[after], Head):
            shift = 0
        area = QRect(0, shift, self.viewport().width(), self.LINE)
        if not event.rect().intersects(area):
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(area, QColor(C.CODE))
        delegate = self.itemDelegate()
        paint_day(painter, area, head, delegate.strong, delegate.small)
        painter.end()

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        super().scrollTo(index, hint)
        above = self.visualRect(index).top()
        if index.isValid() and 0 <= above < self.LINE and index.row():
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - (self.LINE - above))

    def show_day(self, day: date) -> bool:
        """Scroll to a day, and choose its first commit."""
        rows = self.rows()
        at = next((i for i, r in enumerate(rows) if isinstance(r, Head) and r.day == day), None)
        if at is None:
            return False
        self.touched = True
        self.setCurrentIndex(self.model().index(at + 1))
        self.verticalScrollBar().setValue(at * self.LINE)
        self.setFocus()
        return True

    def show_commit(self, oid: str) -> bool:
        """Choose a commit by its ID, if it is on the list."""
        rows = self.rows()
        at = next((i for i, r in enumerate(rows) if getattr(r, "oid", "") == oid), None)
        if at is None:
            return False
        self.touched = True
        self.setCurrentIndex(self.model().index(at))
        self.scrollTo(self.currentIndex(), QAbstractItemView.ScrollHint.PositionAtCenter)
        return True

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        row = current.data(ROLE_INFO)
        if isinstance(row, Commit):
            self.picked.emit(row)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.itemDelegate().set_fonts()

    def _clicked(self, index):
        row = index.data(ROLE_INFO)
        if isinstance(row, Older):
            self.older_wanted.emit(row.root)

    def _activated(self, index):
        row = index.data(ROLE_INFO)
        if isinstance(row, Older):
            self.older_wanted.emit(row.root)
        elif isinstance(row, Commit):
            self.opened.emit(row)

    def mousePressEvent(self, event):
        self.touched = True
        before = self.current()
        super().mousePressEvent(event)
        # the first one is chosen already when the list opens, and a click still means it
        if before is not None and self.current() is before:
            self.picked.emit(before)

    def keyPressEvent(self, event):
        self.touched = True
        if event.matches(QKeySequence.StandardKey.Copy):
            commit = self.current()
            if commit is not None and commit.oid != WORK:
                QApplication.clipboard().setText(commit.oid)
            return
        super().keyPressEvent(event)


class CommitDetail(QWidget):
    """One commit: the whole message, who made it, when, and the files."""

    # a file of the commit on screen, and whether somebody chose it
    file_picked = Signal(int, bool)
    ready = Signal()

    def __init__(self, host, panels):
        super().__init__()
        self.host = host
        self.setObjectName("sidebar")
        self.commit: Commit | None = None
        self.details: Details | None = None
        self._job: Job | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(PanelHeader.HEIGHT)
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 0, 6, 0)
        row.setSpacing(4)
        # the repository, by the name it has in the list
        self.names: dict[str, str] = {}
        self.place = ElidedLabel()
        self.place.setObjectName("section")
        self.dots = ProjectDots()
        row.addWidget(self.dots)
        row.addWidget(self.place, 1)
        self.web_button = tool_button("external", "Open in browser", self._open_page)
        self.web_button.setFixedSize(24, 26)
        row.addWidget(self.web_button)
        column.addWidget(head)
        column.addWidget(rule())
        self.message = QScrollArea()
        self.message.setWidgetResizable(True)
        self.message.setFrameShape(QFrame.Shape.NoFrame)
        self.message.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        words = QVBoxLayout(page)
        words.setContentsMargins(16, 14, 16, 16)
        words.setSpacing(12)
        self.subject = QLabel()
        self.subject.setObjectName("commitSubject")
        words.addWidget(self.subject)
        who = QHBoxLayout()
        who.setSpacing(12)
        self.person = Person(host.avatars, 40)
        who.addWidget(self.person)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.author = ElidedLabel()
        self.author.setObjectName("commitAuthor")
        self.when = ElidedLabel()
        self.when.setObjectName("patchMeta")
        names.addWidget(self.author)
        names.addWidget(self.when)
        who.addLayout(names, 1)
        words.addLayout(who)
        facts = QHBoxLayout()
        facts.setSpacing(8)
        self.id_button = QPushButton()
        self.id_button.setObjectName("commitId")
        self.id_button.setIcon(icons.icon("copy", "dim"))
        self.id_button.setIconSize(QSize(13, 13))
        self.id_button.setToolTip("Copy commit ID")
        self.id_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.id_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.id_button.clicked.connect(self._copy)
        self.state = QLabel()
        self.state.setObjectName("commitState")
        self.tags = QLabel()
        self.tags.setObjectName("commitTags")
        for part in (self.id_button, self.state, self.tags):
            facts.addWidget(part)
        facts.addStretch(1)
        words.addLayout(facts)
        self.body = QLabel()
        self.body.setObjectName("commitBody")
        words.addWidget(self.body)
        words.addStretch(1)
        for label in (self.subject, self.body):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label in (self.subject, self.body, self.author, self.when, self.state, self.tags):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWidget(page)
        column.addWidget(self.message)
        self.line = rule()
        column.addWidget(self.line)
        self.totals = QWidget()
        sums = QHBoxLayout(self.totals)
        sums.setContentsMargins(16, 8, 10, 6)
        sums.setSpacing(12)
        self.summary = QLabel()
        self.summary.setObjectName("patchMeta")
        self.balance = Balance()
        sums.addWidget(self.summary)
        sums.addWidget(self.balance)
        sums.addStretch(1)
        self.fold_button = tool_button("unfold", "Show all changes", self._fold)
        self.fold_button.setFixedSize(26, 24)
        sums.addWidget(self.fold_button)
        column.addWidget(self.totals)
        self.feed = ChangeFeed()
        self.feed.open_wanted.connect(self._open_file)
        self.feed.chosen.connect(lambda _: self._pick(False))
        self.feed.folded.connect(self._name_fold)
        # the frames around the code have the same distance to both edges
        self.feed_row = QHBoxLayout()
        self.feed_row.setContentsMargins(12, 0, 12, 0)
        self.feed_row.addWidget(self.feed)
        self.feed.verticalScrollBar().rangeChanged.connect(self._make_room)
        column.addLayout(self.feed_row, 1)
        self.setMinimumWidth(280)
        # the buttons and files of the last commit stay while the next one is read in a moment
        self._seen: dict[tuple[str, str], tuple] = {}
        self._late = QTimer(self)
        self._late.setSingleShot(True)
        self._late.setInterval(150)
        self._late.timeout.connect(self._show_files)
        self._reading: Job | None = None
        # a file to choose as soon as the lines are there
        self._wanted_file = -1
        self.show_commit(None)

    def show_commit(self, commit: Commit | None):
        same = commit is not None and self.commit is not None and commit.oid == self.commit.oid
        if same and commit.oid == WORK:
            # its files are others after every edit
            same = commit == self.commit
        self.commit = commit
        if same:
            self._show_facts()
            return
        self.stop()
        self.details = None
        self._wanted_file = -1
        for part in (self.message, self.line, self.totals):
            part.setVisible(commit is not None)
        self.web_button.setVisible(False)
        self.show_place()
        if commit is None:
            self.feed.clear_changes()
            return
        work = commit.oid == WORK
        self.subject.setText("Not committed" if work else commit.subject)
        self.person.setVisible(not work)
        self.author.setVisible(not work)
        self.person.show_person(commit.author, commit.email)
        self.author.setText(commit.author)
        self.author.setToolTip(commit.email)
        self.id_button.setText(commit.oid[:10])
        self.body.hide()
        self._show_facts()
        self._fit()
        self._read()

    def _read(self):
        engine, commit = self.host.engine, self.commit
        if engine is None:
            return
        if (known := self._seen.get((commit.root, commit.oid))) is not None:
            # a commit never changes, so going back to one needs no work. What is around it may
            # have changed, such as whether it is pushed
            self.details = replace(known[0], commit=commit)
            self._show_details(known[1])
            self.ready.emit()
            return
        job = self._job = Job(lambda: commits.details(engine, commit), self)

        def finished():
            job.deleteLater()
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Commit %s: %s", commit.oid, job.error)
                self._show_files(str(job.error).splitlines()[0])
                return
            self.details = job.value
            self._show_details()
            self.ready.emit()

        self._late.start()
        job.finished.connect(finished)
        job.start()

    def show_place(self):
        root = self.commit.root if self.commit is not None else ""
        self.place.setText(self.names.get(root) or Path(root).name if root else "Commit")
        self.place.setToolTip(root)
        self.dots.show_projects(self.host.projects.of(root) if root else ())

    def stop(self):
        """Nobody waits for the commit any more. It ends in the background."""
        self._late.stop()
        for name in ("_job", "_reading"):
            job = getattr(self, name)
            if job is not None:
                setattr(self, name, None)
                job.token.cancel()
                self.host.retire(job)

    def _read_lines(self):
        """The changed lines come behind the names of the files."""
        engine, commit, files = self.host.engine, self.commit, self.details.files

        def work():
            return helpers.excerpt(excerpt.read(engine, commit, files))

        job = self._reading = Job(work, self)

        def finished():
            job.deleteLater()
            if job.abandoned:
                return
            self._reading = None
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Lines of %s: %s", commit.oid, job.error)
                self.feed.clear_changes()
                return
            if commit.oid != WORK:
                self._seen[commit.root, commit.oid] = (self.details, job.value)
                while len(self._seen) > KEPT:
                    del self._seen[next(iter(self._seen))]
            self._show_lines(job.value)

        job.finished.connect(finished)
        job.start()

    def _show_lines(self, lines):
        self.feed.show_changes(lines, self.details.files, not self.closed)
        wanted, self._wanted_file = self._wanted_file, -1
        if wanted >= 0:
            self.feed.choose(wanted)

    def _show_facts(self):
        """What changes while a commit is on screen: how long ago it was, and where it is."""
        commit = self.commit
        work = commit.oid == WORK
        if work:
            when = ago(commit.when).replace("now", "just now")
            self.when.setText(f"Last change {when}" if commit.when else "")
            self.when.setToolTip(exact(commit.when) if commit.when else "")
        else:
            then = datetime.fromtimestamp(commit.when)
            # without the day of the week it fits the narrowest panel
            self.when.setText(f"{full_date(then.date()).split(', ')[1]}, {then:%H:%M}")
            times = f"{full_date(then.date())}, {then:%H:%M}"
            if abs(commit.written - commit.when) > 60:
                times += f"\nWritten {exact(commit.written)}"
            self.when.setToolTip(f"{ago(commit.when)}\n{times}")
        words, tone = "", ""
        if commit.incoming:
            words, tone = "Not pulled", "signal"
        elif commit.outgoing:
            words, tone = "Not pushed", "warn"
        self.state.setText(words)
        if self.state.property("tone") != tone:
            self.state.setProperty("tone", tone)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)
        self.state.setVisible(bool(words))
        self.id_button.setVisible(not work)
        if commit.tags:
            # the narrowest panel has room for one
            metrics, more = self.tags.fontMetrics(), len(commit.tags) - 1
            name = metrics.elidedText(commit.tags[0], Qt.TextElideMode.ElideMiddle, 96)
            self.tags.setText(f"{name} +{more}" if more else name)
            self.tags.setToolTip("\n".join(commit.tags))
        self.tags.setVisible(bool(commit.tags))

    def _show_details(self, lines=None):
        """`lines` are the changed lines when they are known already."""
        found = self.details
        body = found.body
        # the first paragraph is above already
        head, _, rest = body.partition("\n\n")
        if " ".join(head.split()) == found.commit.subject.strip():
            body = rest
        body = body.strip()
        if len(body) > MAX_MESSAGE:
            body = body[:MAX_MESSAGE].rstrip() + "…"
        self.body.setText(body)
        self.body.setVisible(bool(body))
        if found.committer and found.committer != found.commit.author:
            self.author.setToolTip(f"{found.commit.email}\nCommitted by {found.committer}")
        self.web_button.setVisible(bool(found.address))
        self._show_files()
        self._fit()
        if lines is None:
            self._read_lines()
        else:
            self._show_lines(lines)

    def _show_files(self, problem: str = ""):
        self._late.stop()
        found = self.details
        self.balance.show_counts(0, 0)
        if found is None:
            self.summary.setText(problem)
            self.feed.clear_changes()
            return
        files = found.files
        count = "1 file" if len(files) == 1 else f"{len(files):,} files"
        counts = [file.counts for file in files if file.counts]
        removed, added = (sum(c[side] for c in counts) for side in (0, 1))
        self.balance.show_counts(removed, added)
        for number, sign, color in ((added, "+", C.ADDED), (removed, "−", C.REMOVED)):
            if number:
                count += f'&nbsp;&nbsp;&nbsp;<span style="color:{color}">{sign}{number:,}</span>'
        self.summary.setText(count)
        self.fold_button.hide()

    def _make_room(self, *_):
        """The scroll bar stands in the distance to the edge, so the frames keep their width."""
        bar = self.feed.verticalScrollBar()
        right = 2 if bar.maximum() > 0 else 12
        if self.feed_row.contentsMargins().right() != right:
            self.feed_row.setContentsMargins(12, 0, right, 0)

    @property
    def closed(self) -> bool:
        """The user wants to see the names only."""
        return self.host.store.get("commit_lines", True) is False

    def _fold(self):
        """Show the lines of all files, or none of them. The choice is kept."""
        wanted = not self.feed.all_open()
        self.feed.open_all(wanted)
        self.host.save_later(lambda: self.host.store.set("commit_lines", wanted))

    def _name_fold(self):
        everything = self.feed.all_open()
        self.fold_button.setVisible(bool(self.feed.excerpt.tops))
        self.fold_button.setIcon(icons.icon("fold" if everything else "unfold"))
        name = "Hide all changes" if everything else "Show all changes"
        self.fold_button.setToolTip(name)
        self.fold_button.setAccessibleName(name)

    def _open_file(self, index: int):
        """Both versions of a file beside each other."""
        self.feed.choose(index, scroll=False)
        self._pick(True)

    def current_file(self) -> int:
        """The file that is chosen, or the one that will be once the lines are there."""
        return self.feed.current_file() if self.feed.files else self._wanted_file

    def choose_file(self, index: int):
        if self.feed.files:
            self.feed.choose(index)
        else:
            self._wanted_file = index

    def _pick(self, chosen: bool):
        row = self.feed.current_file()
        if self.details is not None and 0 <= row < len(self.details.files):
            self.file_picked.emit(row, chosen)

    def step(self, direction: int) -> str:
        """The next or previous file. Tells when it started over."""
        total = self.feed.count()
        if not total:
            return "none"
        row = self.feed.current_file()
        wanted = (row + direction) % total if row >= 0 else 0
        self.feed.choose(wanted)
        if total == 1:
            return "only"
        return "" if row < 0 or 0 <= row + direction < total else "wrap"

    def _fit(self):
        """The message gets the height it needs, and at most a third of the room."""
        page = self.message.widget()
        wide = self.width() or 300
        needed = page.layout().heightForWidth(wide)
        self.message.setFixedHeight(max(80, min(needed + 2, self.height() * 2 // 5)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.commit is not None:
            self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and self.details is not None:
            self._show_files()

    def set_code_font(self, size: int, family: str):
        self.feed.set_code_font(size, family)

    def _open_page(self):
        if self.details is not None and self.details.address:
            QDesktopServices.openUrl(QUrl(self.details.address))

    def _copy(self):
        if self.commit is not None:
            QApplication.clipboard().setText(self.commit.oid)
            self.id_button.setIcon(icons.icon("check", "ok"))
            QTimer.singleShot(1500, self, lambda: self.id_button.setIcon(icons.icon("copy", "dim")))


class ChangesPage(QWidget):
    """A file of a commit, before and after it."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.commit: Commit | None = None
        self.file: Changed | None = None
        self._job: Job | None = None
        self.diff = DiffView()
        self.diff.old_label.setText("Before")
        self.diff.new_label.setText("After")
        for label, text in zip(self.diff.formatted_labels, ("Before", "After"), strict=True):
            label.findChild(QLabel, "paneTitle").setText(text)
        self.diff.left.setAccessibleName("File before the commit")
        self.diff.right.setAccessibleName("File after the commit")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("fileBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(8)
        self.title = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.title.setObjectName("fileTitle")
        self.folder = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.folder.setObjectName("fileDir")
        for label in (self.title, self.folder):
            label.setTextFormat(Qt.TextFormat.PlainText)
            row.addWidget(label)
        row.addWidget(self.diff.summary)
        row.addStretch(1)
        self.raw_button = tool_button("markdown", "")
        hint(self.raw_button, Hint("Raw text", "raw_text"))
        self.raw_button.setCheckable(True)
        self.raw_button.toggled.connect(self._show_raw)
        self.raw_button.hide()
        row.addWidget(self.raw_button)
        self.editor_button = tool_button("code", "")
        hint(self.editor_button, Hint("Open in editor", "editor"))
        self.editor_button.clicked.connect(self.open_in_editor)
        row.addWidget(self.editor_button)
        row.addSpacing(8)
        row.addWidget(self.diff.change_count)
        self.previous = tool_button("chevron-up", "")
        hint(self.previous, Hint("Previous change", "prev_change"))
        self.previous.clicked.connect(lambda: self.step_change(-1))
        self.next = tool_button("chevron-down", "")
        hint(self.next, Hint("Next change", "next_change"))
        self.next.clicked.connect(lambda: self.step_change(1))
        row.addWidget(self.previous)
        row.addWidget(self.next)
        bar.setMinimumWidth(1)
        self.bar = bar
        column.addWidget(bar)
        column.addWidget(self.diff, 1)
        for view in (*self.diff.editors(), self.diff.formatted):
            view.installEventFilter(self)
        self.diff.moved.connect(self._controls)
        self.clear()

    def clear(self, text: str = "No file"):
        self.stop()
        self.commit = self.file = None
        self.bar.hide()
        self.diff.clear(text)

    def stop(self):
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            self.host.retire(job)

    def show_file(self, commit: Commit, file: Changed):
        if commit == self.commit and file == self.file and commit.oid == WORK:
            return
        same = self.commit is not None and (self.commit.oid, self.file) == (commit.oid, file)
        if same and commit.oid != WORK:
            return
        self.stop()
        self.commit, self.file = commit, file
        place = PurePosixPath(file.path)
        self.title.setText(place.name)
        self.title.setToolTip(file.path)
        folder = "" if str(place.parent) == "." else str(place.parent)
        if file.old_path != file.path:
            folder = f"{folder}   was {file.old_path}".strip()
        self.folder.setText(folder)
        self.bar.show()
        if file.link:
            self.diff.clear("Another repository")
            return
        engine = self.host.engine
        if not same:
            self.diff.clear("Preparing comparison…", keep_picture=True)
        job = self._job = Job(
            lambda: prepared(helpers.compare(commits.comparison(engine, commit, file))), self
        )

        def finished():
            job.deleteLater()
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("flowcodr").warning("%s: %s", file.path, job.error)
                self.diff.clear(str(job.error).splitlines()[0])
                return
            self.diff.show_render(job.value, file.counts)
            self._controls()

        job.finished.connect(finished)
        job.start()

    def _controls(self):
        self.raw_button.setVisible(self.diff.has_forms)
        for button in (self.previous, self.next):
            button.setEnabled(bool(self.diff.changes))
        self.editor_button.setVisible(self.file is not None and self.file.kind != "Deleted")

    def switch_raw(self):
        if self.diff.has_forms:
            self.raw_button.toggle()

    def _show_raw(self, raw: bool):
        self.diff.set_raw_text(raw)
        self._controls()

    def step_change(self, direction: int):
        changes, index = self.diff.changes, self.diff.change_index
        self.diff.navigate(direction)
        if len(changes) == 1:
            self.host.notice.say("Only change")
        elif changes and not 0 <= index + direction < len(changes):
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def look_on(self, direction: int):
        state = self.diff.look_on(direction)
        if not state:
            self.host.notice.say("No changes")
        elif state == COMPLETE:
            self.host.notice.say("All changes visible", "check")
        elif state == WRAPPED:
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and self.file is not None:
            for name, work, direction in (
                ("look_on", self.look_on, 1),
                ("look_back", self.look_on, -1),
                ("file_below", self.host.repo_view.step_file, 1),
                ("file_above", self.host.repo_view.step_file, -1),
            ):
                if pressed(event, name):
                    work(direction)
                    return True
        return super().eventFilter(watched, event)

    def open_in_editor(self):
        """The file as it is now, which may be newer than the commit."""
        if self.file is None:
            return
        path = Path(self.commit.root) / self.file.path
        if not path.is_file():
            self.host.repo_view.status.note("The file no longer exists", "warn")
            return
        self.host.open_code(path, self.diff.line_number(True) if self.diff.changes else 1)

    def set_code_font(self, size: int, family: str):
        for editor in self.diff.editors():
            editor.set_code_font(size, family)

    def show_whitespace(self, visible: bool):
        for editor in self.diff.editors():
            editor.show_whitespace(visible)


def commit_menu(parent, commit: Commit, details: Details | None, point: QPoint):
    """What can be done with a commit of the list."""
    if commit.oid == WORK:
        return
    menu = QMenu(parent)
    copy = QApplication.clipboard().setText
    menu.addAction(icons.icon("copy"), "Copy commit ID\tCtrl+C", lambda: copy(commit.oid))
    menu.addAction(icons.icon("text"), "Copy message", lambda: copy(_message(commit, details)))
    if details is not None and details.commit.oid == commit.oid and details.address:
        address = details.address
        menu.addAction(
            icons.icon("external"),
            "Open in browser",
            lambda: QDesktopServices.openUrl(QUrl(address)),
        )
    menu.exec(point)
    menu.deleteLater()


def _message(commit: Commit, details: Details | None) -> str:
    known = details is not None and details.commit.oid == commit.oid
    return details.body if known else commit.subject
