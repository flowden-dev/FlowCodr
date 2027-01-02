"""Small windows at the edge of the screen that say what happened, and go away by themselves."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from . import icons
from .theme import C, project_shade

WIDTH, MARGIN, GAP = 364, 16, 8
# the soft edge around a window that floats
SHADOW = 10
# as many at once. The others wait for a place
MOST = 4
FADE = 160
# milliseconds that are left at least after the mouse was over it
AFTER_MOUSE = 1500


@dataclass(frozen=True)
class Message:
    title: str
    text: str
    # the last line: what it is about, with its color
    place: str = ""
    color: str = ""
    note: str = ""
    icon: str = "info"
    tone: str = "signal"
    person: str = ""
    picture: QPixmap | None = None
    # the word of a button that does something at once
    action: str = ""


class Toast(QWidget):
    clicked = Signal()
    acted = Signal()
    # the message itself
    gone = Signal(object)

    def __init__(self, message: Message, milliseconds: int = 0):
        super().__init__(None)
        self.message = message
        self._over = ""
        self._leaving = False
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # the program does not go on only because of a message, and does not end with it either
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{message.title}: {message.text}")
        self.setFixedSize(self.sizeHint())
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.leave)
        self._span = milliseconds
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _fonts(self) -> tuple[QFont, QFont, QFont]:
        bold, plain, small = QFont(self.font()), QFont(self.font()), QFont(self.font())
        bold.setPixelSize(13)
        bold.setWeight(QFont.Weight.DemiBold)
        plain.setPixelSize(13)
        small.setPixelSize(12)
        return bold, plain, small

    def sizeHint(self) -> QSize:
        _, plain, small = self._fonts()
        lines = 2 if self._needs_two(plain) else 1
        height = 14 + 20 + 4 + lines * QFontMetrics(plain).height()
        if self.message.place or self.message.note or self.message.action:
            height += 8 + max(20, QFontMetrics(small).height())
        return QSize(WIDTH + 2 * SHADOW, height + 14 + 2 * SHADOW)

    def _card(self) -> QRect:
        return self.rect().adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)

    def _text_width(self) -> int:
        return WIDTH - 14 - 36 - 12 - 14

    def _needs_two(self, font: QFont) -> bool:
        return QFontMetrics(font).horizontalAdvance(self.message.text) > self._text_width()

    def _close_area(self) -> QRect:
        card = self._card()
        return QRect(card.right() - 29, card.top() + 9, 22, 22)

    def _action_area(self) -> QRect:
        if not self.message.action:
            return QRect()
        card, (_, _, small) = self._card(), self._fonts()
        wide = QFontMetrics(small).horizontalAdvance(self.message.action) + 20
        return QRect(card.right() - 12 - wide, card.bottom() - 12 - 22, wide, 22)

    # life

    def appear(self):
        self.setWindowOpacity(0.0)
        self.show()
        self._fade.stop()
        self._fade.setEndValue(1.0)
        self._fade.start()
        if self._span:
            self._timer.start(self._span)

    def leave(self):
        if self._leaving:
            return
        self._leaving = True
        self._timer.stop()
        self._fade.stop()
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._end)
        self._fade.start()

    def _end(self):
        self.hide()
        self.gone.emit(self)
        self.deleteLater()

    # mouse

    def enterEvent(self, event):
        self._timer.stop()
        self.update()

    def leaveEvent(self, event):
        self._over = ""
        self.update()
        if self._span and not self._leaving:
            self._timer.start(max(AFTER_MOUSE, self._span // 3))

    def _at(self, point: QPoint) -> str:
        if self._close_area().contains(point):
            return "close"
        return "action" if self._action_area().contains(point) else ""

    def mouseMoveEvent(self, event):
        over = self._at(event.position().toPoint())
        if over != self._over:
            self._over = over
            self.update()

    def mouseReleaseEvent(self, event):
        point = event.position().toPoint()
        if self._leaving or not self._card().contains(point):
            return
        what = self._at(point)
        # the middle and the right button only put it away
        if what == "close" or event.button() != Qt.MouseButton.LeftButton:
            pass
        elif what == "action":
            self.acted.emit()
        else:
            self.clicked.emit()
        self.leave()

    # looks

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card, message = self._card(), self.message
        painter.setPen(Qt.PenStyle.NoPen)
        for step in range(SHADOW, 0, -2):
            painter.setBrush(QColor(0, 0, 0, 5 + (SHADOW - step)))
            painter.drawRoundedRect(card.adjusted(-step, -step + 2, step, step), 8 + step, 8 + step)
        painter.setBrush(QColor(C.RAISED))
        painter.setPen(QPen(QColor(C.LINE_STRONG), 1))
        painter.drawRoundedRect(QRectF(card).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        bold, plain, small = self._fonts()
        sign = QRectF(card.left() + 14, card.top() + 14, 36, 36)
        if message.person:
            from .commitview import paint_person

            painter.setFont(bold)
            paint_person(painter, sign, message.person, message.picture)
        else:
            fill = QColor(icons.tone_color(message.tone))
            fill.setAlpha(34)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(sign)
            place = sign.toRect().adjusted(9, 9, -9, -9)
            icons.icon(message.icon, message.tone).paint(painter, place)
        left, right = int(sign.right()) + 12, card.right() - 14
        middle = Qt.AlignmentFlag.AlignVCenter
        top = QRect(left, card.top() + 12, right - left, 20)
        room = top.width() - (26 if self.underMouse() else 0)
        painter.setFont(bold)
        painter.setPen(QColor(C.TEXT))
        cut = Qt.TextElideMode.ElideRight
        painter.drawText(top, middle, QFontMetrics(bold).elidedText(message.title, cut, room))
        painter.setFont(plain)
        painter.setPen(QColor(C.DIM))
        metrics = QFontMetrics(plain)
        lines = self._lines(metrics, right - left)
        for at, line in enumerate(lines):
            y = top.bottom() + 3 + at * metrics.height()
            painter.drawText(QRect(left, y, right - left, metrics.height()), middle, line)
        self._paint_last_line(painter, small, left, card)
        if self.underMouse():
            area = self._close_area()
            if self._over == "close":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(C.HOVER))
                painter.drawRoundedRect(area, 4, 4)
            tone = "text" if self._over == "close" else "dim"
            icons.icon("x", tone).paint(painter, area.adjusted(4, 4, -4, -4))

    def _lines(self, metrics: QFontMetrics, room: int) -> list[str]:
        """The text on one or two lines, without cutting a word in the first one."""
        words, first = self.message.text.split(" "), ""
        while words and metrics.horizontalAdvance(f"{first} {words[0]}".strip()) <= room:
            first = f"{first} {words.pop(0)}".strip()
        if not first and words:
            # one word alone is too long
            return [metrics.elidedText(self.message.text, Qt.TextElideMode.ElideMiddle, room)]
        rest = metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, room)
        return [first, rest] if rest else [first]

    def _paint_last_line(self, painter: QPainter, font: QFont, left: int, card: QRect):
        message, metrics = self.message, QFontMetrics(font)
        painter.setFont(font)
        line = QRect(left, card.bottom() - 12 - 22, card.right() - 14 - left, 22)
        middle = Qt.AlignmentFlag.AlignVCenter
        if message.place:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(project_shade(message.color) if message.color else C.OUTLINE))
            painter.drawEllipse(QRectF(line.left(), line.center().y() - 3, 7, 7))
            line.setLeft(line.left() + 14)
            painter.setPen(QColor(C.TEXT))
            name = metrics.elidedText(message.place, Qt.TextElideMode.ElideMiddle, 170)
            painter.drawText(line, middle, name)
            line.setLeft(line.left() + metrics.horizontalAdvance(name) + 12)
        if message.note:
            painter.setPen(QColor(C.FAINT))
            painter.drawText(line, middle, message.note)
        area = self._action_area()
        if not area.isNull():
            over = self._over == "action"
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.SIGNAL_SOFT_OVER if over else C.SIGNAL_SOFT))
            painter.drawRoundedRect(area, 4, 4)
            painter.setPen(QColor(C.SIGNAL))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, message.action)


class Toasts(QObject):
    """The messages on the screen, the newest at the bottom."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.side = "right"
        self.open: list[Toast] = []
        self._waiting: list[Toast] = []

    def show(self, message: Message, milliseconds: int = 0) -> Toast:
        """`milliseconds` is how long it stays, 0 until somebody closes it."""
        toast = Toast(message, milliseconds)
        toast.gone.connect(self._gone)
        if len(self.open) < MOST:
            self._open(toast)
        else:
            self._waiting.append(toast)
        return toast

    def _open(self, toast: Toast):
        self.open.append(toast)
        self._arrange()
        toast.appear()

    def _gone(self, toast: Toast):
        if toast in self.open:
            self.open.remove(toast)
        if self._waiting and len(self.open) < MOST:
            self._open(self._waiting.pop(0))
        else:
            self._arrange()

    def _arrange(self):
        """Above each other, beginning at the lower edge. The task bar stays free."""
        window = self.parent()
        screen = window.screen() if isinstance(window, QWidget) and window.isVisible() else None
        room = (screen or QApplication.primaryScreen()).availableGeometry()
        y = room.bottom() - MARGIN + SHADOW + 1
        for toast in reversed(self.open):
            y -= toast.height() - SHADOW * 2 + (0 if toast is self.open[-1] else GAP)
            x = room.left() + MARGIN - SHADOW
            if self.side == "right":
                x = room.right() - MARGIN - toast.width() + SHADOW + 1
            toast.move(x, y - 2 * SHADOW)

    def clear(self):
        self._waiting.clear()
        for toast in list(self.open):
            toast.hide()
            toast.deleteLater()
        self.open.clear()
