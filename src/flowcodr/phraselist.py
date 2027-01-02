"""A list of words and phrases with a field that adds one. Each row is one entry, whatever is in
it, and says at its right what else it stands for."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildsetup import small_button
from .entries import ROLE_BAD, ROLE_NOTE, beside
from .theme import C

# another program or a menu is in front for a moment
KEEPS_TYPING = (
    Qt.FocusReason.ActiveWindowFocusReason,
    Qt.FocusReason.PopupFocusReason,
    Qt.FocusReason.MenuBarFocusReason,
)


class _PhraseDelegate(QStyledItemDelegate):
    HEIGHT, CROSS = 30, 26

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(self.HEIGHT)
        return size

    @classmethod
    def cross(cls, rect: QRect) -> QRect:
        """Where a click removes the row."""
        return QRect(rect.right() - cls.CROSS, rect.top(), cls.CROSS, rect.height())

    def createEditor(self, parent, option, index):  # noqa: N802
        editor = QLineEdit(parent)
        editor.setObjectName("cell")
        return editor

    def updateEditorGeometry(self, editor, option, index):  # noqa: N802
        editor.setGeometry(option.rect.adjusted(4, 3, -self.CROSS - 4, -3))

    def paint(self, painter, option, index):
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        over = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        if chosen or over:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT if chosen else C.ROW))
        left, right = rect.left() + 10, self.cross(rect).left() - 4
        if chosen or over:
            sign = QRect(0, 0, 12, 12)
            sign.moveCenter(self.cross(rect).center())
            icons.icon("x", "dim").paint(painter, sign)
        painter.setFont(option.font)
        metrics = QFontMetrics(option.font)
        text = index.data() or ""
        if index.data(ROLE_BAD):
            icons.icon("alert", "error").paint(painter, QRect(left, rect.center().y() - 7, 15, 15))
            left += 24
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        name = metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, right - left)
        painter.drawText(QRect(left, rect.top(), right - left, rect.height()), middle, name)
        left += metrics.horizontalAdvance(name) + 20
        if right - left > 60:
            painter.setPen(QColor(C.DIM))
            note = metrics.elidedText(
                index.data(ROLE_NOTE) or "", Qt.TextElideMode.ElideRight, right - left
            )
            place = QRect(left, rect.top(), right - left, rect.height())
            painter.drawText(place, middle | Qt.AlignmentFlag.AlignRight, note)
        painter.restore()


class PhraseList(QWidget):
    # one was added, changed or removed by the user
    edited = Signal()
    # the one that was removed
    removed = Signal(str)

    def __init__(self, name: str, adds: str):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.field = QLineEdit()
        self.field.setPlaceholderText(adds)
        self.field.setAccessibleName(adds)
        self.field.textChanged.connect(self._typed)
        self.add_button = small_button("plus", "Add (Enter)", lambda _=False: self.add_typed())
        self.add_button.setEnabled(False)
        column.addLayout(beside(self.field, self.add_button))
        self.list = QListWidget()
        self.list.setObjectName("entries")
        self.list.setAccessibleName(name)
        self.list.setItemDelegate(_PhraseDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        triggers = QAbstractItemView.EditTrigger
        self.list.setEditTriggers(triggers.DoubleClicked | triggers.EditKeyPressed)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.itemChanged.connect(self._changed)
        self.field.installEventFilter(self)
        self.list.installEventFilter(self)
        self.list.viewport().installEventFilter(self)
        column.addWidget(self.list)
        # what an entry stands for besides itself, and whether it cannot be used
        self.note_of = lambda text: ("", False)
        self._filling = False
        self._fit()

    def phrases(self) -> tuple[str, ...]:
        found = (self.list.item(i).text().strip() for i in range(self.list.count()))
        return tuple(dict.fromkeys(text for text in found if text))

    def set_phrases(self, phrases):
        self._filling = True
        self.list.clear()
        for text in phrases:
            self._append(text)
        self._filling = False
        self.field.clear()
        self._fit()

    def _append(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self._note(item)
        self.list.addItem(item)
        return item

    def _note(self, item: QListWidgetItem):
        note, bad = self.note_of(item.text())
        item.setData(ROLE_NOTE, note)
        item.setData(ROLE_BAD, bad)
        item.setToolTip(note if len(note) > 24 else "")

    def renew(self):
        """The notes depend on other settings of the list."""
        self._filling = True
        for at in range(self.list.count()):
            self._note(self.list.item(at))
        self._filling = False

    def _fit(self):
        rows = min(8, self.list.count())
        self.list.setFixedHeight(rows * _PhraseDelegate.HEIGHT + 2)
        self.list.setVisible(rows > 0)

    # adding

    def _typed(self, text: str):
        self.add_button.setEnabled(bool(text.strip()))
        if "\n" in text:
            # several lines were pasted
            self.add_typed()

    def add_typed(self):
        text = self.field.text()
        self.field.clear()
        self.add(text.splitlines())

    def add(self, lines):
        known = {text.casefold(): at for at, text in enumerate(self.phrases())}
        fresh = []
        for line in lines:
            line = line.strip()
            if line and line.casefold() not in known:
                known[line.casefold()] = self.list.count() + len(fresh)
                fresh.append(line)
            elif line:
                self.list.setCurrentRow(known[line.casefold()])
        if not fresh:
            return
        self._filling = True
        for line in fresh:
            item = self._append(line)
        self._filling = False
        self._fit()
        self.list.setCurrentItem(item)
        self.list.scrollToItem(item)
        self.edited.emit()

    # changing

    def _changed(self, item: QListWidgetItem):
        if self._filling:
            return
        text = item.text().strip()
        others = {
            self.list.item(i).text().strip().casefold()
            for i in range(self.list.count())
            if self.list.item(i) is not item
        }
        if not text or text.casefold() in others:
            self._take(self.list.row(item))
        else:
            self._filling = True
            item.setText(text)
            self._note(item)
            self._filling = False
        self.edited.emit()

    def _take(self, row: int):
        self._filling = True
        self.list.takeItem(row)
        self._filling = False
        self._fit()

    def remove(self, row: int):
        if 0 <= row < self.list.count():
            text = self.list.item(row).text()
            self._take(row)
            self.edited.emit()
            self.removed.emit(text)

    def _menu(self, point: QPoint):
        item = self.list.itemAt(point)
        if item is None:
            return
        menu = QMenu(self)
        menu.addAction(icons.icon("edit"), "Edit\tF2", lambda: self.list.editItem(item))
        menu.addAction(
            icons.icon("copy"), "Copy", lambda: QApplication.clipboard().setText(item.text())
        )
        menu.addSeparator()
        menu.addAction(
            icons.icon("trash", "error"), "Remove\tDel", lambda: self.remove(self.list.row(item))
        )
        menu.exec(self.list.viewport().mapToGlobal(point))

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.field and kind == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                # the key never closes the window, not even with an empty field
                self.add_typed()
                return True
        elif watched is self.field and kind == QEvent.Type.FocusOut:
            # what was typed is not lost when somebody goes on without Enter
            if event.reason() not in KEEPS_TYPING:
                self.add_typed()
        elif watched is self.list and kind == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Delete:
                self.remove(self.list.currentRow())
                return True
        elif watched is self.list.viewport() and kind == QEvent.Type.MouseButtonRelease:
            point = event.position().toPoint()
            item = self.list.itemAt(point)
            if item is not None and event.button() == Qt.MouseButton.LeftButton:
                if _PhraseDelegate.cross(self.list.visualItemRect(item)).contains(point):
                    self.remove(self.list.row(item))
                    return True
        return super().eventFilter(watched, event)
