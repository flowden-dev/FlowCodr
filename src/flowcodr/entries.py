"""A short list of things the user set up, such as rules: each one can be switched off, moved,
copied and removed, and the chosen one is changed in the fields below it."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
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

from . import exchange, icons
from .buildsetup import small_button
from .exchange import WORDS
from .theme import C

ROLE_NOTE = Qt.ItemDataRole.UserRole + 1
ROLE_ICON = Qt.ItemDataRole.UserRole + 2
ROLE_BAD = Qt.ItemDataRole.UserRole + 3


def fields(first: int = 100) -> QGridLayout:
    """Names at the left, their fields in one column, a small button at the right."""
    grid = QGridLayout()
    grid.setContentsMargins(8, 0, 8, 4)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    grid.setColumnMinimumWidth(0, first)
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
        self.changed.connect(lambda: self._edited())
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 0, 8, 0)
        column.setSpacing(4)
        self.head = QWidget()
        self.bar = QHBoxLayout(self.head)
        self.bar.setContentsMargins(0, 0, 0, 0)
        self.bar.setSpacing(2)
        column.addWidget(self.head)
        # the first step while there is nothing yet
        self.start = QWidget()
        row = QHBoxLayout(self.start)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.empty = self._first("plus", f"Add {single}")
        row.addStretch()
        column.addWidget(self.start)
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
        # what just happened to the whole list, and the way back
        self.result = QWidget()
        row = QHBoxLayout(self.result)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(4)
        self.result_text = QLabel()
        self.result_text.setObjectName("dim")
        self.result_text.setTextFormat(Qt.TextFormat.PlainText)
        self.undo_button = QPushButton(icons.icon("undo"), " Undo")
        self.undo_button.setObjectName("batch")
        self.undo_button.setAutoDefault(False)
        self.undo_button.clicked.connect(self.undo)
        row.addWidget(self.result_text)
        row.addWidget(self.undo_button)
        row.addStretch()
        self.result.hide()
        column.addWidget(self.result)
        self._back = None
        # how an entry is shown: its name, a quiet word, a sign and whether it is broken
        self.look = lambda entry: (str(entry), "", None, False)
        self.is_on = lambda entry: entry.on
        self.switched = lambda entry, on: entry

    def _first(self, icon_name: str, text: str) -> QPushButton:
        """A button that is only there while the list is empty."""
        button = QPushButton(icons.icon(icon_name, "signal"), f" {text}")
        button.setAutoDefault(False)
        layout = self.start.layout()
        layout.insertWidget(layout.count() - 1 if layout.count() else 0, button)
        return button

    def add_exchange(self, kind: str, places):
        """Buttons to read and write the list as a file. `places` gives the projects and
        repositories of this computer."""
        self._kind, self._places = kind, places
        self.import_button = self.add_button("file-plus", "Import", self._import)
        self.export_button = self.add_button("save", "Export", self._export)
        self._first("file-plus", "Import").clicked.connect(lambda: self._import())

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
        self.start.setVisible(not self.entries)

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

    def _edited(self):
        """What was said is about the list from before."""
        self.say("")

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

    def renew(self):
        """Show the chosen entry again, because something outside of it is another one now."""
        row = self.row()
        if 0 <= row < len(self.entries):
            self._show(self.list.item(row), self.entries[row])

    def add(self, entry):
        at = self.row() + 1 if self.entries else 0
        self.entries.insert(at, entry)
        self._fill(at)
        self.changed.emit()

    def remove(self):
        row = self.row()
        if 0 <= row < len(self.entries):
            before, name = tuple(self.entries), self.look(self.entries[row])[0]
            del self.entries[row]
            self._fill(row)
            self.changed.emit()
            self.say(f"{name} removed", lambda: self.put_back(before))

    # the whole list

    def say(self, text: str, back=None):
        """What happened, until the list changes again. `back` is for Undo."""
        self._back = back
        self.result_text.setText(text)
        self.undo_button.setVisible(back is not None)
        self.result.setVisible(bool(text))

    def undo(self):
        back, self._back = self._back, None
        if back is not None:
            self.say("")
            back()

    def put_back(self, entries: tuple):
        self.set_entries(entries, self.row())
        self.changed.emit()

    def _import(self):
        kinds = "Lists (*.json *.txt);;All files (*)" if self._kind == WORDS else "Rules (*.json)"
        path, _ = QFileDialog.getOpenFileName(self, "Import", "", kinds)
        if path:
            self.read(Path(path))

    def read(self, path: Path):
        try:
            fresh, lost = exchange.load(path, self._kind, self._places())
        except exchange.Unreadable as exc:
            self.say(str(exc))
            return
        before = tuple(self.entries)
        result = exchange.merged(before, fresh)
        if result.entries == before:
            self.say(result.words())
            return
        names = [entry.name for entry in fresh]
        first = next((i for i, e in enumerate(result.entries) if e.name in names), 0)
        self.set_entries(result.entries, first)
        self.changed.emit()
        self.say(result.words(lost), lambda: self.put_back(before))

    def _export(self):
        name = exchange.NAMES[self._kind].replace(" ", "-")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export", str(Path.home() / f"flowcodr-{name}.json"), "FlowCodr (*.json)"
        )
        if path:
            self.write(Path(path))

    def write(self, path: Path):
        try:
            exchange.save(path, self._kind, self.entries, self._places())
        except OSError as exc:
            self.say(f"Not saved: {exc.strerror or exc}")
            return
        count = len(exchange.complete(self._kind, self.entries))
        self.say(f"{count} saved in {path.name}")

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


class Fold(QWidget):
    """A part of a page that is closed until somebody needs it. The whole line opens it."""

    def __init__(self, name: str):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(4)
        line = QHBoxLayout()
        line.setContentsMargins(8, 0, 8, 0)
        self.button = QPushButton(name)
        self.button.setObjectName("fold")
        self.button.setAutoDefault(False)
        self.button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(lambda: self.open(self.content.isHidden()))
        line.addWidget(self.button)
        column.addLayout(line)
        self.content = QWidget()
        self.inside = QVBoxLayout(self.content)
        self.inside.setContentsMargins(0, 0, 0, 0)
        self.inside.setSpacing(4)
        column.addWidget(self.content)
        self.open(False)

    def open(self, wanted: bool):
        self.content.setVisible(wanted)
        self.button.setIcon(icons.icon("chevron-down" if wanted else "chevron-right"))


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
