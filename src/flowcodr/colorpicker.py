"""Chooses any color: with the mouse, as numbers, as a hex code, or from anywhere on the screen."""

from __future__ import annotations

import re

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .theme import C


def parsed(text: str) -> str:
    """`#rrggbb` from what somebody typed or pasted: a hex code with three or six digits, or three
    numbers. Nothing when it is no color."""
    text = text.strip().casefold()
    if match := re.fullmatch(r"#?([0-9a-f]{6})", text):
        return f"#{match[1]}"
    if match := re.fullmatch(r"#?([0-9a-f]{3})", text):
        return "#" + "".join(sign * 2 for sign in match[1])
    numbers = re.fullmatch(r"(?:rgb\()?\s*(\d{1,3})[\s,;]+(\d{1,3})[\s,;]+(\d{1,3})\s*\)?", text)
    if numbers and all(int(part) < 256 for part in numbers.groups()):
        return "#" + "".join(f"{int(part):02x}" for part in numbers.groups())
    return ""


class Field(QWidget):
    """How strong and how bright the color is, from white and black at the edges."""

    changed = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.hue, self.strength, self.light = 0.6, 0.7, 1.0
        self.setFixedSize(276, 168)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Saturation and brightness")

    def show_color(self, hue: float, strength: float, light: float):
        self.hue, self.strength, self.light = hue, strength, light
        self.update()

    def _take(self, strength: float, light: float):
        self.strength, self.light = min(1.0, max(0.0, strength)), min(1.0, max(0.0, light))
        self.update()
        self.changed.emit(self.strength, self.light)

    def _follow(self, event):
        point = event.position()
        self._take(point.x() / (self.width() - 1), 1 - point.y() / (self.height() - 1))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._follow(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._follow(event)

    def keyPressEvent(self, event):
        steps = {
            Qt.Key.Key_Left: (-0.02, 0),
            Qt.Key.Key_Right: (0.02, 0),
            Qt.Key.Key_Up: (0, 0.02),
            Qt.Key.Key_Down: (0, -0.02),
        }
        step = steps.get(event.key())
        if step is None:
            super().keyPressEvent(event)
        else:
            self._take(self.strength + step[0], self.light + step[1])

    def paintEvent(self, event):
        painter, area = QPainter(self), QRectF(self.rect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        across = QLinearGradient(area.topLeft(), area.topRight())
        across.setColorAt(0, QColor("white"))
        across.setColorAt(1, QColor.fromHsvF(self.hue, 1, 1))
        down = QLinearGradient(area.topLeft(), area.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor("black"))
        painter.setPen(Qt.PenStyle.NoPen)
        for fill in (across, down):
            painter.setBrush(fill)
            painter.drawRoundedRect(area, 4, 4)
        spot = QPointF(self.strength * (self.width() - 1), (1 - self.light) * (self.height() - 1))
        painter.setBrush(QColor.fromHsvF(self.hue, self.strength, self.light))
        painter.setPen(QPen(QColor("black"), 3.5))
        painter.drawEllipse(spot, 6, 6)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawEllipse(spot, 6, 6)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(C.SIGNAL), 1))
            painter.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)


class HueBar(QWidget):
    """All hues beside each other."""

    changed = Signal(float)

    def __init__(self):
        super().__init__()
        self.hue = 0.6
        self.setFixedSize(276, 16)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Hue")

    def show_hue(self, hue: float):
        self.hue = hue
        self.update()

    def _take(self, hue: float):
        self.hue = min(0.9999, max(0.0, hue))
        self.update()
        self.changed.emit(self.hue)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._take(event.position().x() / (self.width() - 1))

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._take(event.position().x() / (self.width() - 1))

    def wheelEvent(self, event):
        self._take(self.hue + (0.01 if event.angleDelta().y() > 0 else -0.01))

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -0.01, Qt.Key.Key_Right: 0.01}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
        else:
            self._take(self.hue + step)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(0, 4, self.width(), 8)
        rainbow = QLinearGradient(area.topLeft(), area.topRight())
        for step in range(7):
            rainbow.setColorAt(step / 6, QColor.fromHsvF(min(0.9999, step / 6), 1, 1))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rainbow)
        painter.drawRoundedRect(area, 4, 4)
        spot = QPointF(7 + self.hue * (self.width() - 14), 8)
        painter.setBrush(QColor.fromHsvF(self.hue, 1, 1))
        painter.setPen(QPen(QColor(C.SIGNAL if self.hasFocus() else "black"), 3))
        painter.drawEllipse(spot, 6, 6)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawEllipse(spot, 6, 6)


class ScreenPicker(QWidget):
    """A picture of one screen. A click takes the color under the mouse, Esc gives up."""

    picked = Signal(str)
    ended = Signal()
    ZOOM, SPAN = 12, 11

    def __init__(self, screen):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.picture: QImage = screen.grabWindow(0).toImage()
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.spot = QPoint(-1, -1)

    def _pixel(self, point: QPoint) -> QPoint:
        scale = self.picture.width() / max(1, self.width())
        return QPoint(int(point.x() * scale), int(point.y() * scale))

    def color_at(self, point: QPoint) -> str:
        pixel = self._pixel(point)
        return self.picture.pixelColor(pixel).name() if self.picture.valid(pixel) else ""

    def mouseMoveEvent(self, event):
        self.spot = event.position().toPoint()
        self.update()

    def leaveEvent(self, event):
        self.spot = QPoint(-1, -1)
        self.update()

    def mousePressEvent(self, event):
        color = self.color_at(event.position().toPoint())
        if color and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(color)
        self.ended.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.ended.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawImage(self.rect(), self.picture)
        if self.spot.x() < 0:
            return
        size, middle = self.ZOOM * self.SPAN, self._pixel(self.spot)
        place = self.spot + QPoint(18, 18)
        if place.x() + size > self.width():
            place.setX(self.spot.x() - 18 - size)
        if place.y() + size > self.height():
            place.setY(self.spot.y() - 18 - size)
        half = self.SPAN // 2
        part = QRect(middle.x() - half, middle.y() - half, self.SPAN, self.SPAN)
        glass = QRect(place, QSize(size, size))
        painter.drawImage(glass, self.picture.copy(part))
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawRect(glass)
        cell = QRect(
            place + QPoint(half * self.ZOOM, half * self.ZOOM), QSize(self.ZOOM, self.ZOOM)
        )
        painter.setPen(QPen(QColor("black"), 1))
        painter.drawRect(cell)


class ColorDialog(QDialog):
    def __init__(self, parent, color: str):
        super().__init__(parent)
        self.setWindowTitle("Color")
        self.color = color
        self._before = color
        self._changing = False
        self._screens: list[ScreenPicker] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        self.field, self.bar = Field(), HueBar()
        layout.addWidget(self.field)
        layout.addWidget(self.bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.parts: list[QSpinBox] = []
        for column, name in enumerate(("Red", "Green", "Blue")):
            box = QSpinBox()
            box.setRange(0, 255)
            box.setAccessibleName(name)
            box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            box.valueChanged.connect(self._numbers_changed)
            self.parts.append(box)
            grid.addWidget(self._name(name), 0, column)
            grid.addWidget(box, 1, column)
        self.hex = QLineEdit()
        self.hex.setMaxLength(24)
        self.hex.setAccessibleName("Hex")
        self.hex.textEdited.connect(self._hex_changed)
        grid.addWidget(self._name("Hex"), 0, 3)
        grid.addWidget(self.hex, 1, 3)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.pipette = QPushButton(icons.icon("pipette"), " From screen")
        self.pipette.setAutoDefault(False)
        self.pipette.clicked.connect(self._from_screen)
        row.addWidget(self.pipette)
        row.addStretch()
        accept = QPushButton("OK")
        accept.setObjectName("primary")
        accept.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(accept)
        row.addWidget(cancel)
        layout.addSpacing(4)
        layout.addLayout(row)
        accept.setDefault(True)
        self.field.changed.connect(lambda *_: self._mouse_changed())
        self.bar.changed.connect(lambda *_: self._mouse_changed())
        self.show_color(color)

    @staticmethod
    def _name(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def show_color(self, color: str, source: object = None):
        """Bring every part in line with a color. The part it came from stays as it is."""
        self.color = color
        value = QColor(color)
        self._changing = True
        try:
            if source != "mouse":
                # gray has no hue, so the last one stays
                hue = value.hsvHueF() if value.hsvHueF() >= 0 else self.bar.hue
                self.bar.show_hue(hue)
                self.field.show_color(hue, value.hsvSaturationF(), value.valueF())
            if source != "numbers":
                numbers = value.red(), value.green(), value.blue()
                for box, number in zip(self.parts, numbers, strict=True):
                    box.setValue(number)
            if source != "hex":
                self.hex.setText(color.upper())
        finally:
            self._changing = False
        self.update()

    def _mouse_changed(self):
        self.field.hue = self.bar.hue
        self.field.update()
        color = QColor.fromHsvF(self.bar.hue, self.field.strength, self.field.light)
        self.show_color(color.name(), "mouse")

    def _numbers_changed(self, *_):
        if not self._changing:
            numbers = "".join(f"{box.value():02x}" for box in self.parts)
            self.show_color(f"#{numbers}", "numbers")

    def _hex_changed(self, text: str):
        color = parsed(text)
        if color:
            self.show_color(color, "hex")

    def paintEvent(self, event):
        """The color before and now, above each other at the right of the hex code."""
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self._sample()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawRoundedRect(area, 4, 4)

    def _sample(self) -> QRectF:
        field = self.hex.geometry()
        return QRectF(field.right() - 21, field.top() + 2, 22, 22)

    def _from_screen(self):
        """Hide the dialogs, so that what is behind them can be picked too."""
        self._veil(0.0)
        QTimer.singleShot(180, self, self._show_screens)

    def _veil(self, strength: float):
        for window in (self, self.parentWidget()):
            if isinstance(window, QDialog):
                window.setWindowOpacity(strength)

    def _show_screens(self):
        for screen in QGuiApplication.screens():
            picker = ScreenPicker(screen)
            picker.picked.connect(self.show_color)
            picker.ended.connect(self._screens_done)
            self._screens.append(picker)
        for picker in self._screens:
            # a dialog that waits for its answer would block a window beside it
            picker.setWindowModality(Qt.WindowModality.ApplicationModal)
            picker.show()
            picker.raise_()
        if self._screens:
            self._screens[0].activateWindow()

    def _screens_done(self):
        pickers, self._screens = self._screens, []
        for picker in pickers:
            picker.close()
            picker.deleteLater()
        self._veil(1.0)
        self.activateWindow()


def choose_color(parent, color: str) -> str:
    """The color somebody chose, or nothing."""
    dialog = ColorDialog(parent, color)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    chosen = dialog.color
    dialog.deleteLater()
    return chosen if accepted else ""
