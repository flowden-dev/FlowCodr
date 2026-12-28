"""Small windows over the code. The ones in here write and list review comments."""

from __future__ import annotations

import html
from pathlib import PurePosixPath

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .feedback import Remark
from .theme import MONO_FAMILY, UI_FAMILY, C

GAP = 6
# a popup below the name may get this low before it moves above it
ENOUGH = 300


def tool_button(icon_name: str, tip: str, slot=None, tone: str = "dim") -> QToolButton:
    button = QToolButton()
    button.setObjectName("ghost")
    button.setIcon(icons.icon(icon_name, tone))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(" (")[0])
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if slot:
        button.clicked.connect(slot)
    return button


class Panel(QWidget):
    """A frameless window with round corners."""

    def __init__(self, parent, kind=Qt.WindowType.Popup):
        super().__init__(
            parent,
            kind | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame()
        self.frame.setObjectName("popup")
        outer.addWidget(self.frame)

    def place(self, area: QRect, size: QSize, indent: int = 0):
        """Next to an area on screen without covering it: below if there is room, else above."""
        owner = self.parentWidget().window() if self.parentWidget() else None
        room = owner.frameGeometry() if owner else area
        screen = QGuiApplication.screenAt(area.center()) or QGuiApplication.primaryScreen()
        if screen:
            room = room.intersected(screen.availableGeometry()) if owner else screen.geometry()
        room = room.adjusted(8, 8, -8, -8)
        width, height = min(size.width(), room.width()), size.height()
        below, above = room.bottom() - area.bottom() - GAP, area.top() - GAP - room.top()
        if below >= min(height, ENOUGH) or below >= above:
            height = min(height, max(140, below))
            top = min(area.bottom() + GAP, room.bottom() - height)
        else:
            height = min(height, max(140, above))
            top = max(room.top(), area.top() - GAP - height)
        left = max(room.left(), min(area.left() - indent, room.right() - width))
        self.setGeometry(QRect(QPoint(left, top), QSize(width, height)))


class RemarkPopup(Panel):
    """Writes or changes a comment on some lines. Clicking elsewhere keeps the text."""

    saved = Signal(str)
    deleted = Signal()

    def __init__(self, parent, title: str, text: str = ""):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._original = text
        self._done = False
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 9, 9, 9)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(icons.pixmap("comment", "amber", 16, self.devicePixelRatioF()))
        label = QLabel(title)
        label.setObjectName("hoverPlace")
        label.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(icon)
        head.addWidget(label, 1)
        self.delete_button = tool_button("trash", "Delete the comment", self._delete)
        self.delete_button.setVisible(bool(text))
        self.close_button = tool_button("x", "Cancel (Esc)", self.cancel)
        head.addWidget(self.delete_button)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        self.editor = QPlainTextEdit(text)
        self.editor.setObjectName("commitEditor")
        self.editor.setPlaceholderText("Ask a question or say what to change")
        self.editor.installEventFilter(self)
        layout.addWidget(self.editor, 1)
        foot = QHBoxLayout()
        foot.addStretch()
        self.save_button = QPushButton(icons.icon("check", "signal"), " Save")
        self.save_button.setObjectName("batch")
        self.save_button.setToolTip("Save the comment (Ctrl+Enter)")
        self.save_button.clicked.connect(self.close)
        foot.addWidget(self.save_button)
        layout.addLayout(foot)
        self.editor.moveCursor(self.editor.textCursor().MoveOperation.End)

    def open_at(self, area: QRect):
        self.place(area, QSize(460, 168), 0)
        self.show()
        self.editor.setFocus()

    def cancel(self):
        self._done = True
        self.close()

    def _delete(self):
        self._done = True
        self.deleted.emit()
        self.close()

    def closeEvent(self, event):
        if not self._done:
            self._done = True
            text = self.editor.toPlainText().strip()
            if text and text != self._original:
                self.saved.emit(text)
            elif not text and self._original:
                self.deleted.emit()
        super().closeEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.cancel()
                return True
            enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            if enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.close()
                return True
        return super().eventFilter(watched, event)


class RemarkRow(QFrame):
    picked = Signal()
    deleted = Signal()

    def __init__(self, remark: Remark):
        super().__init__()
        self.setObjectName("remarkRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 6, 8)
        row.setSpacing(9)
        icon = QLabel()
        icon.setPixmap(icons.pixmap("comment", "amber", 14, self.devicePixelRatioF()))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        name = PurePosixPath(remark.path).name
        text = html.escape(remark.text).replace("\n", "<br>")
        label = QLabel(
            f"<span style=\"font-family:'{MONO_FAMILY}'; font-size:8.5pt; color:{C.DIM}\">"
            f"{html.escape(name)}, {remark.where}</span>"
            f"<div style=\"font-family:'{UI_FAMILY}'\">{text}</div>"
        )
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setToolTip(remark.path)
        row.addWidget(label, 1)
        row.addWidget(
            tool_button("trash", "Delete the comment", self.deleted.emit),
            0,
            Qt.AlignmentFlag.AlignTop,
        )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit()


class RemarksPopup(Panel):
    """All comments of a patch."""

    picked = Signal(int)
    deleted = Signal(int)
    copy_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent, remarks: list[Remark]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        head = QWidget()
        head.setObjectName("popupHead")
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 7, 7, 7)
        title = QLabel(f"<b>Comments</b>&nbsp;&nbsp;{len(remarks)}")
        title.setObjectName("popupTitle")
        row.addWidget(title, 1)
        self.clear_button = tool_button("trash", "Delete all comments", self._clear)
        self.copy_button = QPushButton(icons.icon("copy", "signal"), " Copy all")
        self.copy_button.setObjectName("batch")
        self.copy_button.setToolTip("Copy all comments as one message (Ctrl+Shift+M)")
        self.copy_button.clicked.connect(self._copy)
        row.addWidget(self.clear_button)
        row.addWidget(self.copy_button)
        layout.addWidget(head)
        self.rows = []
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for index, remark in enumerate(remarks):
            entry = RemarkRow(remark)
            entry.picked.connect(lambda i=index: self._emit(self.picked, i))
            entry.deleted.connect(lambda i=index: self._emit(self.deleted, i))
            self.rows.append(entry)
            column.addWidget(entry)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        self._body = body

    def _emit(self, signal, index: int):
        self.close()
        signal.emit(index)

    def _copy(self):
        self.close()
        self.copy_requested.emit()

    def _clear(self):
        self.close()
        self.clear_requested.emit()

    def open_at(self, area: QRect):
        width = 430
        height = sum(max(52, r.layout().heightForWidth(width - 20)) for r in self.rows) + 54
        self.place(area, QSize(width, min(height, 420)), width - area.width())
        self.show()
