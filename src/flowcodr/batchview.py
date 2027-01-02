"""The overview of Patch all: every patch, every build and the time until the window closes."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .buildmodel import Mode
from .buildpage import length, progress_words, state_words
from .components import (
    ElidedLabel,
    IconLabel,
    ProjectDots,
    StatusBanner,
    StepTrack,
    brief,
    rule,
)
from .storage import path_key
from .theme import C

CLOSE_SECONDS = 5
STEPS = ("Apply", "Commit", "Push")
TICK = 40
# every so many ticks the rows are read again
READ_EVERY = 4
WIDTH = 1080
ENDED = ("done", "failed", "skipped")
STATES = {
    "waiting": ("ring", "dim"),
    "active": ("ring", "signal"),
    "done": ("check-circle", "ok"),
    "failed": ("x-circle", "error"),
    "skipped": ("skip", "warn"),
    "todo": ("alert", "warn"),
}


@dataclass(eq=False)
class Entry:
    """A patch, or a repository that is built at the end. It outlives the tab of the patch."""

    title: str
    place: str = ""
    tab: object = None
    root: str = ""
    state: str = "waiting"
    note: str = ""
    # what has to be looked at, although it worked
    todo: str = ""
    steps: dict[str, str] = field(default_factory=dict)
    modes: tuple[str, ...] = ()
    started: float = 0.0
    seconds: float = 0.0
    share: float = 0.0
    row: Row | None = None

    def begin(self):
        if not self.started:
            self.started = time.monotonic()

    def end(self, state: str, note: str = ""):
        self.state, self.note = state, note
        if self.started and not self.seconds:
            self.seconds = time.monotonic() - self.started

    @property
    def spent(self) -> float:
        if self.seconds or not self.started:
            return self.seconds
        return time.monotonic() - self.started if self.state == "active" else 0.0


def even(font: QFont) -> QFont:
    """Digits of the same width, so a running number does not shake."""
    font = QFont(font)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


class ProgressRing(QWidget):
    """How far everything is. At the end it counts the seconds until the window closes."""

    SIZE = 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.value = self._shown = 0.0
        self.tone, self.text, self.icon = "signal", "", ""
        self.digits = even(self.font())
        self.digits.setPointSizeF(13)
        self.digits.setWeight(QFont.Weight.DemiBold)

    def show_value(self, value: float, tone: str, text: str = "", icon: str = ""):
        self.value, self.tone, self.text, self.icon = value, tone, text, icon
        self.setAccessibleName(text or f"{round(value * 100)} percent")

    def jump(self, value: float):
        self.value = self._shown = value

    def tick(self):
        gap = self.value - self._shown
        self._shown = self.value if abs(gap) < 0.002 else self._shown + gap * 0.25
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(4, 4, self.SIZE - 8, self.SIZE - 8)
        color = QColor(icons.tone_color(self.tone))
        painter.setPen(QPen(QColor(C.LINE), 5))
        painter.drawEllipse(area)
        painter.setPen(QPen(color, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self._shown > 0:
            painter.drawArc(area, 90 * 16, -round(360 * 16 * min(1.0, self._shown)))
        if self.icon:
            image = icons.pixmap(self.icon, self.tone, 28, self.devicePixelRatioF())
            corner = (self.SIZE - 28) // 2
            painter.drawPixmap(corner, corner, image)
            return
        painter.setFont(self.digits)
        painter.setPen(QColor(C.TEXT))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)


class StageTrack(QWidget):
    """The steps of one patch as connected points, below the names of the columns."""

    COLUMN = 72

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: tuple[str, ...] = STEPS
        self.steps: dict[str, str] = {}
        self.frame = 0
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        return QSize(self.COLUMN * len(self.names), 24)

    def set_names(self, names: tuple[str, ...]):
        if names != self.names:
            self.names = names
            self.updateGeometry()

    def set_steps(self, steps: dict[str, str]):
        if steps == self.steps:
            return
        self.steps = dict(steps)
        words = ", ".join(f"{name}: {steps.get(name, 'open')}" for name in self.names)
        self.setAccessibleName(words)
        self.update()

    def turn(self, frame: int):
        if "active" in self.steps.values():
            self.frame = frame
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale, middle = self.devicePixelRatioF(), self.height() // 2
        before = ""
        for i, name in enumerate(self.names):
            state = self.steps.get(name, "open")
            left = i * self.COLUMN + self.COLUMN // 2 - 8
            if i:
                through = before == "done" and state in ("done", "active", "failed")
                painter.setPen(QPen(QColor(C.ADDED if through else C.LINE_STRONG), 2))
                painter.drawLine(left - self.COLUMN + 22, middle, left - 6, middle)
            if state == "active":
                frame = icons.spinner("signal", 16, scale)[self.frame % icons.SPINNER_FRAMES]
                painter.drawPixmap(left, middle - 8, frame)
            elif state == "none":
                painter.setPen(QPen(QColor(C.LINE_STRONG), 2))
                painter.drawLine(left + 5, middle, left + 11, middle)
            else:
                image = icons.pixmap(*StepTrack.ICONS[state], 16, scale)
                painter.drawPixmap(left, middle - 8, image)
            before = state


class StateIcon(IconLabel):
    """The state of a row. It turns while the row is at work."""

    frame = -1

    def paintEvent(self, event):
        if self.frame < 0:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        frames = icons.spinner("signal", 16, self.devicePixelRatioF())
        painter.drawPixmap(0, 0, frames[self.frame % icons.SPINNER_FRAMES])


class Row(QWidget):
    """One line of the overview. A click opens the patch or the builds behind it."""

    opened = Signal(object)

    def __init__(self, entry: Entry, track: QWidget):
        super().__init__()
        self.entry, self.track = entry, track
        self.setObjectName("batchRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(48)
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 0, 8, 0)
        line.setSpacing(12)
        self.icon = StateIcon()
        line.addWidget(self.icon)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch()
        self.name = ElidedLabel(entry.title, Qt.TextElideMode.ElideMiddle)
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setToolTip(entry.title)
        self.line = ElidedLabel(entry.place)
        self.line.setObjectName("batchLine")
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self.name)
        self.dots = ProjectDots()
        below = QHBoxLayout()
        below.setSpacing(4)
        below.addWidget(self.dots)
        below.addWidget(self.line, 1)
        words.addLayout(below)
        words.addStretch()
        line.addLayout(words, 1)
        line.addWidget(track)
        self.time = QLabel()
        self.time.setObjectName("batchTime")
        self.time.setFont(even(self.time.font()))
        self.time.setFixedWidth(64)
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.time)
        # its place stays free, so nothing moves when it appears
        place = QWidget()
        place.setFixedWidth(76)
        holder = QHBoxLayout(place)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addStretch()
        self.button = QPushButton("Show")
        self.button.setObjectName("batchShow")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(lambda: self.opened.emit(self.entry))
        self.button.hide()
        holder.addWidget(self.button)
        line.addWidget(place)

    def show_entry(self, reachable: bool):
        entry = self.entry
        state = "todo" if entry.todo and entry.state == "done" else entry.state
        if state != "active":
            self.icon.frame = -1
        self.icon.show_icon(*STATES[state])
        note = entry.todo or entry.note
        text = f"{entry.place}: {note}" if entry.place and note else entry.place or note
        if text != self.line.text():
            self.line.setText(text)
            self.line.setToolTip(text)
        self._mark(state)
        spent = entry.spent
        self.time.setText(length(spent) if spent >= 0.5 else "")
        self.button.setVisible(reachable and state in ("failed", "skipped", "todo"))
        self.button.setToolTip("Show the errors" if state == "failed" else "Show the patch")
        self.setProperty("reachable", reachable)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if reachable else Qt.CursorShape.ArrowCursor
        )
        self.setAccessibleName(f"{entry.title}, {text}")

    def _mark(self, state: str):
        for widget in (self.line, self.button):
            if widget.property("state") != state:
                widget.setProperty("state", state)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

    def turn(self, frame: int):
        if self.entry.state == "active":
            self.icon.frame = frame
            self.icon.update()
            if isinstance(self.track, StageTrack):
                self.track.turn(frame)

    def mouseReleaseEvent(self, event):
        inside = self.rect().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and inside and self.property("reachable"):
            self.opened.emit(self.entry)


class BatchView(QWidget):
    """The page behind the tab Patch all."""

    changed = Signal()
    stop_wanted = Signal()
    close_wanted = Signal()
    patch_wanted = Signal(object)
    build_wanted = Signal(str)
    # the time is up
    expired = Signal()

    def __init__(self, host):
        super().__init__(host.stack)
        self.host = host
        self.setObjectName("batchPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.entries: list[Entry] = []
        self.builds: dict[str, Entry] = {}
        self.names: tuple[str, ...] = STEPS
        self.batch: dict | None = None
        self.over = False
        self.stopped = False
        self._settled = False
        self._kept = False
        self._message = ""
        self._progress = 0.0
        self._frame = 0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(TICK)
        self._timer.timeout.connect(self._tick)
        self._build()

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._column(self._build_head()))
        layout.addWidget(rule())
        body = QWidget()
        body.setObjectName("batchBody")
        self.list = QVBoxLayout(body)
        self.list.setContentsMargins(0, 8, 0, 16)
        self.list.setSpacing(0)
        self.patch_rows = QVBoxLayout()
        self.patch_rows.setSpacing(0)
        self.list.addWidget(self._build_columns())
        self.list.addLayout(self.patch_rows)
        self.build_heading = QLabel("Builds")
        self.build_heading.setObjectName("section")
        self.build_heading.setContentsMargins(12, 20, 0, 6)
        self.build_heading.hide()
        self.list.addWidget(self.build_heading)
        self.build_rows = QVBoxLayout()
        self.build_rows.setSpacing(0)
        self.list.addLayout(self.build_rows)
        self.list.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self._column(body))
        layout.addWidget(self.scroll, 1)
        self.status = StatusBanner(self)
        layout.addWidget(self.status)

    @staticmethod
    def _column(inner: QWidget) -> QWidget:
        """Lines across a whole wide screen are hard to follow."""
        outer = QWidget()
        row = QHBoxLayout(outer)
        row.setContentsMargins(24, 0, 24, 0)
        inner.setMaximumWidth(WIDTH)
        row.addStretch(1)
        row.addWidget(inner, 1000)
        row.addStretch(1)
        return outer

    def _build_head(self) -> QWidget:
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 20, 8, 20)
        row.setSpacing(20)
        self.ring = ProgressRing()
        row.addWidget(self.ring)
        words = QVBoxLayout()
        words.setSpacing(8)
        words.addStretch()
        self.title = QLabel()
        self.title.setObjectName("batchTitle")
        words.addWidget(self.title)
        counts = QHBoxLayout()
        counts.setSpacing(16)
        self.counts: dict[str, QLabel] = {}
        for key in ("done", "active", "waiting", "failed", "skipped"):
            place, label = QWidget(), QLabel()
            label.setObjectName("batchCount")
            label.setFont(even(label.font()))
            pair = QHBoxLayout(place)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(6)
            pair.addWidget(IconLabel(*STATES[key], 14))
            pair.addWidget(label)
            self.counts[key] = label
            counts.addWidget(place)
        counts.addStretch()
        words.addLayout(counts)
        words.addStretch()
        row.addLayout(words, 1)
        self.stop_button = QPushButton(icons.icon("stop", "error"), " Stop")
        self.stop_button.setToolTip("Finish what is started and leave the rest")
        self.stop_button.clicked.connect(self._stop)
        self.keep_button = QPushButton("Keep open")
        self.keep_button.setToolTip("Keep open (Esc)")
        self.keep_button.clicked.connect(self.keep_open)
        self.close_button = QPushButton(icons.icon("check", "void"), " Close")
        self.close_button.setObjectName("finish")
        self.close_button.setProperty("ready", True)
        self.close_button.clicked.connect(self.close_wanted)
        for button in (self.stop_button, self.keep_button, self.close_button):
            row.addWidget(button)
        return head

    def _build_columns(self) -> QWidget:
        """The names above the steps, once for all rows."""
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(12, 4, 8, 4)
        row.setSpacing(12)
        label = QLabel("Patches")
        label.setObjectName("section")
        row.addWidget(label, 1)
        self.heads = QHBoxLayout()
        self.heads.setSpacing(0)
        row.addLayout(self.heads)
        clock = QLabel("Time")
        clock.setObjectName("section")
        clock.setFixedWidth(64)
        clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        row.addWidget(clock)
        place = QWidget()
        place.setFixedWidth(76)
        row.addWidget(place)
        self._name_columns()
        return line

    def _name_columns(self):
        while self.heads.count():
            self.heads.takeAt(0).widget().deleteLater()
        for name in self.names:
            label = QLabel(name)
            label.setObjectName("section")
            label.setFixedWidth(StageTrack.COLUMN)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.heads.addWidget(label)

    # the run

    def begin(self, tabs: list, left_out: list[tuple[object, str]]):
        """Show what is going to happen, before the first patch starts."""
        for layout in (self.patch_rows, self.build_rows):
            while layout.count():
                layout.takeAt(0).widget().deleteLater()
        self.entries, self.builds = [], {}
        self.batch = None
        self.over = self.stopped = self._settled = self._kept = False
        self._message = ""
        self._progress = 0.0
        self.ring.jump(0.0)
        self.build_heading.hide()
        self.names = STEPS
        if any(self.host.builds.tests(tab.patch_root(), True) for tab in tabs):
            self.names = ("Test", *STEPS)
        self._name_columns()
        for tab in tabs:
            self._add_patch(tab)
        for tab, reason in left_out:
            self._add_patch(tab).end("skipped", f"Left out, {reason}")
        self.status.set("Starting", "busy")
        self._timer.start()
        self.refresh()

    def _add_patch(self, tab) -> Entry:
        root = tab.patch_root()
        entry = Entry(tab.title(), Path(root).name if root else "", tab, root)
        track = StageTrack()
        track.set_names(self.names)
        entry.row = Row(entry, track)
        entry.row.opened.connect(self._open)
        self._show_projects(entry)
        self.entries.append(entry)
        self.patch_rows.addWidget(entry.row)
        return entry

    def _add_build(self, root: str) -> Entry:
        entry = Entry(Path(root).name, root=root, note="Waiting")
        entry.row = Row(entry, StepTrack())
        entry.row.opened.connect(self._open)
        self._show_projects(entry)
        self.builds[path_key(root)] = entry
        self.build_rows.addWidget(entry.row)
        self.build_heading.show()
        return entry

    def _show_projects(self, entry: Entry):
        found = self.host.projects.of(entry.root) if entry.root else ()
        entry.row.dots.show_projects(found)

    def projects_changed(self):
        for entry in (*self.entries, *self.builds.values()):
            self._show_projects(entry)

    def finished(self, message: str):
        """The last patch is through. Builds may still run."""
        self._message = message
        self.refresh()

    def settle(self):
        """The finished patches are closed, so from here on only builds are left."""
        self._settled = True
        self.refresh()

    def remind(self, tab) -> bool:
        """A report asks for something that nobody has done yet."""
        entry = next((e for e in self.entries if e.tab is tab), None)
        if entry is None:
            return False
        entry.todo = "required to-do left"
        self.refresh()
        return True

    def _stop(self):
        self.stopped = True
        self.stop_button.setEnabled(False)
        self.stop_wanted.emit()

    # reading the state

    def refresh(self):
        tabs = self.host.tabs()
        for entry in self.entries:
            self._read_patch(entry, tabs)
            entry.row.track.set_steps(entry.steps)
            entry.row.show_entry(entry.tab in tabs)
        self._read_builds()
        for entry in self.builds.values():
            entry.row.show_entry(True)
        over = self._settled and not self.host.builds.active()
        if over != self.over:
            self.over = over
            if over:
                self._finish()
            else:
                # something is built again, so the end is open again
                self._timer.start()
        self._show_head()
        self.changed.emit()

    def _read_patch(self, entry: Entry, tabs: list):
        batch, tab = self.batch, entry.tab
        there = tab in tabs
        if entry.state in ("done", "skipped") or batch is None:
            return
        if entry.state == "failed":
            # repaired by hand meanwhile
            if there and tab.nothing_left():
                self._read_steps(entry, True)
                entry.end("done")
            return
        if tab in batch["done"]:
            self._read_steps(entry, True)
            entry.end("done")
        elif tab in batch["reasons"]:
            state, reason = batch["reasons"][tab]
            if there and (entry.started or state == "failed"):
                self._read_steps(entry, True)
            entry.end(state, reason)
        elif not there:
            entry.end("skipped", "closed")
        elif tab in batch["active"] or tab.busy():
            entry.begin()
            entry.state = "active"
            entry.note = brief(tab.status.label.text()).rstrip("…")
            self._read_steps(entry)
        else:
            entry.state, entry.note = "waiting", ""

    def _read_steps(self, entry: Entry, last: bool = False):
        steps = dict(entry.tab.steps())
        if "Build" in steps and "Build" not in self.names:
            # a repository that is built before each commit
            at = self.names.index("Commit")
            self.names = (*self.names[:at], "Build", *self.names[at:])
            self._name_columns()
            for other in self.entries:
                other.row.track.set_names(self.names)
        if last:
            steps = {name: steps.get(name, "none") for name in self.names}
            steps = {n: "none" if s in ("open", "active") else s for n, s in steps.items()}
        entry.steps = steps

    def _read_builds(self):
        builds = self.host.builds
        for root, modes, _ in builds.due.values():
            self._watch(root, "waiting", modes)
        for ticket in builds.waiting:
            if not ticket.test:
                self._watch(ticket.root, "waiting", ticket.order.modes)
        ticket = builds.running
        if ticket is not None and not ticket.test:
            entry = self._watch(ticket.root, "active", ticket.order.modes)
            if entry is not None:
                entry.begin()
                words, state = [state_words(ticket.state)], ticket.state
                words += [progress_words(state)] if progress_words(state) else []
                if state.errors:
                    words.append("1 error" if state.errors == 1 else f"{state.errors} errors")
                entry.note = ", ".join(words)
                entry.share = max(0, state.step - 1) / state.steps if state.steps else 0.0
                self._show_modes(entry, max(0, state.step - 1), "active")

    def _watch(self, root: str, state: str, modes: tuple[str, ...]) -> Entry | None:
        entry = self.builds.get(path_key(root))
        if entry is None:
            known = any(e.root and path_key(e.root) == path_key(root) for e in self.entries)
            if not known:
                return None
            entry = self._add_build(root)
        if entry.state in ENDED:
            entry.started = entry.seconds = entry.share = 0.0
            entry.modes = ()
        if entry.state != state:
            entry.state, entry.note = state, "Waiting"
        if modes != entry.modes:
            entry.modes = modes
            self._show_modes(entry, 0, "open")
        return entry

    @staticmethod
    def _show_modes(entry: Entry, at: int, state: str):
        """Every configuration that is built, one after the other."""
        steps = []
        for i, key in enumerate(entry.modes):
            steps.append((str(Mode.parse(key)), "done" if i < at else state if i == at else "open"))
        entry.row.track.set_steps(steps)
        entry.row.track.setVisible(bool(steps))

    def build_finished(self, ticket, report):
        entry = self.builds.get(path_key(ticket.root))
        if ticket.test or entry is None:
            return
        failed = not report.ok and report.stopped != "cancelled"
        entry.end("done" if report.ok else "failed" if failed else "skipped", report.summary)
        entry.seconds = report.seconds or entry.seconds
        if report.ok:
            self._show_modes(entry, len(entry.modes), "done")
        else:
            names = [str(Mode.parse(key)) for key in entry.modes]
            at = names.index(report.failed_mode) if report.failed_mode in names else 0
            self._show_modes(entry, at, "failed" if failed else "open")
        self.refresh()

    # the head

    def _numbers(self) -> dict[str, int]:
        found = dict.fromkeys(self.counts, 0)
        for entry in self.entries:
            found[entry.state] += 1
        return found

    def _share(self) -> float:
        """Patches count with their steps, and every build counts like a patch."""
        total = done = 0.0
        for entry in self.entries:
            total += 1
            if entry.state in ENDED:
                done += 1
            elif entry.state == "active":
                states = [entry.steps.get(name, "open") for name in self.names]
                done += min(0.9, (states.count("done") + 0.4) / len(states))
        for entry in self.builds.values():
            total += 1
            done += 1 if entry.state in ENDED else entry.share
        return done / total if total else 0.0

    @property
    def trouble(self) -> bool:
        return any(e.state != "done" or e.todo for e in (*self.entries, *self.builds.values()))

    @property
    def broken(self) -> tuple[int, int]:
        """How many patches and builds failed."""
        return tuple(
            sum(e.state == "failed" for e in entries)
            for entries in (self.entries, self.builds.values())
        )

    @property
    def counting(self) -> bool:
        return self._clock.isValid()

    def _headline(self) -> str:
        if not self.over:
            if self.stopped:
                return "Stopping"
            return "Building" if self._settled else "Patching"
        patches, builds = self.broken
        words = []
        if patches:
            words.append("1 patch" if patches == 1 else f"{patches} patches")
        if builds:
            words.append("1 build" if builds == 1 else f"{builds} builds")
        if words:
            return f"{' and '.join(words)} failed"
        return "Stopped" if self.stopped else "Done"

    def _show_head(self):
        if not self.counting:
            self.title.setText(self._headline())
        numbers = self._numbers()
        words = {
            "done": "done",
            "active": "running",
            "waiting": "waiting",
            "failed": "failed",
            "skipped": "left out",
        }
        for key, label in self.counts.items():
            shown = bool(numbers[key]) or key == "done"
            if key in ("active", "waiting") and not self.over:
                # these change all the time, so their place stays
                shown = True
            label.setText(f"{numbers[key]} {words[key]}")
            label.parentWidget().setVisible(shown)
        for button, shown in (
            (self.stop_button, not self.over),
            (self.keep_button, self.counting),
            (self.close_button, self.over),
        ):
            button.setVisible(shown)
        self.stop_button.setEnabled(not self.stopped or self._settled)
        last = not self.host.tabs()
        back = last and self.host.returns
        self.close_button.setText(" Back" if back else " Close")
        self.close_button.setToolTip(
            "Back to where you were" if back else f"Close {'FlowCodr' if last else 'the overview'}"
        )
        if self.counting:
            return
        patches, builds = self.broken
        if self.over:
            left = any(e.state == "skipped" or e.todo for e in self.entries)
            tone = "error" if patches or builds else "warn" if left or self.stopped else "ok"
            icon = {"error": "x", "warn": "alert", "ok": "check"}[tone]
            self.ring.show_value(1.0, tone, icon=icon)
            return
        # a new build must not turn the ring back
        self._progress = max(self._progress, min(0.99, self._share()))
        tone = "error" if patches or builds else "signal"
        self.ring.show_value(self._progress, tone, f"{int(self._progress * 100)}%")
        self._show_work()

    def _show_work(self):
        active = [e for e in (*self.entries, *self.builds.values()) if e.state == "active"]
        if active:
            first = active[0]
            self.status.work(f"{first.title}: {first.note}" if first.note else first.title)
        elif self._settled:
            self.status.work("Waiting for the build")

    def _finish(self):
        words = [self._message]
        if self.builds:
            built = sum(e.state == "done" for e in self.builds.values())
            noun = "build" if len(self.builds) == 1 else "builds"
            words.append(f"{built} of {len(self.builds)} {noun} succeeded")
        tone = "error" if any(self.broken) else "warn" if self.trouble else "ok"
        self.status.set(", ".join(words), tone)
        self.close_button.setProperty("ready", not self.trouble)
        self.close_button.setIcon(icons.icon("x") if self.trouble else icons.icon("check", "void"))
        self.close_button.style().unpolish(self.close_button)
        self.close_button.style().polish(self.close_button)
        failed = [e for e in (*self.entries, *self.builds.values()) if e.state == "failed"]
        if failed:
            # after the layout, so that a row that has just come has its place
            QTimer.singleShot(0, self, lambda: self._show_row(failed[-1]))
        self._start_closing()

    def _show_row(self, entry: Entry):
        if entry in (*self.entries, *self.builds.values()):
            self.scroll.ensureWidgetVisible(entry.row, 0, 16)

    # closing

    def _start_closing(self):
        """Only if everything worked and nothing else is open."""
        wanted = self.host.option("close_after_all") and not self._kept
        if self.host.returns:
            # the window was open before the patches came, so it stays
            return
        if self.over and wanted and not self.trouble and self.host.nothing_open():
            self._clock.start()
            self._timer.start()
            self.keep_button.setFocus()
            self._count_down()

    def keep_open(self):
        self._kept = True
        if self.counting:
            self._clock.invalidate()
            self._show_head()
            self.changed.emit()

    def _count_down(self):
        free = self.isVisible() and QApplication.activeModalWidget() is None and self.host.idle()
        if not self.host.nothing_open():
            self.keep_open()
            return
        if not free:
            # nobody sees it, so it starts over
            self._clock.restart()
        left = CLOSE_SECONDS - self._clock.elapsed() / 1000
        if left <= 0:
            self._clock.invalidate()
            self._timer.stop()
            self.expired.emit()
            return
        number = math.ceil(left)
        self.title.setText(f"Closing in {number} {'second' if number == 1 else 'seconds'}")
        self.ring.show_value(left / CLOSE_SECONDS, "ok", str(number))

    # events

    def _tick(self):
        self._frame += 1
        self.ring.tick()
        for entry in (*self.entries, *self.builds.values()):
            entry.row.turn(self._frame)
        if self.counting:
            self._count_down()
        elif not self.over:
            if self._frame % READ_EVERY == 0:
                self.refresh()
        elif self.ring._shown == self.ring.value:
            self._timer.stop()

    def _open(self, entry: Entry):
        self.keep_open()
        if entry.tab is None:
            self.build_wanted.emit(entry.root)
        else:
            self.patch_wanted.emit(entry.tab)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.counting:
            self.keep_open()
        else:
            super().keyPressEvent(event)

    def state(self) -> tuple[str, str]:
        """The icon and its tone for the tab."""
        if not self.over:
            return "bolt", "signal"
        if any(self.broken):
            return "x-circle", "error"
        return ("alert", "warn") if self.trouble else ("check-circle", "ok")
