"""What a build found: its problems with the code around them, and its output."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QPainter,
    QSyntaxHighlighter,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import buildlog, icons
from .buildlog import Problem
from .buildmodel import Report
from .components import ROLE_INFO, ElidedLabel, IconLabel, mono
from .diff import MAX_LINES, MAX_SYNTAX_BYTES, Line, display_text, highlighted, utf16_length
from .jobs import Job
from .lookup import MAX_SOURCE_BYTES, source_text
from .theme import C
from .widgets import CodeEditor

KINDS = {"error": ("x-circle", "error"), "warning": ("alert", "warn")}
SHOWN = 500


class ProblemDelegate(QStyledItemDelegate):
    """The message on one line, below it the file, the line and the code of the message."""

    HEIGHT = 46
    # what is left and right of the text
    MARGIN = 50

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        problem = index.data(ROLE_INFO)
        if problem is None:
            return super().paint(painter, option, index)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        icon = icons.icon(*KINDS.get(problem.kind, KINDS["warning"]))
        icon.paint(painter, QRect(rect.left() + 12, rect.top() + 7, 16, 16))
        left, room = rect.left() + 38, rect.width() - self.MARGIN
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(C.TEXT))
        text = option.fontMetrics.elidedText(problem.text, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRect(left, rect.top() + 5, room, 20), middle, text)
        small = mono(8.5)
        metrics = QFontMetrics(small)
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        code = metrics.horizontalAdvance(problem.code)
        where = metrics.elidedText(
            problem.where, Qt.TextElideMode.ElideMiddle, max(60, room - code - 14)
        )
        line = QRect(left, rect.top() + 24, room, 16)
        painter.drawText(line, middle, where)
        painter.setPen(QColor(C.FAINT))
        painter.drawText(line, middle | Qt.AlignmentFlag.AlignRight, problem.code)
        painter.restore()


class ProblemsView(QWidget):
    """Errors and warnings at the left, the code of the selected one at the right."""

    open_requested = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.empty = QWidget()
        self.empty.setObjectName("placeholder")
        column = QVBoxLayout(self.empty)
        column.addStretch()
        self.empty_icon = IconLabel("hammer", "faint", 36)
        self.empty_text = QLabel()
        self.empty_text.setObjectName("dim")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(8)
        column.addWidget(self.empty_text)
        column.addStretch()
        self.stack.addWidget(self.empty)
        self.list = QListWidget()
        self.list.setObjectName("places")
        self.list.setItemDelegate(ProblemDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName("Problems")
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.currentItemChanged.connect(self._picked)
        self.list.itemDoubleClicked.connect(lambda *_: self.open_current())
        side = QWidget()
        side.setObjectName("content")
        right = QVBoxLayout(side)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        head = QWidget()
        head.setObjectName("fileBar")
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 6, 8, 6)
        self.file = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.file.setObjectName("fileTitle")
        self.file.setTextFormat(Qt.TextFormat.PlainText)
        self.editor_button = QToolButton()
        self.editor_button.setIcon(icons.icon("code"))
        self.editor_button.setIconSize(QSize(16, 16))
        self.editor_button.setToolTip("Open in editor (Ctrl+E)")
        self.editor_button.setAccessibleName("Open in editor")
        self.editor_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.editor_button.clicked.connect(self.open_current)
        row.addWidget(self.file, 1)
        row.addWidget(self.editor_button)
        right.addWidget(head)
        self.message = QLabel()
        self.message.setObjectName("problemText")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Maximum)
        right.addWidget(self.message)
        self.code = CodeEditor()
        self.code.setAccessibleName("Code")
        right.addWidget(self.code, 1)
        self.rest = QWidget()
        self.rest.setObjectName("content")
        right.addWidget(self.rest, 1)
        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setHandleWidth(1)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.list)
        self.body.addWidget(side)
        self.body.setStretchFactor(1, 1)
        self._moved = False
        self.body.splitterMoved.connect(self._splitter_moved)
        self.stack.addWidget(self.body)
        self.problems: list[Problem] = []
        # where the text of a file comes from. A test looks at the patched files
        self.loader: Callable[[str], bytes | None] = from_disk
        self._job: Job | None = None
        self._texts: dict[str, tuple[Line, ...] | None] = {}
        self.say("No build yet")

    def say(self, text: str, icon: str = "hammer", tone: str = "faint"):
        """Nothing to list, only a few words."""
        self.problems = []
        self.list.clear()
        self.empty_text.setText(text)
        self.empty_icon.show_icon(icon, tone)
        self.stack.setCurrentIndex(0)

    def show_report(self, report: Report, loader: Callable[[str], bytes | None] | None = None):
        self.loader = loader or from_disk
        self._texts.clear()
        errors = [p for p in report.problems if p.kind == "error"]
        problems = [*errors, *(p for p in report.problems if p.kind != "error")][:SHOWN]
        if not problems:
            if report.stopped == "cancelled":
                self.say("Cancelled", "x-circle", "faint")
            elif report.ok:
                self.say("No problems", "check-circle", "ok")
            else:
                self.say("Failed without a message, see Output", "alert", "warn")
            return
        self.problems = problems
        self.list.clear()
        for problem in problems:
            item = QListWidgetItem()
            item.setData(ROLE_INFO, problem)
            item.setToolTip(problem.as_text())
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{problem.kind}: {problem.text}")
            self.list.addItem(item)
        self.stack.setCurrentIndex(1)
        # the cause goes before what follows from it
        cause = buildlog.causes(problems)
        self.list.setCurrentRow(problems.index(cause[0]) if cause else 0)

    def current(self) -> Problem | None:
        item = self.list.currentItem()
        return item.data(ROLE_INFO) if item is not None else None

    def step(self, direction: int):
        """The next or previous problem. It starts over at the end."""
        count = self.list.count()
        if count and self.stack.currentIndex() == 1:
            self.list.setCurrentRow((self.list.currentRow() + direction) % count)

    def open_current(self):
        problem = self.current()
        if problem is not None and problem.path:
            self.open_requested.emit(problem.path, max(1, problem.line))

    def _picked(self, *_):
        problem = self.current()
        if problem is None:
            return
        self.file.setText(problem.where or problem.source)
        self.file.setToolTip(problem.path)
        self.editor_button.setVisible(bool(problem.path))
        self.message.setText("\n".join((problem.text, *problem.details)))
        self._fit_message()
        readable = bool(problem.path and problem.line)
        self.code.setVisible(readable)
        self.rest.setVisible(not readable)
        if readable:
            self._load(problem)

    def _fit_message(self, *_):
        """The whole message only where the list has no room for it."""
        problem = self.current()
        if problem is None:
            return
        room = self.list.viewport().width() - ProblemDelegate.MARGIN
        short = self.list.fontMetrics().horizontalAdvance(problem.text) <= room
        self.message.setVisible(bool(problem.details) or not short or not problem.path)

    def _splitter_moved(self, *_):
        self._moved = True
        self._fit_message()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._moved:
            # the code gets more room than the list
            left = min(400, self.width() * 2 // 5)
            self.body.setSizes([left, self.width() - left])
        self._fit_message()

    def _load(self, problem: Problem):
        path = problem.path
        if path in self._texts:
            self._show_code(problem, self._texts[path])
            return
        if self._job is not None:
            self._job.token.cancel()
        loader = self.loader
        self.code.set_lines(())

        def work():
            text = source_text(loader(path))
            if text is None or text.count("\n") > MAX_LINES:
                return None
            text = display_text(text)
            rows = text.removesuffix("\n").split("\n")
            colors = highlighted(text, path) if len(text) <= MAX_SYNTAX_BYTES else [()] * len(rows)
            return tuple(
                Line(row[:2000], i, "equal", spans)
                for i, (row, spans) in enumerate(zip(rows, colors, strict=False), 1)
            )

        job = Job(work, self)
        self._job = job

        def finished():
            job.deleteLater()
            if self._job is not job:
                return
            self._job = None
            self._texts[path] = job.value
            if self.current() is problem:
                self._show_code(problem, job.value)

        job.finished.connect(finished)
        job.start()

    def _show_code(self, problem: Problem, lines: tuple[Line, ...] | None):
        found = bool(lines) and problem.line <= len(lines)
        self.code.setVisible(found)
        self.rest.setVisible(not found)
        if not found:
            return
        self.code.set_lines(lines)
        row = problem.line - 1
        self.code.goto(row)
        self.code.set_active(row, row + 1)
        text = lines[row].text
        begin = len(text) - len(text.lstrip())
        color = C.REMOVED_SOFT if problem.kind == "error" else C.AMBER_SOFT
        self.code.show_words([self.code.word_mark(row, begin, utf16_length(text) - begin, color)])

    def _menu(self, point):
        problem = self.current()
        if problem is None:
            return
        menu = QMenu(self)
        copy = QApplication.clipboard().setText
        menu.addAction(icons.icon("copy"), "Copy message", lambda: copy(problem.as_text()))
        action = menu.addAction(icons.icon("code"), "Open in editor\tCtrl+E", self.open_current)
        action.setEnabled(bool(problem.path))
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def set_code_font(self, size: int, family: str):
        self.code.set_code_font(size, family)

    def close_jobs(self):
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            job.wait()


def from_disk(path: str) -> bytes | None:
    file = Path(path)
    try:
        return file.read_bytes() if file.stat().st_size <= MAX_SOURCE_BYTES else None
    except (OSError, ValueError):
        return None


class _OutputColors(QSyntaxHighlighter):
    def highlightBlock(self, text):
        color = None
        low = text.casefold()
        if text.startswith(">"):
            color = C.SIGNAL
        elif ": error" in low or "fatal error" in low or low.startswith("error"):
            color = C.REMOVED
        elif ": warning" in low or " warning " in low[:80]:
            color = C.AMBER
        elif " -> " in text:
            color = C.ADDED
        if color:
            self.setFormat(0, utf16_length(text), QColor(color))


class OutputView(QPlainTextEdit):
    """The output as it comes. It follows the end until the user scrolls up."""

    LIMIT = 20_000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("log")
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setMaximumBlockCount(self.LIMIT)
        self.setAccessibleName("Output")
        self.colors = _OutputColors(self.document())
        self._theme = C.CODE

    def add(self, lines: list[str]):
        bar = self.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        text = "\n".join(lines)
        cursor.insertText(text if self.document().isEmpty() else f"\n{text}")
        if follow:
            bar.setValue(bar.maximum())

    def show_lines(self, lines: list[str]):
        self.setPlainText("\n".join(lines))
        bar = self.verticalScrollBar()
        QTimer.singleShot(0, self, lambda: bar.setValue(bar.maximum()))

    def search(self, text: str, back: bool = False, stay: bool = False) -> bool:
        """Go to the next line with a text and start over at the end. `stay` keeps a match
        while the text gets longer."""
        if not text:
            return True
        flags = QTextDocument.FindFlag.FindBackward if back else QTextDocument.FindFlag(0)
        cursor = self.textCursor()
        if stay:
            cursor.setPosition(cursor.selectionStart())
        for start in (cursor, None):
            if start is None:
                start = QTextCursor(self.document())
                if back:
                    start.movePosition(QTextCursor.MoveOperation.End)
            found = self.document().find(text, start, flags)
            if not found.isNull():
                self.setTextCursor(found)
                self.centerCursor()
                return True
        return False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.StyleChange and self._theme != C.CODE:
            self._theme = C.CODE
            self.colors.rehighlight()
