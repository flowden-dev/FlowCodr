"""The list of the repositories: the state of each one, and a button to pull it."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QListWidget,
    QStyle,
    QStyledItemDelegate,
)

from . import icons
from .commitview import Head
from .components import ROLE_INFO, mono
from .theme import C

UPDATES, PROBLEMS, REST = "Updates", "Problems", "No updates"


@dataclass(frozen=True)
class Row:
    """A repository in the list. `words` are short facts with their color."""

    root: str
    name: str = "All repositories"
    icon: str = "ring"
    tone: str = "dim"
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


class RepoDelegate(QStyledItemDelegate):
    """The state, the name, a quiet line with the branch and what is up, and a button to pull."""

    PILL_HEIGHT = 22

    def __init__(self, parent):
        super().__init__(parent)
        self.frame = 0
        # the row whose button is under the mouse
        self.over = -1

    def sizeHint(self, option, index):
        return QSize(200, 34 if isinstance(index.data(ROLE_INFO), Head) else 48)

    @staticmethod
    def pill(rect: QRect, row: Row) -> QRect:
        """The button of a row, empty without something to pull. The one for a build has no
        number, so it is always there and only seen under the mouse."""
        if row.root and row.button == "hammer":
            return QRect(rect.right() - 12 - 30, rect.center().y() - 11, 30, 22)
        if not row.pull or not row.root or row.button != "download":
            return QRect()
        wide = 34 + QFontMetrics(mono(8.75, True)).horizontalAdvance(f"{row.pull:,}")
        return QRect(rect.right() - 12 - wide, rect.center().y() - 11, wide, 22)

    @staticmethod
    def _fitting(row: Row, room: int, metrics: QFontMetrics) -> list[tuple[str, str]]:
        """What is up matters most, then the branch, and quiet words only with room for them."""

        def wide(words) -> int:
            return sum(metrics.horizontalAdvance(text) + 12 for text, _ in words) - 12

        words = list(row.words)
        branch = [(row.branch, "dim")] if row.branch else []
        while words and words[-1][1] == "dim" and wide(branch + words) > room:
            words.pop()
        if branch and wide(branch + words) > room:
            free = room - wide(words) - 12
            cut = metrics.elidedText(row.branch, Qt.TextElideMode.ElideMiddle, free)
            branch = [(cut, "dim")] if free > 56 else []
        return branch + words

    @staticmethod
    def paint_head(painter, rect: QRect, text: str):
        painter.save()
        small = QFont(painter.font())
        small.setPointSizeF(9)
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        painter.drawText(rect.adjusted(12, 0, -12, -6), Qt.AlignmentFlag.AlignBottom, text)
        painter.restore()

    def paint(self, painter, option, index):
        row = index.data(ROLE_INFO)
        if isinstance(row, Head):
            self.paint_head(painter, option.rect, row.text)
            return
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        several = chosen and len(self.parent().selectedIndexes()) > 1
        if several and index == self.parent().currentIndex():
            # the one the pages beside the list are about
            painter.fillRect(QRect(rect.left(), rect.top(), 2, rect.height()), QColor(C.SIGNAL))
        scale = painter.device().devicePixelRatioF()
        place = QRect(rect.left() + 12, rect.center().y() - 7, 16, 16)
        if row.turning:
            frames = icons.spinner("signal", 16, scale)
            painter.drawPixmap(place.topLeft(), frames[self.frame % icons.SPINNER_FRAMES])
        else:
            icons.icon(row.icon, row.tone).paint(painter, place)
        pill = self.pill(rect, row)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if row.button == "hammer" and not (hovered and row.ready):
            pill = QRect()
        left = rect.left() + 40
        right = (pill.left() - 8) if pill.isValid() else rect.right() - 12
        bold, small = mono(9.75, True), mono(8.75)
        painter.setFont(bold)
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        room = max(0, right - left)
        name = QFontMetrics(bold).elidedText(row.name, Qt.TextElideMode.ElideMiddle, room)
        painter.drawText(QRect(left, rect.top() + 6, room, 20), middle, name)
        painter.setFont(small)
        metrics = QFontMetrics(small)
        for text, tone in self._fitting(row, room, metrics):
            painter.setPen(QColor(icons.tone_color(tone)))
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, right - left))
            painter.drawText(QRect(left, rect.top() + 25, right - left, 17), middle, text)
            left += metrics.horizontalAdvance(text) + 12
        if pill.isValid():
            over = index.row() == self.over
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.SIGNAL if over else C.SIGNAL_SOFT_OVER))
            painter.drawRoundedRect(pill, 4, 4)
            tone = "void" if over else "signal"
            place = QRect(pill.left() + 7, pill.center().y() - 6, 14, 14)
            if row.button == "hammer":
                place.moveCenter(pill.center())
            icons.icon(row.button, tone).paint(painter, place)
            if row.button == "download":
                painter.setFont(mono(8.75, True))
                painter.setPen(QColor(C.ON_SIGNAL if over else C.SIGNAL))
                painter.drawText(pill.adjusted(26, 0, 0, 0), middle, f"{row.pull:,}")
        painter.restore()


class RepoList(QListWidget):
    """The repositories. The button in a row pulls or builds without choosing the row first."""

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
        self._pressed = ""

    def _button_at(self, point: QPoint) -> tuple[int, str]:
        item = self.itemAt(point)
        row = item.data(ROLE_INFO) if item is not None else None
        if isinstance(row, Row) and row.ready:
            if RepoDelegate.pill(self.visualItemRect(item), row).contains(point):
                return self.row(item), row.root
        return -1, ""

    def _hover(self, at: int):
        delegate = self.itemDelegate()
        if at != delegate.over:
            delegate.over = at
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if at >= 0 else Qt.CursorShape.ArrowCursor
            )
            self.viewport().update()

    def mouseMoveEvent(self, event):
        self._hover(self._button_at(event.position().toPoint())[0])
        if not self._pressed:
            super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover(-1)
        self.view.mouse_left()

    def mousePressEvent(self, event):
        self._pressed = ""
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._button_at(event.position().toPoint())[1]
        if not self._pressed:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        root, self._pressed = self._pressed, ""
        if not root:
            super().mouseReleaseEvent(event)
        elif self._button_at(event.position().toPoint())[1] == root:
            self.view.row_button(root)

    def mouseDoubleClickEvent(self, event):
        # two quick clicks on the button are no double click on the row
        if not self._button_at(event.position().toPoint())[1]:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Delete):
            self.view.remove_chosen()
            return
        if event.key() == Qt.Key.Key_Escape and self.view.end_filter():
            return
        super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            root = self._button_at(event.pos())[1]
            item = self.itemAt(event.pos())
            row = item.data(ROLE_INFO) if item is not None else None
            if root:
                tip = f"Pull {counted(row.pull, 'commit')}" if row.pull else "Build"
            else:
                tip = self.view.tip(row) if isinstance(row, Row) else ""
            if item is not None:
                item.setToolTip(tip)
        return super().viewportEvent(event)
