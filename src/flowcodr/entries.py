"""A short list of things the user set up, such as rules: each one can be switched off, moved,
copied and removed, and the chosen one is changed in the fields below it."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildsetup import small_button
from .theme import C

ROLE_NOTE = Qt.ItemDataRole.UserRole + 1
ROLE_ICON = Qt.ItemDataRole.UserRole + 2
ROLE_BAD = Qt.ItemDataRole.UserRole + 3


def fields() -> QGridLayout:
    """Names at the left, their fields in one column, a small button at the right."""
    grid = QGridLayout()
    grid.setContentsMargins(8, 0, 8, 4)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    grid.setColumnMinimumWidth(0, 100)
    grid.setColumnStretch(1, 1)
    return grid


class _EntryDelegate(QStyledItemDelegate):
    """A switch at the left, the name, and a quiet word at the right."""

    HEIGHT, TRACK = 32, QSize(26, 14)

    def sizeHint(self, option, index):
        return QSize(160, self.HEIGHT)

    @classmethod
    def switch_area(cls, rect: QRect) -> QRect:
        return QRect(rect.left() + 10, rect.center().y() - 6, cls.TRACK.width(), cls.TRACK.height())

    def paint(self, painter, option, index):
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        left = rect.left() + 10
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        if state is not None:
            on = Qt.CheckState(state) == Qt.CheckState.Checked
            self._paint_switch(painter, self.switch_area(rect), on)
            left += self.TRACK.width() + 12
        else:
            on = True
        sign = index.data(ROLE_ICON)
        if sign:
            icons.icon(*sign).paint(painter, QRect(left, rect.center().y() - 7, 15, 15))
            left += 24
        right = rect.right() - 12
        painter.setFont(option.font)
        metrics = QFontMetrics(option.font, painter.device())
        if index.data(ROLE_BAD):
            icons.icon("alert", "error").paint(
                painter, QRect(right - 14, rect.center().y() - 7, 15, 15)
            )
            right -= 24
        note = index.data(ROLE_NOTE) or ""
        if note:
            wide = min(metrics.horizontalAdvance(note) + 2, rect.width() // 2)
            painter.setPen(QColor(C.DIM))
            text = metrics.elidedText(note, Qt.TextElideMode.ElideRight, wide)
            painter.drawText(
                QRect(right - wide, rect.top(), wide, rect.height()),
                middle | Qt.AlignmentFlag.AlignRight,
                text,
            )
            right -= wide + 12
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT if on else C.FAINT))
        name = metrics.elidedText(index.data() or "", Qt.TextElideMode.ElideRight, right - left)
        painter.drawText(QRect(left, rect.top(), right - left, rect.height()), middle, name)
        painter.restore()

    @staticmethod
    def _paint_switch(painter, area: QRect, on: bool):
        track = QRectF(area).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(C.SIGNAL if on else C.OUTLINE), 1))
        painter.setBrush(QColor(C.SIGNAL if on else C.PANEL))
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        size = track.height() - 5
        left = track.right() - size - 2.5 if on else track.left() + 2.5
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.ON_SIGNAL if on else C.DIM))
        painter.drawEllipse(QRectF(left, track.top() + 2.5, size, size))


class EntryList(QWidget):
    """Keeps one object per row. `chosen` tells which one, `changed` that the list is another."""

    chosen = Signal(int)
    changed = Signal()

    def __init__(self, name: str, single: str, switches: bool = True):
        super().__init__()
        self.switches = switches
        self._filling = False
        self.entries: list = []
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 0, 8, 0)
        column.setSpacing(4)
        self.head = QWidget()
        self.bar = QHBoxLayout(self.head)
        self.bar.setContentsMargins(0, 0, 0, 0)
        self.bar.setSpacing(2)
        column.addWidget(self.head)
        # the first step while there is nothing yet
        self.empty = QPushButton(icons.icon("plus", "signal"), f" Add {single}")
        self.empty.setAutoDefault(False)
        column.addWidget(self.empty, 0, Qt.AlignmentFlag.AlignLeft)
        self.list = QListWidget()
        self.list.setObjectName("entries")
        self.list.setAccessibleName(name)
        self.list.setItemDelegate(_EntryDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.currentRowChanged.connect(self._row_chosen)
        self.list.model().rowsMoved.connect(self._moved)
        self.list.installEventFilter(self)
        self.list.viewport().installEventFilter(self)
        column.addWidget(self.list)
        # how an entry is shown: its name, a quiet word, a sign and whether it is broken
        self.look = lambda entry: (str(entry), "", None, False)
        self.is_on = lambda entry: entry.on
        self.switched = lambda entry, on: entry

    def add_button(self, icon_name: str, tip: str, slot) -> QToolButton:
        button = small_button(icon_name, tip, lambda _=False: slot())
        self.bar.addWidget(button)
        return button

    def set_entries(self, entries, current: int = 0):
        self.entries = list(entries)
        self._fill(current)

    def _fill(self, current: int):
        self._filling = True
        self.list.clear()
        for at, entry in enumerate(self.entries):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, at)
            self.list.addItem(item)
            self._show(item, entry)
        self._filling = False
        self._fit()
        row = max(0, min(current, len(self.entries) - 1))
        self.list.setCurrentRow(row if self.entries else -1)
        if not self.entries:
            self.chosen.emit(-1)

    def _fit(self):
        """High enough for its rows, within a limit."""
        rows = max(1, min(7, len(self.entries)))
        self.list.setFixedHeight(rows * _EntryDelegate.HEIGHT + 2)
        self.head.setVisible(bool(self.entries))
        self.list.setVisible(bool(self.entries))
        self.empty.setVisible(not self.entries)

    def _show(self, item, entry):
        name, note, sign, bad = self.look(entry)
        item.setText(name)
        item.setData(ROLE_NOTE, note)
        item.setData(ROLE_ICON, sign)
        item.setData(ROLE_BAD, bad)
        if self.switches:
            on = self.is_on(entry)
            item.setData(
                Qt.ItemDataRole.CheckStateRole,
                Qt.CheckState.Checked if on else Qt.CheckState.Unchecked,
            )

    # the chosen one

    def row(self) -> int:
        return self.list.currentRow()

    def current(self):
        row = self.row()
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def _row_chosen(self, row: int):
        if not self._filling:
            self.chosen.emit(row)

    def replace(self, entry):
        """The fields below the list changed the chosen entry."""
        row = self.row()
        if 0 <= row < len(self.entries) and self.entries[row] != entry:
            self.entries[row] = entry
            self._show(self.list.item(row), entry)
            self.changed.emit()

    def add(self, entry):
        at = self.row() + 1 if self.entries else 0
        self.entries.insert(at, entry)
        self._fill(at)
        self.changed.emit()

    def remove(self):
        row = self.row()
        if 0 <= row < len(self.entries):
            del self.entries[row]
            self._fill(row)
            self.changed.emit()

    def move(self, step: int):
        row = self.row()
        target = row + step
        if 0 <= row < len(self.entries) and 0 <= target < len(self.entries):
            self.entries.insert(target, self.entries.pop(row))
            self._fill(target)
            self.changed.emit()

    def toggle(self, row: int):
        if self.switches and 0 <= row < len(self.entries):
            entry = self.switched(self.entries[row], not self.is_on(self.entries[row]))
            self.entries[row] = entry
            self._show(self.list.item(row), entry)
            self.changed.emit()
            if row == self.row():
                self.chosen.emit(row)

    def _moved(self, *_):
        """Dragged with the mouse. The rows still know which entry they had."""
        order = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        if sorted(order) == list(range(len(self.entries))):
            self.entries = [self.entries[at] for at in order]
            for at in range(self.list.count()):
                self.list.item(at).setData(Qt.ItemDataRole.UserRole, at)
            self.changed.emit()

    def eventFilter(self, watched, event):
        if watched is self.list.viewport() and event.type() == QEvent.Type.MouseButtonPress:
            point = event.position().toPoint()
            item = self.list.itemAt(point)
            if item is not None and self.switches and event.button() == Qt.MouseButton.LeftButton:
                area = _EntryDelegate.switch_area(self.list.visualItemRect(item))
                if area.adjusted(-6, -8, 6, 8).contains(point):
                    self.toggle(self.list.row(item))
                    return True
        if watched is self.list and isinstance(event, QKeyEvent):
            if event.type() == QEvent.Type.KeyPress and self._key(event):
                return True
        return super().eventFilter(watched, event)

    def _key(self, event) -> bool:
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
            if step is not None:
                self.move(step)
                return True
        elif event.key() == Qt.Key.Key_Space:
            self.toggle(self.row())
            return True
        elif event.key() == Qt.Key.Key_Delete:
            self.remove()
            return True
        return False


class TryField(QLineEdit):
    """A line to try something with. The sign at its right says whether it fits."""

    def __init__(self, placeholder: str):
        super().__init__()
        self.setObjectName("path")
        self.setPlaceholderText(placeholder)
        self.setAccessibleName("Try")
        self._sign = self.addAction(icons.icon("flag", "off"), self.ActionPosition.TrailingPosition)
        self._sign.setVisible(False)

    def show_result(self, fits: bool | None, tone: str = "warn", tip: str = ""):
        """None hides the sign."""
        self._sign.setVisible(fits is not None)
        self._sign.setIcon(icons.icon("flag" if fits else "ring", tone if fits else "dim"))
        self._sign.setToolTip(tip)


def beside(field: QWidget, button: QWidget) -> QHBoxLayout:
    """A field with something at its right that belongs to it."""
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(field, 1)
    row.addWidget(button)
    return row


def problem_label() -> QLabel:
    label = QLabel()
    label.setObjectName("warnNote")
    label.setWordWrap(True)
    label.hide()
    return label
