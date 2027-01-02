"""Reusable widgets for the main window."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath

from PySide6.QtCore import (
    QElapsedTimer,
    QEvent,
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
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QSplitterHandle,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .hints import Hint, hint
from .pictures import is_picture
from .theme import DARK, MONO_FAMILY, RESOURCES, UI_FAMILY, C, shown

ROLE_INDEX = Qt.ItemDataRole.UserRole
ROLE_INFO = Qt.ItemDataRole.UserRole + 1
ROLE_STATUS = Qt.ItemDataRole.UserRole + 2
ROLE_BRANCH = Qt.ItemDataRole.UserRole + 3
QWIDGETSIZE_MAX = (1 << 24) - 1
ROLE_LABEL = Qt.ItemDataRole.UserRole + 4
# what the review found out about a file
ROLE_STUDY = Qt.ItemDataRole.UserRole + 5

STATUS_TONES = {
    "ready": "ok",
    "applied": "warn",
    "conflict": "error",
    "ambiguous": "warn",
    "blocked": "faint",
    "failed": "error",
}
STATUS_WORDS = {
    "ready": "fits",
    "applied": "already applied",
    "conflict": "does not fit",
    "ambiguous": "ambiguous",
    "blocked": "unavailable",
    "failed": "check failed",
}

_TAGS = (
    ((".c", ".cc", ".cpp", ".cxx", ".c++", ".ixx", ".cppm", ".mm", ".m"), "C++", "#5ea7ff"),
    ((".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp", ".tcc"), "H", "#b392f0"),
    ((".py", ".pyw", ".pyi", ".pyx", ".pxd"), "PY", "#ffd166"),
    ((".cs",), "C#", "#9b8bff"),
    ((".cmake",), "CMK", "#4fd1c5"),
    ((".sln", ".slnx", ".vcxproj", ".filters", ".props", ".targets", ".csproj"), "VS", "#a98bff"),
    ((".asm", ".s", ".inc", ".nasm", ".masm"), "ASM", "#ff9e64"),
    ((".au3",), "AU3", "#4fd1c5"),
    ((".hlsl", ".glsl", ".fx", ".shader", ".vert", ".frag"), "GPU", "#ff8fa8"),
    ((".bat", ".cmd", ".ps1", ".psm1", ".sh"), "SH", "#3ddc97"),
    ((".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss"), "WEB", "#ff8fa8"),
    ((".rc", ".def", ".ttf"), "RES", "#e9c46a"),
    ((".md", ".rst", ".txt", ".adoc"), "DOC", DARK["DIM"]),
    (
        (".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml", ".editorconfig", ".lock"),
        "CFG",
        DARK["DIM"],
    ),
)
_PICTURE = ("IMG", "#e9c46a")
_NAMED = {
    "cmakelists.txt": ("CMK", "#4fd1c5"),
    ".gitignore": ("GIT", DARK["DIM"]),
    ".gitattributes": ("GIT", DARK["DIM"]),
    ".gitmodules": ("GIT", DARK["DIM"]),
    "makefile": ("MK", "#4fd1c5"),
    "dockerfile": ("DCK", "#5ea7ff"),
}


# what happened to a file: icon and tone
KIND_ICONS = {
    "Added": ("plus", "ok"),
    "Deleted": ("minus", "error"),
    "Renamed": ("arrow-right", "warn"),
    "Copied": ("copy", "warn"),
    "Modified": ("edit", "signal"),
}


# milliseconds between two steps of a drag
DRAG_PACE = 8


def linked_options(key: str, value: bool, options) -> dict[str, bool]:
    """Pushing needs a commit, so the two switches never contradict each other."""
    if key == "push_after_commit" and value and not options.get("commit_after_apply"):
        return {"commit_after_apply": True}
    if key == "commit_after_apply" and not value and options.get("push_after_commit"):
        return {"push_after_commit": False}
    return {}


def primary_text(commit: bool, push: bool) -> str:
    """The label of the main button before a patch with a commit message is applied."""
    if not commit:
        return "Apply patch"
    return "Apply, commit and push" if push else "Apply and commit"


def file_tag(path: str, binary: bool = False) -> tuple[str, str]:
    name = PurePosixPath(path).name.casefold()
    if name in _NAMED:
        return _NAMED[name]
    suffix = PurePosixPath(name).suffix
    for suffixes, label, color in _TAGS:
        if suffix in suffixes:
            return label, color
    if is_picture(name):
        return ("PDF" if suffix == ".pdf" else _PICTURE[0]), _PICTURE[1]
    if binary:
        return "BIN", C.FAINT
    return (suffix[1:4].upper() or "—"), DARK["FAINT"]


def mono(size: float, bold: bool = False) -> QFont:
    # a copy knows where its characters are, a new font has to look for them
    return QFont(_mono(size, bold))


@lru_cache(maxsize=64)
def _mono(size: float, bold: bool) -> QFont:
    font = QFont(MONO_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def fit_chip(chip: QToolButton):
    """Qt adds room for two spaces after the text of a tool button, so it looks off center."""
    chip.setMaximumWidth(QWIDGETSIZE_MAX)
    if chip.text() and chip.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon:
        chip.ensurePolished()
        spare = 2 * chip.fontMetrics().horizontalAdvance(" ")
        chip.setMaximumWidth(chip.sizeHint().width() - spare)


def rule() -> QFrame:
    line = QFrame()
    line.setObjectName("rule")
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


def paint_day(painter: QPainter, rect: QRect, head, strong: QFont, small: QFont):
    """The name of a day, its date, and a line to the edge of the list."""
    middle = Qt.AlignmentFlag.AlignVCenter
    left, right = rect.left() + 14, rect.right() - 14
    for text, font, color in (
        (head.text, strong, C.TEXT),
        (head.date, small, C.DIM),
        (head.note, small, C.SIGNAL),
    ):
        if text:
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(QRect(left, rect.top(), right - left, rect.height()), middle, text)
            left += QFontMetrics(font).horizontalAdvance(text) + 10
    if left < right:
        painter.fillRect(
            QRect(left + 2, rect.center().y(), right - left - 2, 1), QColor(C.LINE_STRONG)
        )


class IconLabel(QWidget):
    """An icon that is painted in the colors of the theme in use."""

    def __init__(self, name: str = "", tone: str = "dim", size: int = 16, parent=None):
        super().__init__(parent)
        self.name, self.tone = name, tone
        self.setFixedSize(size, size)

    def show_icon(self, name: str, tone: str = "dim"):
        self.name, self.tone = name, tone
        self.update()

    def paintEvent(self, event):
        if self.name:
            icons.icon(self.name, self.tone).paint(QPainter(self), self.rect())


def icon_label(name: str, tone: str = "dim", size: int = 16) -> IconLabel:
    return IconLabel(name, tone, size)


def explained(label: QLabel, tip: str) -> QWidget:
    """A name that is not clear by itself, with a sign behind it that explains it."""
    holder = QWidget()
    holder.setToolTip(tip)
    edges = label.contentsMargins()
    edges.setRight(0)
    label.setContentsMargins(edges)
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    row.addWidget(label)
    below = Qt.AlignmentFlag.AlignBottom if label.objectName() else Qt.AlignmentFlag.AlignVCenter
    row.addWidget(icon_label("info", "dim", 14), 0, below)
    row.addStretch()
    return holder


class CountDelegate(QStyledItemDelegate):
    """A row of a menu with its number at the right edge, kept in ROLE_INFO."""

    HEIGHT = 28

    def sizeHint(self, option, index):
        metrics = QFontMetrics(option.font)
        wide = metrics.horizontalAdvance(index.data() or "")
        return QSize(wide + metrics.horizontalAdvance(self.number(index)) + 48, self.HEIGHT)

    @staticmethod
    def number(index) -> str:
        found = index.data(ROLE_INFO)
        return f"{found:,}" if isinstance(found, int) else ""

    def paint(self, painter, option, index):
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        area, number = rect.adjusted(8, 0, -10, 0), self.number(index)
        metrics = QFontMetrics(option.font)
        painter.setFont(option.font)
        painter.setPen(QColor(C.SIGNAL if chosen else C.DIM))
        painter.drawText(area, middle | Qt.AlignmentFlag.AlignRight, number)
        room = area.width() - metrics.horizontalAdvance(number) - 16
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        name = metrics.elidedText(index.data() or "", Qt.TextElideMode.ElideRight, room)
        painter.drawText(area, middle, name)
        painter.restore()


def inline_code(text: str) -> str:
    """Escape report text and render `code` spans in the monospace font."""
    parts = re.split(r"`([^`]*)`", text)
    out = []
    for i, part in enumerate(parts):
        escaped = html.escape(part)
        if i % 2:
            out.append(
                f"<span style=\"font-family:'{MONO_FAMILY}'; color:{C.SIGNAL};\">{escaped}</span>"
            )
        else:
            out.append(escaped)
    return "".join(out).replace("\n", "<br>")


class SearchField(QLineEdit):
    """Line edit with a centered leading icon."""

    def __init__(self, icon_name: str, placeholder: str, parent=None):
        super().__init__(parent)
        self.setObjectName("search")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.setTextMargins(24, 0, 0, 0)
        self._icon = icons.icon(icon_name)
        self.clear_button = self.findChild(QToolButton)
        self.clear_button.setIcon(icons.icon("x"))
        self.clear_button.setToolTip("Clear")
        self.note = ""

    def set_note(self, text: str, tip: str = ""):
        """A few quiet characters at the end of the field, such as the number of a match."""
        self.setToolTip(tip)
        if text != self.note:
            self.note = text
            room = self.fontMetrics().horizontalAdvance(text) + 6 if text else 0
            self.setTextMargins(24, 0, room, 0)
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        size = 14
        self._icon.paint(painter, QRect(10, (self.height() - size) // 2, size, size))
        if self.note:
            painter.setPen(QColor(C.DIM))
            room = self.rect().adjusted(0, 0, -(self.width() - self.clear_button.x() + 2), 0)
            right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            painter.drawText(room, right, self.note)


class Pace(QObject):
    """Hands on the first step of a drag at once, and then one step per picture on the screen.
    A mouse reports up to a thousand steps a second, and each would lay out the window again."""

    def __init__(self, interval: int, work, parent):
        super().__init__(parent)
        self._work = work
        self._next = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(interval)
        self._timer.timeout.connect(self._go_on)

    def step(self, value):
        if self._timer.isActive():
            self._next = value
        else:
            self._timer.start()
            self._work(value)

    def _go_on(self):
        value, self._next = self._next, None
        if value is not None:
            self.step(value)

    def end(self):
        """The last step counts, however fast it came."""
        self._timer.stop()
        self._go_on()

    def drop(self):
        self._timer.stop()
        self._next = None


class SplitterHandle(QSplitterHandle):
    def __init__(self, orientation, splitter):
        super().__init__(orientation, splitter)
        self._grip = 0
        self._pace = Pace(DRAG_PACE, self._move, self)

    def _along(self, point) -> int:
        across = self.orientation() == Qt.Orientation.Horizontal
        return point.x() if across else point.y()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._grip = self._along(event.position().toPoint())

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        place = self.splitter().mapFromGlobal(event.globalPosition().toPoint())
        self._pace.step(self._along(place) - self._grip)

    def mouseReleaseEvent(self, event):
        self._pace.end()
        super().mouseReleaseEvent(event)

    def _move(self, wanted: int):
        self.moveSplitter(self.closestLegalPosition(wanted))


class Splitter(QSplitter):
    """The splitter for all windows."""

    def createHandle(self):
        return SplitterHandle(self.orientation(), self)


class StepTrack(QWidget):
    """Apply, Commit and Push with the state of each, so an open step is visible."""

    ICONS = {
        "done": ("check-circle", "ok"),
        "failed": ("x-circle", "error"),
        "open": ("ring", "dim"),
        "active": ("ring", "signal"),
    }
    TONES = {"done": "ok", "failed": "error", "open": "dim", "active": "signal"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps: tuple[tuple[str, str], ...] = ()
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.hide()

    def set_steps(self, steps):
        steps = tuple(steps)
        if steps == self.steps:
            return
        self.steps = steps
        self.setAccessibleName(", ".join(f"{name}: {state}" for name, state in steps))
        self.updateGeometry()
        self.update()

    def _widths(self) -> list[int]:
        metrics = self.fontMetrics()
        return [22 + metrics.horizontalAdvance(name) for name, _ in self.steps]

    def sizeHint(self):
        widths = self._widths()
        return QSize(sum(widths) + 26 * max(0, len(widths) - 1), 18)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = self.devicePixelRatioF()
        x = 0
        for i, ((name, state), width) in enumerate(zip(self.steps, self._widths(), strict=True)):
            if i:
                painter.setPen(QPen(QColor(C.LINE_STRONG), 1))
                painter.drawLine(x + 6, 9, x + 19, 9)
                x += 26
            painter.drawPixmap(x, 1, icons.pixmap(*self.ICONS[state], 16, scale))
            if state == "active":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(C.SIGNAL))
                painter.drawEllipse(QRectF(x + 5.5, 6.5, 5, 5))
            painter.setPen(QColor(icons.tone_color(self.TONES[state])))
            painter.drawText(QRect(x + 22, 0, width, 18), Qt.AlignmentFlag.AlignVCenter, name)
            x += width


class ToolPalette(QWidget):
    """A column of icon buttons in groups. The rail of the window shows the one of the tab."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(4)
        self._column.addStretch()

    def add(self, icon_name: str, tip: str, slot, tone: str = "text") -> ToolButton:
        button = ToolButton(icon_name, tip, tone)
        button.clicked.connect(slot)
        self._column.insertWidget(self._column.count() - 1, button)
        return button


class ToolButton(QToolButton):
    """An icon button that can carry a small count."""

    def __init__(self, icon_name: str, tip: str, tone: str = "text"):
        super().__init__()
        self.setObjectName("tool")
        self.setIcon(icons.icon(icon_name, tone))
        self.setIconSize(QSize(18, 18))
        self.setFixedSize(32, 32)
        hint(self, tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.count = 0

    def set_count(self, count: int):
        if count != self.count:
            self.count = count
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = mono(7, True)
        text = str(min(self.count, 99))
        width = max(13, QFontMetrics(font).horizontalAdvance(text) + 7)
        area = QRectF(self.width() - width - 1, 1, width, 13)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.AMBER))
        painter.drawRoundedRect(area, 6.5, 6.5)
        painter.setPen(QColor(C.VOID))
        painter.setFont(font)
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)


class ElidedLabel(QLabel):
    """One line that is cut when there is no room for it."""

    def __init__(self, text: str = "", mode=Qt.TextElideMode.ElideRight, parent=None):
        super().__init__(text, parent)
        self.mode = mode

    def minimumSizeHint(self):
        return QSize(40 if self.text() else 0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), self.mode, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter, text)
        painter.end()


class Spinner(QWidget):
    """A turning circle. Its place stays free while nothing runs, so nothing jumps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.frame = -1

    def turn(self, frame: int):
        self.frame = frame
        self.update()

    def stop(self):
        self.turn(-1)

    def paintEvent(self, event):
        if self.frame < 0:
            return
        frames = icons.spinner("signal", 16, self.devicePixelRatioF())
        painter = QPainter(self)
        painter.drawPixmap(0, 0, frames[self.frame % icons.SPINNER_FRAMES])
        painter.end()


def brief(text: str) -> str:
    """The first sentence of a message without its period."""
    first = text.strip().split("\n", 1)[0]
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", first, maxsplit=1)[0]
    return first[:-1] if first.endswith(".") else first


class StatusBanner(QFrame):
    """The status bar: the last result on the left, running work on the right."""

    ICONS = {
        "info": ("info", "signal"),
        "ok": ("check-circle", "ok"),
        "warn": ("alert", "warn"),
        "error": ("x-circle", "error"),
        "busy": ("refresh", "signal"),
    }
    INTERVAL = 40
    NOTE_TIME = 4000

    ticked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("status")
        self.setProperty("tone", "info")
        self.setFixedHeight(28)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(8)
        self.icon = IconLabel()
        self.label = ElidedLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.activity = QLabel()
        self.activity.setObjectName("statusActivity")
        self.result_icon = IconLabel("check-circle", "ok")
        self.result_icon.hide()
        self.result = ElidedLabel()
        self.result.setObjectName("statusResult")
        self.result.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.result.hide()
        self.elapsed = QLabel()
        self.elapsed.setObjectName("statusTime")
        self.track = StepTrack()
        self.spinner = Spinner()
        self.action = QToolButton()
        self.action.setObjectName("statusAction")
        self.action.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.action.setIconSize(QSize(14, 14))
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.clicked.connect(self._act)
        self.action.hide()
        self._slot = None
        row.addWidget(self.icon)
        row.addWidget(self.label, 1)
        row.addWidget(self.result_icon)
        row.addWidget(self.result)
        row.addWidget(self.track)
        row.addWidget(self.activity)
        row.addWidget(self.elapsed)
        row.addWidget(self.spinner)
        row.addWidget(self.action)
        self.tone = ""
        self.background = ""
        self._frame = 0
        self._shown = ""
        self._message = ""
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(self.INTERVAL)
        self._timer.timeout.connect(self._tick)
        self._note = QTimer(self)
        self._note.setSingleShot(True)
        self._note.timeout.connect(self._end_note)
        self.set("Starting…", "busy")

    @property
    def working(self) -> bool:
        return self.tone == "busy"

    @property
    def active(self) -> bool:
        return self.working or bool(self.background)

    def offer(self, icon_name: str, text: str, slot, tip: str = ""):
        """A button for what to do about the message. It goes away with the message."""
        self._slot = slot
        self.action.setIcon(icons.icon(icon_name, "signal"))
        self.action.setText(f" {text}")
        self.action.setToolTip(tip)
        self.action.setAccessibleName(text)
        self.action.show()

    def _act(self):
        if self._slot is not None:
            self._slot()

    def set(self, text: str, tone: str = "info"):
        self._slot = None
        self.action.hide()
        self._note.stop()
        self.tone = tone
        self._message = text
        self.elapsed.clear()
        if tone == "busy":
            self._clock.start()
        self._show(text, tone)
        self._animate()

    def work(self, text: str, progress: str = ""):
        """The next step of running work. The clock goes on."""
        if not self.working:
            self.set(text, "busy")
        elif text != self._message:
            self._message = text
            if not self._note.isActive():
                self._show(text, "busy")
        if progress != self.background:
            self.background = progress
            self._animate()

    def note(self, text: str, tone: str = "info"):
        """A remark while work is running. The running work comes back after a moment."""
        self._show(text, tone)
        self._note.start(self.NOTE_TIME)

    def set_background(self, text: str):
        """Work beside the message, such as asking the server. Shown next to the spinner."""
        if text != self.background:
            self.background = text
            self._animate()

    def set_result(self, text: str, tip: str = "", tone: str = "ok"):
        """What was finished in a tab that closed by itself, or what was not opened, beside the
        message of this one."""
        self.result.setToolTip(tip)
        self.result_icon.show_icon(*self.ICONS[tone])
        if text == self.result.text():
            return
        self.result.setText(text)
        for widget in (self.result, self.result_icon):
            widget.setVisible(bool(text))

    def _end_note(self):
        self._show(self._message, self.tone)

    def _show(self, text: str, tone: str):
        if tone != self._shown:
            self._shown = tone
            self.setProperty("tone", tone)
            for widget in (self, self.label):
                self.style().unpolish(widget)
                self.style().polish(widget)
        self.label.setText(brief(text))
        self.label.setToolTip(text)
        self.icon.show_icon(*self.ICONS[tone])

    def _animate(self):
        self.activity.setText(self.background)
        self.activity.setVisible(bool(self.activity.text()))
        if self.active:
            self.spinner.turn(self._frame)
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self.spinner.stop()
        self.update()

    def _tick(self):
        self._frame += 1
        self.spinner.turn(self._frame)
        if self.working:
            seconds = self._clock.elapsed() // 1000
            text = ""
            if seconds >= 2:
                text = f"{seconds} s" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02}"
            if text != self.elapsed.text():
                self.elapsed.setText(text)
            self.ticked.emit(self._frame)


class Stepper(QWidget):
    """A number between two buttons that make it smaller and larger."""

    def __init__(self, low: int, high: int, value: int, unit: str, name: str, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.box = QSpinBox()
        self.box.setObjectName("stepperBox")
        self.box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.box.setRange(low, high)
        self.box.setSuffix(f" {unit}" if unit else "")
        self.box.setAccessibleName(name)
        self.box.setFixedWidth(64)
        self.less = self._button("minus", "stepLess", "Smaller", self.box.stepDown)
        self.more = self._button("plus", "stepMore", "Larger", self.box.stepUp)
        for part in (self.less, self.box, self.more):
            part.setFixedHeight(28)
            row.addWidget(part)
        self.box.valueChanged.connect(self._limits)
        self.box.setValue(round(min(high, max(low, value))))
        self._limits()

    def _button(self, icon_name: str, object_name: str, tip: str, slot) -> QToolButton:
        button = QToolButton()
        button.setObjectName(object_name)
        button.setIcon(icons.icon(icon_name, "text"))
        button.setIconSize(QSize(14, 14))
        button.setFixedWidth(32)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setAutoRepeat(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _limits(self):
        self.less.setEnabled(self.box.value() > self.box.minimum())
        self.more.setEnabled(self.box.value() < self.box.maximum())

    def value(self) -> int:
        return self.box.value()


class ProjectDots(QWidget):
    """The projects of a repository in front of its name."""

    STEP = 11

    def __init__(self):
        super().__init__()
        self.colors: tuple[str, ...] = ()
        self.setFixedSize(0, 9)
        self.hide()

    def show_projects(self, found):
        self.colors = tuple(project.color for project in found)
        self.setToolTip("\n".join(project.name for project in found))
        self.setFixedWidth(self.STEP * len(self.colors))
        self.setVisible(bool(self.colors))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for at, color in enumerate(self.colors):
            painter.setBrush(QColor(icons.tone_color(color)))
            painter.drawEllipse(QRectF(at * self.STEP, 1, 7, 7))


class Switch(QCheckBox):
    """A setting on one line: the name at the left, the switch at the right edge."""

    TRACK = QSize(30, 16)

    def __init__(self, text: str, tip: str = "", parent=None):
        """`tip` explains a name that is not clear by itself, and a small sign says so."""
        super().__init__(text, parent)
        self.explained = bool(tip)
        self.setToolTip(tip)
        self.setAccessibleDescription(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        sign = 22 if self.explained else 0
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 80 + sign, 34)

    minimumSizeHint = sizeHint

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, usable = self.isChecked(), self.isEnabled()
        if usable and self.underMouse():
            painter.fillRect(self.rect(), QColor(C.ROW))
        painter.setPen(QColor(C.TEXT if usable else C.FAINT))
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.drawText(self.rect().adjusted(8, 0, -50, 0), middle, self.text())
        if self.explained:
            left = 8 + self.fontMetrics().horizontalAdvance(self.text()) + 7
            place = QRect(left, self.rect().center().y() - 6, 14, 14)
            icons.icon("info", "dim" if usable else "faint").paint(painter, place)
        width, height = self.TRACK.width(), self.TRACK.height()
        track = QRectF(
            self.width() - width - 8.5, (self.height() - height) // 2 + 0.5, width, height
        )
        fill = C.SIGNAL if on and usable else C.LINE_STRONG if on else C.PANEL
        edge = C.SIGNAL if on and usable else C.OUTLINE if usable else C.LINE_STRONG
        painter.setPen(QPen(QColor(edge), 1))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(track, height / 2, height / 2)
        left = track.right() - height + 3 if on else track.left() + 3
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.ON_SIGNAL if on and usable else C.DIM if usable else C.FAINT))
        painter.drawEllipse(QRectF(left, track.top() + 3, height - 6, height - 6))
        if self.hasFocus():
            painter.setPen(QPen(QColor(C.SIGNAL), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.end()


class ScanStrip(QWidget):
    """Two rows of cells for the most relevant repositories, and how many more there are. The
    results come sorted by relevance, see Engine.detect."""

    picked = Signal(str)
    more_wanted = Signal()
    CELL, GAP, COLUMNS, ROWS = 9, 4, 10, 2
    SHOWN = COLUMNS * ROWS

    def __init__(self, parent=None):
        super().__init__(parent)
        # of all repositories, and of those on screen
        self.results: list[tuple[str, str, str, str]] = []
        self.cells: list[tuple[str, str, str, str]] = []
        self.selected = ""
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Repository scan results")
        self.hide()

    def set_results(self, cells: list[tuple[str, str, str, str]], selected: str = ""):
        """cells: (path, name, status, reason)."""
        self.results = cells
        self.setVisible(bool(cells))
        self.setToolTip(f"{len(cells)} repositories scanned, {self._fits()} fit this patch")
        self.set_selected(selected)

    def _fits(self) -> int:
        return sum(cell[2] == "ready" for cell in self.results)

    def set_selected(self, path: str):
        """The chosen repository is always there. It takes the last cell when it is none of the
        relevant ones, so the others keep their places."""
        self.selected = path
        self.cells = self.results[: self.SHOWN]
        chosen = next((cell for cell in self.results[self.SHOWN :] if cell[0] == path), None)
        if chosen is not None:
            self.cells[-1] = chosen
        self.updateGeometry()
        self.update()

    def rest(self) -> int:
        """How many repositories have no cell."""
        return len(self.results) - len(self.cells)

    def sizeHint(self):
        room = 34 if self.rest() else 0
        width = self.COLUMNS * (self.CELL + self.GAP) + 4 + room
        return QSize(width, self.ROWS * (self.CELL + self.GAP) + 6)

    def _rest_area(self) -> QRect:
        left = self.COLUMNS * (self.CELL + self.GAP) + 6
        return QRect(left, 0, self.width() - left, self.height())

    def _rect(self, i: int) -> QRect:
        row, column = divmod(i, self.COLUMNS)
        top = (self.height() - self.ROWS * (self.CELL + self.GAP) + self.GAP) // 2
        return QRect(
            2 + column * (self.CELL + self.GAP),
            top + row * (self.CELL + self.GAP),
            self.CELL,
            self.CELL,
        )

    def _at(self, point: QPoint) -> int:
        for i in range(len(self.cells)):
            if self._rect(i).adjusted(-2, -2, 2, 2).contains(point):
                return i
        return -1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.HOVER))
        for i in range(len(self.cells), self.SHOWN):
            painter.drawRoundedRect(QRectF(self._rect(i)), 2, 2)
        if self.rest():
            font = QFont(self.font())
            font.setPointSizeF(8.5)
            painter.setFont(font)
            painter.setPen(QColor(C.DIM))
            painter.drawText(self._rest_area(), Qt.AlignmentFlag.AlignVCenter, f"+{self.rest()}")
        for i, (path, _name, status, _reason) in enumerate(self.cells):
            rect = QRectF(self._rect(i))
            # most repositories do not fit a patch, which is nothing to warn about
            quiet = status == "conflict" and path != self.selected
            tone = STATUS_TONES.get(status, "faint")
            color = QColor(C.LINE_STRONG if quiet else icons.tone_color(tone))
            if status == "blocked":
                painter.setPen(QPen(color, 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(rect, 2, 2)
            if path == self.selected:
                painter.setPen(QPen(QColor(C.SIGNAL), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 3, 3)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            i = self._at(event.pos())
            if self.rest() and self._rest_area().contains(event.pos()):
                fits = self._fits() - sum(cell[2] == "ready" for cell in self.cells)
                text = f"{self.rest()} more repositories, {fits or 'none'} of them fit"
                QToolTip.showText(event.globalPos(), text, self)
                return True
            if i >= 0:
                path, name, status, reason = self.cells[i]
                detail = reason.splitlines()[0] if reason else ""
                text = f"{name}: {STATUS_WORDS.get(status, status)}\n{path}"
                if detail and status != "ready":
                    text += f"\n{detail[:160]}"
                QToolTip.showText(event.globalPos(), text, self)
                return True
        return super().event(event)

    def mousePressEvent(self, event):
        i = self._at(event.position().toPoint())
        if i >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(self.cells[i][0])
        elif self.rest() and self._rest_area().contains(event.position().toPoint()):
            self.more_wanted.emit()
        super().mousePressEvent(event)


def _repo_parts(index) -> tuple[str, str, str, str]:
    path = index.data(ROLE_LABEL) or index.data(ROLE_INDEX) or ""
    status = index.data(ROLE_STATUS) or ""
    branch = index.data(ROLE_BRANCH) or ""
    name = PurePosixPath(path.replace("\\", "/")).name or path
    return path, name, status, branch


def _paint_repo(painter: QPainter, rect: QRect, parts, projects, listed: bool = False):
    """The name first with its star and its projects, below it the branch and what is wrong with
    it. The list adds the path."""
    path, name, status, branch = parts
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    x = rect.left() + 10
    bold, small = mono(9.75, True), mono(9)
    height, below = QFontMetrics(bold).height(), QFontMetrics(small).height()
    top = rect.top() + (rect.height() - height - below - 1) // 2
    painter.setPen(Qt.PenStyle.NoPen)
    quiet = listed and status == "conflict"
    tone = icons.tone_color("faint" if quiet else STATUS_TONES.get(status, C.LINE_STRONG))
    painter.setBrush(QColor(tone))
    painter.drawEllipse(QRectF(x, top + height / 2 - 3.5, 7, 7))
    x += 17
    room = rect.right() - x - 6
    middle = Qt.AlignmentFlag.AlignVCenter
    painter.setFont(bold)
    painter.setPen(QColor(C.TEXT))
    shown = QFontMetrics(bold).elidedText(name, Qt.TextElideMode.ElideMiddle, room)
    painter.drawText(QRect(x, top, room, height), middle, shown)
    if projects is not None:
        left = x + QFontMetrics(bold).horizontalAdvance(shown) + 6
        if projects.is_favorite(path) and left + 13 <= rect.right():
            icons.icon("star-full", "yellow").paint(painter, QRect(left, top + 1, 13, 13))
            left += 18
        painter.setPen(Qt.PenStyle.NoPen)
        for project in projects.of(path):
            if left + 7 <= rect.right():
                painter.setBrush(QColor(icons.tone_color(project.color)))
                painter.drawEllipse(QRectF(left, top + height / 2 - 3.5, 7, 7))
                left += 11
    line = QRect(x, top + height + 1, room, below)
    painter.setFont(small)
    metrics = QFontMetrics(small)
    word = STATUS_WORDS.get(status, status) if status and status != "ready" else ""
    if branch:
        icons.icon("branch", "dim").paint(painter, QRect(x, line.center().y() - 6, 13, 13))
        line.setLeft(x + 17)
        taken = metrics.horizontalAdvance(word) + 12 if word else 0
        label = metrics.elidedText(
            branch, Qt.TextElideMode.ElideMiddle, max(40, line.width() - taken)
        )
        painter.setPen(QColor(C.DIM))
        painter.drawText(line, middle, label)
        line.setLeft(line.left() + metrics.horizontalAdvance(label) + 12)
    if word:
        painter.setPen(QColor(tone))
        painter.drawText(line, middle, word)
        line.setLeft(line.left() + metrics.horizontalAdvance(word) + 12)
    if line.width() > 60 and (listed or not (branch or word)):
        painter.setPen(QColor(C.FAINT))
        cut = metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, line.width())
        painter.drawText(line, middle, cut)
    painter.restore()


class RepoDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.fillRect(option.rect, QColor(C.SIGNAL_SOFT if selected else C.HOVER))
        _paint_repo(painter, option.rect, _repo_parts(index), self.parent().projects, True)

    def sizeHint(self, option, index):
        return QSize(320, 46)


class RepoCombo(QComboBox):
    """Repository picker that shows status, name, branch and path at a glance."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("repos")
        self.setItemDelegate(RepoDelegate(self))
        self.setMaxVisibleItems(12)
        # favorites and projects, from the window
        self.projects = None
        self._letters = ""
        self._pause = QElapsedTimer()
        self.view().setMouseTracking(True)
        self.view().installEventFilter(self)

    def eventFilter(self, watched, event):
        """Typed letters look for a name. The list itself would compare them with the paths."""
        if watched is self.view() and event.type() == QEvent.Type.KeyPress:
            if event.text().strip() and event.text().isprintable():
                self._look_for(event.text().casefold())
                return True
        return super().eventFilter(watched, event)

    def _look_for(self, letters: str):
        if (
            self._pause.isValid()
            and self._pause.elapsed() < QApplication.keyboardInputInterval() * 2
        ):
            letters = self._letters + letters
        self._letters = letters
        self._pause.start()
        names = [_repo_parts(self.model().index(i, 0))[1].casefold() for i in range(self.count())]
        found = next((i for i, name in enumerate(names) if name.startswith(letters)), None)
        if found is None:
            found = next((i for i, name in enumerate(names) if letters in name), None)
        if found is not None:
            self.view().setCurrentIndex(self.model().index(found, 0))

    def showPopup(self):
        self.view().setMinimumWidth(max(self.width(), 480))
        super().showPopup()

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = ""
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, self)
        area = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        if self.currentIndex() < 0:
            painter.setPen(QColor(C.FAINT))
            painter.drawText(
                area.adjusted(8, 0, 0, 0),
                Qt.AlignmentFlag.AlignVCenter,
                self.placeholderText() or "Select a repository",
            )
            return
        model = self.model()
        _paint_repo(
            painter,
            area.adjusted(-6, 0, 0, 0),
            _repo_parts(model.index(self.currentIndex(), 0)),
            self.projects,
        )


@dataclass(frozen=True)
class SectionRow:
    """The line above files that belong together."""

    text: str
    icon: str
    tone: str
    count: int


@dataclass(frozen=True)
class FileNote:
    """Why somebody should look at a file: the first sign of a risk, and broken rules."""

    reason: str = ""
    more: int = 0
    findings: int = 0
    level: str = ""


class FileDelegate(QStyledItemDelegate):
    """File checklist row: review state, language tag, name, folder and change kind."""

    # the height of a section line
    HEAD = 32

    STATE_ICONS = {
        "reviewed": ("check-circle", "ok"),
        "seen": ("eye", "signal"),
        "new": ("ring", "dim"),
    }
    STATE_WIDTH = 30

    def paint(self, painter, option, index):
        info = index.data(ROLE_INFO)
        if not info:
            return super().paint(painter, option, index)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if isinstance(info, SectionRow):
            from .patchfiles import paint_section

            paint_section(painter, rect, info, option.font)
            painter.restore()
            return
        name, folder, kind, tag, tag_color, state = info
        note = index.data(ROLE_STUDY) or FileNote()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        icon_name, tone = self.STATE_ICONS.get(state, self.STATE_ICONS["new"])
        icons.icon(icon_name, tone).paint(
            painter, QRect(rect.left() + 9, rect.center().y() - 7, 14, 14)
        )
        tag_rect = QRectF(rect.left() + self.STATE_WIDTH + 2, rect.center().y() - 8, 30, 16)
        paint_tag(painter, tag_rect, tag, tag_color)
        left = int(tag_rect.right()) + 9
        kind_width = 14
        width = rect.right() - left - kind_width - 8
        if note.findings:
            width -= self._paint_findings(painter, rect, rect.right() - kind_width - 8, note)
        name_font = mono(9.25, selected)
        painter.setFont(name_font)
        metrics = QFontMetrics(name_font)
        below = bool(folder or note.reason)
        top = rect.top() + (6 if below else 0)
        height = metrics.height() if below else rect.height()
        tone = C.SIGNAL if selected else C.DIM if state == "reviewed" else C.TEXT
        painter.setPen(QColor(tone))
        painter.drawText(
            QRect(left, top, width, height),
            Qt.AlignmentFlag.AlignVCenter,
            metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width),
        )
        line = top + metrics.height()
        if note.reason:
            used = self._paint_reason(painter, option.font, QRect(left, line, width, 15), note)
            left, width = left + used, width - used
        if folder and width > (48 if note.reason else 24):
            small = mono(8.25)
            painter.setFont(small)
            painter.setPen(QColor(C.DIM if selected else C.FAINT))
            painter.drawText(
                QRect(left, line, width, QFontMetrics(small).height()),
                Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(small).elidedText(folder, Qt.TextElideMode.ElideMiddle, width),
            )
        icon_name, tone = KIND_ICONS.get(kind, KIND_ICONS["Modified"])
        icons.icon(icon_name, tone).paint(
            painter, QRect(rect.right() - kind_width - 4, rect.center().y() - 6, 13, 13)
        )
        painter.restore()

    @staticmethod
    def _paint_reason(painter, font: QFont, area: QRect, note: FileNote) -> int:
        """The first sign of a risk, and how many others there are. Returns its width."""
        font = QFont(font)
        font.setPixelSize(11)
        metrics = QFontMetrics(font)
        text = f"{note.reason} +{note.more}" if note.more else note.reason
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, area.width())
        painter.setFont(font)
        painter.setPen(QColor(C.AMBER))
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)
        return metrics.horizontalAdvance(text) + 10

    @staticmethod
    def _paint_findings(painter, rect: QRect, right: int, note: FileNote) -> int:
        """A flag with the number of places that break a rule of the user."""
        font = mono(8.25)
        text = f"{note.findings:,}"
        wide = QFontMetrics(font).horizontalAdvance(text)
        tone = {"error": "error", "warning": "warn"}.get(note.level, "signal")
        painter.setFont(font)
        painter.setPen(QColor(icons.tone_color(tone)))
        area = QRect(right - wide - 4, rect.top(), wide, rect.height())
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)
        place = QRect(area.left() - 15, rect.center().y() - 6, 12, 12)
        icons.icon("flag", tone).paint(painter, place)
        return wide + 25

    def sizeHint(self, option, index):
        info = index.data(ROLE_INFO)
        if isinstance(info, SectionRow):
            return QSize(200, self.HEAD)
        note = index.data(ROLE_STUDY)
        return QSize(200, 42 if info and (info[1] or (note and note.reason)) else 32)

    @classmethod
    def state_hit(cls, rect: QRect, point: QPoint) -> bool:
        return rect.left() <= point.x() <= rect.left() + cls.STATE_WIDTH


@dataclass(frozen=True)
class FileRow:
    path: str
    # empty when only the path is known
    kind: str = ""
    counts: tuple[int, int] | None = None
    binary: bool = False


class FileRowDelegate(QStyledItemDelegate):
    """One line per file: language, name, folder, changed lines and the kind of change."""

    HEIGHT = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.widths = (0, 0)

    def measure(self, rows):
        """The numbers of all rows form two columns."""
        metrics = QFontMetrics(mono(8.75))
        counts = [row.counts for row in rows if row.counts]
        self.widths = tuple(
            max((metrics.horizontalAdvance(f"+{c[side]:,}") for c in counts), default=0)
            for side in (0, 1)
        )

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        row = index.data(ROLE_INFO)
        if row is None:
            return super().paint(painter, option, index)
        rect, middle = option.rect, Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(C.HOVER))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        tag, color = file_tag(row.path, row.binary)
        chip = QRectF(rect.left() + 10, rect.center().y() - 7, 30, 16)
        paint_tag(painter, chip, tag, color)
        right = rect.right() - 12
        if row.kind:
            icon_name, tone = KIND_ICONS.get(row.kind, KIND_ICONS["Modified"])
            place = QRect(right - 12, rect.center().y() - 6, 13, 13)
            icons.icon(icon_name, tone).paint(painter, place)
        right -= 26
        painter.setFont(mono(8.75))
        if row.counts:
            sides = ((1, "+", C.ADDED), (0, "−", C.REMOVED))
            for side, sign, tone in sides:
                painter.setPen(QColor(tone))
                area = QRect(
                    right - self.widths[side], rect.top(), self.widths[side], rect.height()
                )
                text = f"{sign}{row.counts[side]:,}" if row.counts[side] else ""
                painter.drawText(area, middle | Qt.AlignmentFlag.AlignRight, text)
                right -= self.widths[side] + 12
        elif row.binary:
            painter.setPen(QColor(C.FAINT))
            area = QRect(right - 60, rect.top(), 60, rect.height())
            painter.drawText(area, middle | Qt.AlignmentFlag.AlignRight, "binary")
            right -= 72
        paint_path(painter, QRect(int(chip.right()) + 10, rect.top(), 0, rect.height()), right, row)
        painter.restore()


def paint_tag(painter: QPainter, area: QRectF, tag: str, tone: str):
    """The language of a file on a soft background in its color."""
    fill = QColor(shown(tone))
    fill.setAlpha(38)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(area, 3, 3)
    painter.setFont(mono(7, True))
    painter.setPen(QColor(shown(tone)))
    painter.drawText(area, Qt.AlignmentFlag.AlignCenter, tag)


def paint_path(painter: QPainter, area: QRect, right: int, row: FileRow):
    """The file name first, then its folder in a quiet color."""
    place, middle = PurePosixPath(row.path), Qt.AlignmentFlag.AlignVCenter
    font, small = mono(9.25), mono(8.25)
    metrics, room = QFontMetrics(font), right - area.left() - 10
    name = metrics.elidedText(place.name, Qt.TextElideMode.ElideMiddle, room)
    painter.setFont(font)
    painter.setPen(QColor(C.TEXT))
    painter.drawText(QRect(area.left(), area.top(), room, area.height()), middle, name)
    used = metrics.horizontalAdvance(name) + 14
    folder = "" if str(place.parent) == "." else str(place.parent)
    if folder and room - used > 40:
        painter.setFont(small)
        painter.setPen(QColor(C.FAINT))
        shown = QFontMetrics(small).elidedText(folder, Qt.TextElideMode.ElideLeft, room - used)
        left = area.left() + used
        painter.drawText(QRect(left, area.top() + 1, room - used, area.height()), middle, shown)


class FileList(QListWidget):
    """The files of a patch, to read and to copy their paths."""

    LIMIT = 1000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fileRows")
        self.rows: tuple[FileRow, ...] = ()
        self.setItemDelegate(FileRowDelegate(self))
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def show_rows(self, rows: tuple[FileRow, ...]):
        if rows == self.rows:
            return
        self.rows = rows
        self.itemDelegate().measure(rows)
        self.clear()
        for row in rows[: self.LIMIT]:
            item = QListWidgetItem(row.path)
            item.setData(ROLE_INFO, row)
            item.setToolTip(f"{row.path}\n{row.kind}" if row.kind else row.path)
            self.addItem(item)
        if len(rows) > self.LIMIT:
            item = QListWidgetItem(f"… {len(rows) - self.LIMIT:,} more")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addItem(item)

    def copy_paths(self):
        paths = [i.data(ROLE_INFO).path for i in self.selectedItems() if i.data(ROLE_INFO)]
        if paths:
            QApplication.clipboard().setText("\n".join(paths))

    def _menu(self, point: QPoint):
        if not self.selectedItems():
            return
        menu = QMenu(self)
        text = "Copy path" if len(self.selectedItems()) == 1 else "Copy paths"
        menu.addAction(icons.icon("copy"), f"{text}\tCtrl+C", self.copy_paths)
        menu.exec(self.viewport().mapToGlobal(point))
        menu.deleteLater()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_paths()
            return
        super().keyPressEvent(event)


class ReviewMeter(QWidget):
    """Segmented progress: one segment per file, lit when reviewed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total = 0
        self.done = 0
        self.setFixedHeight(4)

    def set_progress(self, done: int, total: int):
        self.done, self.total = done, total
        self.update()

    def paintEvent(self, event):
        if not self.total:
            return
        painter = QPainter(self)
        width = self.width()
        segments = min(self.total, max(1, width // 6))
        gap = 2 if segments > 1 else 0
        size = (width - gap * (segments - 1)) / segments
        lit = round(self.done * segments / self.total)
        for i in range(segments):
            color = C.ADDED if self.done == self.total else C.SIGNAL
            painter.fillRect(
                QRectF(i * (size + gap), 0, size, self.height()),
                QColor(color if i < lit else C.LINE_STRONG),
            )


class DropOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.icon, self.text = "patch", "Drop to review"
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(C.VOID)
        fill.setAlpha(215)
        painter.fillRect(self.rect(), fill)
        frame = QRectF(self.rect()).adjusted(18, 18, -18, -18)
        pen = QPen(QColor(C.SIGNAL), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 10, 10)
        center = self.rect().center()
        icons.icon(self.icon, "signal").paint(
            painter, QRect(center.x() - 28, center.y() - 70, 56, 56)
        )
        painter.setFont(mono(13, True))
        painter.setPen(QColor(C.TEXT))
        painter.drawText(
            QRect(0, center.y() - 4, self.width(), 30),
            Qt.AlignmentFlag.AlignCenter,
            self.text,
        )


class Notice(QWidget):
    """A word that appears over the code for a moment, such as when a search starts over."""

    SHOWN, FADE = 1000, 180

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._icon, self._text = "", ""
        self._font = QFont(UI_FAMILY)
        self._font.setPointSizeF(10.5)
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(self.FADE)
        self._fade.finished.connect(self._faded)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.SHOWN)
        self._timer.timeout.connect(self._leave)
        self.hide()

    def text(self) -> str:
        return self._text if self.isVisible() else ""

    def say(self, text: str, icon: str = ""):
        self._text, self._icon = text, icon
        wide = QFontMetrics(self._font).horizontalAdvance(text) + (26 if icon else 0) + 36
        room = self.parentWidget().rect()
        self.setGeometry((room.width() - wide) // 2, max(12, room.height() // 6), wide, 38)
        self._fade.stop()
        self._effect.setOpacity(1.0)
        self._timer.start()
        self.show()
        self.raise_()
        self.update()

    def clear(self):
        """What it says is about a view that is gone."""
        self._timer.stop()
        self._fade.stop()
        self.hide()

    def _leave(self):
        if not self.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration):
            self.hide()
            return
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _faded(self):
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(C.SIGNAL_LINE), 1))
        painter.setBrush(QColor(C.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        left = 18
        if self._icon:
            icons.icon(self._icon, "signal").paint(painter, QRect(16, 11, 16, 16))
            left += 24
        painter.setFont(self._font)
        painter.setPen(QColor(C.TEXT))
        painter.drawText(
            self.rect().adjusted(left, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, self._text
        )


class EmptyState(QWidget):
    open_requested = Signal()
    folder_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        outer = QVBoxLayout()
        outer.setContentsMargins(24, 24, 24, 24)
        frame.addLayout(outer, 1)
        self.status = StatusBanner()
        self.status.hide()
        frame.addWidget(self.status)
        outer.addStretch(3)
        column = QVBoxLayout()
        column.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(app_pixmap(72, self.devicePixelRatioF()))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Drop patches or ZIP")
        title.setObjectName("bigTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.open_button = QPushButton(icons.icon("folder-open", "void"), " Open")
        self.open_button.setObjectName("primary")
        hint(self.open_button, Hint("Open patches or a ZIP bundle", "open"))
        self.open_button.clicked.connect(self.open_requested)
        self.folder_button = QPushButton(icons.icon("folder"), " Open folder")
        hint(self.folder_button, Hint("Open every patch in a folder", "open_folder"))
        self.folder_button.clicked.connect(self.folder_requested)
        for button in (self.open_button, self.folder_button):
            buttons.addWidget(button)
        buttons.addStretch()
        column.addWidget(logo)
        column.addSpacing(6)
        column.addWidget(title)
        column.addSpacing(14)
        column.addLayout(buttons)
        outer.addLayout(column)
        outer.addStretch(4)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.CODE))
        painter.setPen(QPen(QColor(C.LINE_STRONG), 1, Qt.PenStyle.DashLine))
        below = self.status.height() if self.status.isVisible() else 0
        painter.drawRect(self.rect().adjusted(16, 16, -17, -17 - below))
        painter.end()

    def show_status(self, text: str, tone: str = "info"):
        self.status.set(text, tone)
        self.status.setVisible(bool(text))


def app_pixmap(size: int, scale: float = 1.0):
    from PySide6.QtGui import QIcon

    return QIcon(str(RESOURCES / "app.svg")).pixmap(QSize(size, size), scale)


class Card(QFrame):
    def __init__(self, title: str, icon_name: str, tone: str = "dim", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(icon_label(icon_name, tone))
        label = QLabel(title)
        label.setObjectName("cardTitle")
        head.addWidget(label)
        head.addStretch()
        self.head = head
        layout.addLayout(head)
        self.body = layout


def rich(text: str, object_name: str = "") -> QLabel:
    label = QLabel(inline_code(text))
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setOpenExternalLinks(False)
    if object_name:
        label.setObjectName(object_name)
    return label


def copy_button(text: str, label: str = "Copy") -> QPushButton:
    button = QPushButton(icons.icon("copy"), f" {label}")
    button.setObjectName("ghost")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: QApplication.clipboard().setText(text))
    return button


class NotesView(QScrollArea):
    """Shows the delivery report or format-patch message that came with a patch."""

    copy_commit = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.finished = False
        self.show_notes(None)

    @staticmethod
    def _todo_card(notes, left: bool = False) -> QFrame:
        tone = "warn" if notes.required else "dim"
        card = Card("Left to do" if left else "To do", "todo", tone)
        if left:
            card.setObjectName("todoCard")
        for item in notes.todo:
            row = QHBoxLayout()
            row.setSpacing(8)
            tone = {"required": "warn", "recommended": "signal"}.get(item.level, "dim")
            name = {"required": "alert", "recommended": "chevron-right"}.get(item.level, "info")
            row.addWidget(icon_label(name, tone, 14), 0, Qt.AlignmentFlag.AlignTop)
            column = QVBoxLayout()
            column.setSpacing(3)
            text = rich(item.text)
            if left and item.level == "required":
                text.setStyleSheet("font-size: 11pt;")
            column.addWidget(text)
            if item.detail:
                column.addWidget(rich(item.detail, "dim"))
            if item.command:
                command = QHBoxLayout()
                code = QLabel(item.command)
                code.setObjectName("mono")
                code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                code.setStyleSheet(f"color: {C.SIGNAL};")
                command.addWidget(code, 1)
                command.addWidget(copy_button(item.command))
                column.addLayout(command)
            row.addLayout(column, 1)
            card.body.addLayout(row)
        return card

    def show_left_to_do(self, notes):
        """The to-do list on top and in color, once everything else is done."""
        self.finished = True
        self.show_notes(notes)
        self.verticalScrollBar().setValue(0)

    def show_notes(self, notes):
        page = QWidget()
        page.setObjectName("notesPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        if not notes or not (notes.title or notes.commit or notes.summary or notes.todo):
            box = Card("No notes", "notes")
            for warning in notes.warnings if notes else ():
                box.body.addWidget(rich(warning, "dim"))
            layout.addWidget(box)
            layout.addStretch()
            self.setWidget(page)
            return
        head = QHBoxLayout()
        head.setSpacing(10)
        state_tone = {"done": "ok", "incomplete": "warn", "blocked": "error"}.get(
            notes.state, "dim"
        )
        state_icon = {"ok": "check-circle", "warn": "alert", "error": "x-circle"}.get(
            state_tone, "notes"
        )
        head.addWidget(icon_label(state_icon, state_tone, 20))
        title = rich(notes.title or notes.subject, "bigTitle")
        head.addWidget(title, 1)
        source = QLabel(notes.source)
        source.setObjectName("faint")
        head.addWidget(source, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        if notes.state_note:
            layout.addWidget(rich(notes.state_note, "dim"))
        if self.finished and notes.todo:
            layout.addWidget(self._todo_card(notes, left=True))
        if notes.summary:
            card = Card("What changed", "file-edit", "signal")
            for item in notes.summary:
                text = f"`{item.label}` {item.text}" if item.label else item.text
                row = QHBoxLayout()
                row.addWidget(
                    icon_label("chevron-right", "signal", 14), 0, Qt.AlignmentFlag.AlignTop
                )
                row.addWidget(rich(text), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.todo and not self.finished:
            layout.addWidget(self._todo_card(notes))
        if notes.problems:
            card = Card("Issues", "alert", "warn")
            for item in notes.problems:
                words = {"open": "open", "limitation": "not verified", "fixed": "fixed"}
                tone = {"open": "error", "limitation": "warn", "fixed": "ok"}.get(item.level, "dim")
                row = QHBoxLayout()
                tag = QLabel(words.get(item.level, item.level))
                tag.setObjectName("statusTag")
                tag.setStyleSheet(f"color: {icons.tone_color(tone)};")
                row.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
                text = item.text + (f"\n{item.detail}" if item.detail else "")
                row.addWidget(rich(text), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.checks:
            passed = sum(c.level == "passed" for c in notes.checks)
            card = Card(f"Checks  {passed}/{len(notes.checks)} passed", "shield-check", "ok")
            for item in notes.checks:
                if item.level == "passed" and len(notes.checks) > 6:
                    continue
                tone = {"passed": "ok", "failed": "error"}.get(item.level, "warn")
                name = {"passed": "check", "failed": "x"}.get(item.level, "alert")
                row = QHBoxLayout()
                row.addWidget(icon_label(name, tone, 14), 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(rich(item.text + (f": {item.detail}" if item.detail else "")), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.commit:
            card = Card("Commit message", "commit", "signal")
            copy = QPushButton(icons.icon("copy", "signal"), " Copy")
            copy.setObjectName("ghost")
            hint(copy, Hint("Copy commit message", "copy_commit"))
            copy.clicked.connect(self.copy_commit)
            card.head.addWidget(copy)
            box = QLabel(notes.commit)
            box.setObjectName("commitText")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setWordWrap(True)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card.body.addWidget(box)
            layout.addWidget(card)
        for warning in notes.warnings:
            layout.addWidget(rich(warning, "dim"))
        layout.addStretch()
        self.setWidget(page)


KIND_LETTERS = {"Added": "A", "Deleted": "D", "Renamed": "R", "Copied": "C", "Modified": "M"}


class CommitPanel(QWidget):
    """The message and file list for committing an applied patch."""

    commit_requested = Signal()
    copy_requested = Signal()
    SUBJECT_LIMIT = 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("commitPage")
        self._original = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        self.target = QLabel("")
        self.target.setObjectName("mono")
        self.target.setTextFormat(Qt.TextFormat.RichText)
        head.addWidget(self.target, 1)
        layout.addLayout(head)
        message_head = QHBoxLayout()
        label = QLabel("Message")
        label.setObjectName("cardTitle")
        message_head.addWidget(label)
        self.counter = QLabel("")
        self.counter.setObjectName("count")
        message_head.addWidget(self.counter)
        message_head.addStretch()
        self.reset = QPushButton(icons.icon("undo"), " Use report message")
        self.reset.setObjectName("ghost")
        self.reset.setToolTip("Restore the message from the delivery report")
        self.reset.clicked.connect(lambda: self.editor.setPlainText(self._original))
        self.copy = QPushButton(icons.icon("copy", "signal"), " Copy")
        self.copy.setObjectName("ghost")
        hint(self.copy, Hint("Copy the commit message", "copy_commit"))
        self.copy.clicked.connect(self.copy_requested)
        message_head.addWidget(self.reset)
        message_head.addWidget(self.copy)
        layout.addLayout(message_head)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("commitEditor")
        self.editor.setPlaceholderText(
            "Summary on the first line\n\nDetails after a blank line, if the summary is not enough."
        )
        self.editor.setTabChangesFocus(True)
        self.editor.setMinimumHeight(110)
        self.editor.textChanged.connect(self._count)
        layout.addWidget(self.editor, 2)
        self.problem = QLabel("")
        self.problem.setObjectName("commitProblem")
        self.problem.setWordWrap(True)
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.problem.hide()
        layout.addWidget(self.problem)
        files_head = QHBoxLayout()
        self.files_title = QLabel("Files")
        self.files_title.setObjectName("cardTitle")
        files_head.addWidget(self.files_title)
        files_head.addStretch()
        layout.addLayout(files_head)
        self.files = QLabel("")
        self.files.setObjectName("commitFiles")
        self.files.setTextFormat(Qt.TextFormat.RichText)
        self.files.setWordWrap(True)
        self.files.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.files.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.files)
        layout.addWidget(scroll, 1)
        bottom = QHBoxLayout()
        self.result = QLabel("")
        self.result.setObjectName("dim")
        self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bottom.addWidget(self.result, 1)
        self.button = QPushButton(icons.icon("commit", "signal"), " Commit")
        hint(self.button, Hint("Commit the applied files", "apply"))
        self.button.clicked.connect(self.commit_requested)
        bottom.addWidget(self.button)
        layout.addLayout(bottom)
        self._count()

    def set_message(self, text: str):
        self._original = text
        self.editor.setPlainText(text)
        self.reset.setVisible(bool(text))

    def message(self) -> str:
        return self.editor.toPlainText()

    def _count(self):
        subject = self.message().strip().split("\n", 1)[0].strip() if self.message().strip() else ""
        size = len(subject)
        color = C.AMBER if size > self.SUBJECT_LIMIT else C.DIM
        self.counter.setText(
            f'<span style="color:{color}">{size}/{self.SUBJECT_LIMIT}</span>' if size else ""
        )
        self.reset.setEnabled(bool(self._original) and self.message() != self._original)

    def set_target(self, repository: str, branch: str = "", upstream: str = ""):
        if not repository:
            self.target.setText(f'<span style="color:{C.FAINT}">No repository selected</span>')
            return
        parts = [f'<span style="color:{C.TEXT}">{html.escape(repository)}</span>']
        if branch:
            parts.append(f'<span style="color:{C.SIGNAL}">{html.escape(branch)}</span>')
        if upstream:
            parts.append(f'<span style="color:{C.FAINT}">→ {html.escape(upstream)}</span>')
        self.target.setText("&nbsp;&nbsp;".join(parts))

    def show_files(self, rows: list[tuple[str, str]], marks: dict[str, str] | None = None):
        """rows: (kind, path). marks: path → short note shown after the path."""
        marks = marks or {}
        colors = {"A": C.ADDED, "D": C.REMOVED, "R": C.AMBER, "C": C.AMBER, "M": C.SIGNAL}
        lines = []
        for kind, path in rows[:400]:
            letter = KIND_LETTERS.get(kind, kind[:1])
            note = marks.get(path, "")
            suffix = (
                f'&nbsp;&nbsp;<span style="color:{C.AMBER}">{html.escape(note)}</span>'
                if note
                else ""
            )
            lines.append(
                f'<span style="color:{colors.get(letter, C.DIM)}; font-weight:700">{letter}</span>'
                f"&nbsp;&nbsp;{html.escape(path)}{suffix}"
            )
        if len(rows) > 400:
            lines.append(f'<span style="color:{C.FAINT}">… {len(rows) - 400:,} more</span>')
        self.files.setText(
            f"<div style=\"font-family:'{MONO_FAMILY}'; line-height:150%\">"
            + "<br>".join(lines)
            + "</div>"
        )
        self.files_title.setText(f"Files  {len(rows)}")

    def show_problem(self, text: str, tone: str = "warn"):
        self.problem.setText(text)
        self.problem.setProperty("tone", tone)
        self.problem.style().unpolish(self.problem)
        self.problem.style().polish(self.problem)
        self.problem.setVisible(bool(text))

    def show_result(self, text: str):
        self.result.setText(text)
