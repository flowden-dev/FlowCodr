"""The bar above a list and its pages: the actions at the left, the numbers at the right."""

from __future__ import annotations

import time
from datetime import date, timedelta

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .days import full_date
from .hints import hint
from .theme import C

HEIGHT = 60
DAYS = 14
# a click this soon after the button changed was meant for what it did before
SETTLE = 0.6


class BarButton(QAbstractButton):
    """An icon with its name below it. The main one is filled. While its work runs it can be the
    button that stops it, so the mouse is there already."""

    def __init__(self, icon: str, text: str, slot=None, tip="", main: bool = False, stop=None):
        super().__init__()
        self.symbol, self.main = icon, main
        self.working = self.stops = False
        self._slot, self._stop, self._changed = slot, stop, 0.0
        self.frame = 0
        self.count = 0
        self.menu = None
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        hint(self, tip or text)
        self.clicked.connect(self._clicked)
        self.toggled.connect(self.update)

    def _clicked(self, *_):
        if self.stops:
            # the second half of a double click must not end what the first one began
            if time.monotonic() - self._changed > SETTLE:
                self._stop()
        elif self._slot is not None:
            self._slot()

    def offer_stop(self, stops: bool):
        """Turn into the button that stops the work, or back again."""
        if stops != self.stops:
            self.stops, self._changed = stops, time.monotonic()
            self.updateGeometry()
            self.update()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        font.setBold(self.main)
        return font

    def set_menu(self, menu):
        """A click opens the menu below the button."""
        self.menu = menu
        self.clicked.connect(lambda *_: menu.popup(self.mapToGlobal(QPoint(0, self.height()))))

    def say(self, text: str, count: int = 0, tone: str = ""):
        self.count, self.tone = count, tone
        if text != self.text():
            self.setText(text)
            self.updateGeometry()
        self.update()

    def turn(self, frame: int):
        self.frame = frame
        self.update()

    def set_working(self, working: bool):
        if working != self.working:
            self.working = working
            self.update()

    def sizeHint(self):
        wide = QFontMetrics(self._font()).horizontalAdvance(self.text()) + 18
        return QSize(max(74 if self.main else 58, wide), HEIGHT - 12)

    minimumSizeHint = sizeHint

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        on, over = self.isEnabled(), self.underMouse() and self.isEnabled()
        painter.setPen(Qt.PenStyle.NoPen)
        ink, tone = C.DIM, "dim"
        if self.stops and on:
            fill = C.ROW if self.isDown() else C.HOVER if over or self.main else None
            ink = C.TEXT
        elif self.main and on:
            down = self.isDown()
            fill = C.SIGNAL_DOWN if down else C.SIGNAL_OVER if over else C.SIGNAL
            ink, tone = C.ON_SIGNAL, "void"
        elif self.main:
            fill = C.BLOCKED
            ink, tone = C.ON_BLOCKED, "faint"
            if self.working:
                ink = C.SIGNAL
        elif not on:
            fill, ink, tone = None, C.LINE_STRONG, "off"
        elif self.isDown():
            fill, ink, tone = C.ROW, C.TEXT, "text"
        else:
            fill = C.HOVER if over else None
            ink, tone = (C.TEXT, "text") if over else (C.DIM, "dim")
        if on and self.count and not self.main and not self.stops:
            ink, tone = C.SIGNAL, "signal"
        if on and self.tone and not self.main:
            tone = self.tone
        if fill is not None:
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(area, 4, 4)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(C.TEXT if self.main and not self.stops else C.SIGNAL))
            painter.drawRoundedRect(area, 4, 4)
        font = self._font()
        painter.setFont(font)
        number = f"{self.count:,}" if self.count and not self.stops else ""
        gap = QFontMetrics(font).horizontalAdvance(number) + 5 if number else 0
        left = int((self.width() - 20 - gap) / 2)
        place = QRect(left, 7, 20, 20)
        if self.working:
            scale = self.devicePixelRatioF()
            frames = icons.spinner("signal", 20, scale)
            painter.drawPixmap(place.topLeft(), frames[self.frame % icons.SPINNER_FRAMES])
        if self.stops:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(icons.tone_color("error" if on else "off")))
            size = 7.0 if self.working else 10.0
            middle = QRectF(place).center()
            painter.drawRoundedRect(
                QRectF(middle.x() - size / 2, middle.y() - size / 2, size, size), 1.5, 1.5
            )
        elif not self.working:
            icons.icon(self.symbol, tone).paint(painter, place)
        painter.setPen(QColor(ink))
        middle = Qt.AlignmentFlag.AlignVCenter
        if number:
            painter.drawText(QRect(place.right() + 6, 7, gap + 4, 20), middle, number)
        painter.drawText(QRect(0, 28, self.width(), 16), Qt.AlignmentFlag.AlignCenter, self.text())

    tone = ""

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.click()
            return
        super().keyPressEvent(event)


class Figure(QAbstractButton):
    """A number with its name. A click shows only what was counted."""

    ICON = 18

    def __init__(self, name: str, tone: str, tip: str, icon: str):
        super().__init__()
        self.name, self.tone, self.symbol = name, tone, icon
        self.number = 0
        self.setCheckable(True)
        self.setEnabled(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip(tip)
        self._name_it()

    def _name_it(self):
        self.setAccessibleName(f"{self.name}: {self.number}")

    def show_number(self, number: int):
        if number != self.number:
            self.number = number
            self._name_it()
            self.updateGeometry()
            self.update()
        self.setEnabled(bool(number) or self.isChecked())

    def _fonts(self) -> tuple[QFont, QFont]:
        small, large = QFont(self.font()), QFont(self.font())
        small.setPointSizeF(8.5)
        large.setPointSizeF(14)
        large.setBold(True)
        return small, large

    def sizeHint(self):
        small, large = self._fonts()
        words = QFontMetrics(small).horizontalAdvance(self.name)
        number = QFontMetrics(large).horizontalAdvance(f"{self.number:,}") + self.ICON + 6
        return QSize(max(70, max(words, number) + 20), HEIGHT - 12)

    minimumSizeHint = sizeHint

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        over = self.underMouse() and self.isEnabled()
        painter.setPen(Qt.PenStyle.NoPen)
        if self.isChecked() or over:
            painter.setBrush(QColor(C.SIGNAL_SOFT if self.isChecked() else C.HOVER))
            painter.drawRoundedRect(area, 4, 4)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(C.SIGNAL))
            painter.drawRoundedRect(area, 4, 4)
        small, large = self._fonts()
        wide = self.rect().adjusted(10, 0, -4, 0)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.setFont(small)
        painter.setPen(QColor(C.DIM if self.number else C.FAINT))
        painter.drawText(QRect(wide.left(), 5, wide.width(), 15), left, self.name)
        place = QRect(wide.left() - 1, 23, self.ICON, self.ICON)
        icons.icon(self.symbol, self.tone if self.number else "off").paint(painter, place)
        painter.setFont(large)
        painter.setPen(QColor(C.TEXT if self.number else C.FAINT))
        area = QRect(place.right() + 7, 20, wide.width(), 24)
        painter.drawText(area, left, f"{self.number:,}")

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.click()
            return
        super().keyPressEvent(event)


class Activity(QWidget):
    """The commits of the last two weeks, a bar for each day. A click leads to the day."""

    picked = Signal(object)
    STEP = 11

    def __init__(self):
        super().__init__()
        self.today = date.today()
        self.counts: tuple[int, ...] = (0,) * DAYS
        # days before this one may have more commits than were read
        self.known_since: date | None = None
        self._over = -1
        self.setMouseTracking(True)
        self.setAccessibleName("Commits of the last two weeks")
        self.setFixedSize(DAYS * self.STEP + 16, HEIGHT - 12)

    def show_days(self, counts, today: date, known_since: date | None = None):
        facts = tuple(counts), today, known_since
        if facts != (self.counts, self.today, self.known_since):
            self.counts, self.today, self.known_since = facts
            self.update()

    def day_at(self, x: int) -> int:
        at = (x - 8) // self.STEP
        return at if 0 <= at < DAYS else -1

    def day(self, at: int) -> date:
        return self.today - timedelta(days=DAYS - 1 - at)

    def words(self, at: int) -> str:
        count, day = self.counts[at], self.day(at)
        more = self.known_since is not None and day <= self.known_since
        noun = "commit" if count == 1 and not more else "commits"
        return f"{count:,}{'+' if more else ''} {noun}, {full_date(day)}"

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        most, base, room = max(1, *self.counts), self.height() - 8, self.height() - 16
        for at, count in enumerate(self.counts):
            left = 8 + at * self.STEP
            tall = max(3.0, room * count / most) if count else 2.0
            tone = C.SIGNAL if at == self._over and count else C.SIGNAL_LINE
            painter.setBrush(QColor(tone if count else C.LINE_STRONG))
            area = QRectF(left + 1, base - tall, self.STEP - 3, tall)
            painter.drawRoundedRect(area, min(1.5, tall / 2), min(1.5, tall / 2))

    def mouseMoveEvent(self, event):
        at = self.day_at(int(event.position().x()))
        if at != self._over:
            self._over = at
            found = at >= 0 and self.counts[at]
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if found else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def leaveEvent(self, event):
        self._over = -1
        self.update()

    def mouseReleaseEvent(self, event):
        at = self.day_at(int(event.position().x()))
        if event.button() == Qt.MouseButton.LeftButton and at >= 0 and self.counts[at]:
            self.picked.emit(self.day(at))

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            at = self.day_at(event.pos().x())
            QToolTip.showText(event.globalPos(), self.words(at) if at >= 0 else "", self)
            return True
        return super().event(event)


class Field(QWidget):
    """A dropdown with its name above it."""

    def __init__(self, name: str, field: QWidget):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(HEIGHT - 12)
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 4, 10, 2)
        column.setSpacing(0)
        self.name = QLabel(name)
        self.name.setObjectName("section")
        column.addWidget(self.name)
        column.addWidget(field)


class Divider(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(17, HEIGHT - 12)

    def paintEvent(self, event):
        QPainter(self).fillRect(QRect(8, 8, 1, self.height() - 16), QColor(C.LINE_STRONG))


class ActionBar(QWidget):
    """Holds groups of parts. A narrow window first loses what matters least."""

    def __init__(self):
        super().__init__()
        self.setObjectName("header")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(HEIGHT + 1)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 7)
        self._row = QHBoxLayout()
        self._row.setSpacing(2)
        outer.addLayout(self._row)
        self._parts: list[QWidget] = []
        self._dividers: list[Divider] = []
        # where the parts at the right begin
        self._middle = 0
        # parts that may go, the first one first, and what the view hid itself
        self.spare: list[QWidget] = []
        # the room at the right edge that stays free as long as the parts have another choice
        self.indent = 0
        self._wanted: dict[QWidget, bool] = {}

    def add(self, *parts: QWidget):
        for part in parts:
            self._row.addWidget(part)
            self._parts.append(part)
            self._wanted[part] = True

    def add_divider(self):
        divider = Divider()
        self._row.addWidget(divider)
        self._parts.append(divider)
        self._dividers.append(divider)

    def add_stretch(self):
        self._row.addStretch(1)
        self._middle = len(self._parts)

    def show_part(self, part: QWidget, shown: bool):
        self._wanted[part] = shown

    def fit(self) -> int:
        """Hide what is not wanted or has no room, and a line without a neighbor. Tells how much
        room is left, less than nothing when even the rest does not fit."""
        shown = {part for part in self._parts if self._wanted.get(part)}

        def wide() -> int:
            widths = [part.sizeHint().width() for part in shown]
            fixed = [part.minimumWidth() for part in shown]
            sizes = [max(pair) for pair in zip(widths, fixed, strict=True)]
            return sum(sizes) + 2 * len(shown) + 17 * len(self._dividers) + 16

        for part in self.spare:
            if wide() <= self.width() - self.indent:
                break
            shown.discard(part)
        actions = self._parts[: self._middle or None]
        for divider in self._dividers:
            at = actions.index(divider)
            last = next(
                (i for i in range(at + 1, len(actions)) if actions[i] in self._dividers), None
            )
            if any(p in shown for p in actions[:at]) and any(p in shown for p in actions[at:last]):
                shown.add(divider)
        for part in self._parts:
            if part.isVisibleTo(self) != (part in shown):
                part.setVisible(part in shown)
        margins = self._row.contentsMargins()
        margins.setRight(max(0, min(self.indent, self.width() - wide())))
        self._row.setContentsMargins(margins)
        return self.width() - self.indent - wide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()
