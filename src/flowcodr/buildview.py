"""What a build found: its problems with the code around them, and its output."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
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
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import buildlog, icons
from .buildlog import Frame, Problem
from .buildmodel import Report
from .components import ROLE_INFO, ElidedLabel, IconLabel, Splitter, mono
from .diff import MAX_LINES, colors_of, display_text, utf16_length
from .hints import Hint, hint
from .jobs import Job
from .keys import in_menu
from .lines import Lines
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


class CallDelegate(QStyledItemDelegate):
    """A function, and behind it the place of the call."""

    HEIGHT = 26

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        call, own = index.data(ROLE_INFO)
        rect = option.rect
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif call.line and option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        area, middle = rect.adjusted(14, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter
        font = mono(9)
        metrics = QFontMetrics(font)
        painter.setFont(font)
        place = call.place or call.module
        room = metrics.horizontalAdvance(place)
        painter.setPen(QColor(C.DIM if own else C.FAINT))
        painter.drawText(area, middle | Qt.AlignmentFlag.AlignRight, place)
        painter.setPen(QColor(C.TEXT if own else C.FAINT))
        name = metrics.elidedText(
            call.function or "?", Qt.TextElideMode.ElideRight, max(80, area.width() - room - 20)
        )
        painter.drawText(area, middle, name)
        painter.restore()


class CallList(QListWidget):
    """The calls that led to a crash, the innermost at the top. A click shows its line."""

    SHOWN = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("calls")
        self.setAccessibleName("Calls")
        self.setItemDelegate(CallDelegate(self))
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def show_calls(self, problem: Problem, root: str):
        """Chooses the call that the problem is about."""
        with QSignalBlocker(self):
            self.clear()
            base = root.replace("\\", "/").rstrip("/").casefold() + "/"
            for call in problem.calls:
                item = QListWidgetItem()
                own = call.path.replace("\\", "/").casefold().startswith(base)
                item.setData(ROLE_INFO, (call, own))
                item.setToolTip(call.as_text())
                item.setData(Qt.ItemDataRole.AccessibleTextRole, call.as_text())
                if not (call.path and call.line):
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.addItem(item)
            places = [(call.path, call.line) for call in problem.calls]
            if (problem.path, problem.line) in places:
                self.setCurrentRow(places.index((problem.path, problem.line)))
        rows = min(self.SHOWN, self.count())
        # with the space above and below and the line
        self.setFixedHeight(rows * CallDelegate.HEIGHT + 9)
        self.setVisible(rows > 0)

    def current(self) -> Frame | None:
        item = self.currentItem()
        return item.data(ROLE_INFO)[0] if item is not None and not self.isHidden() else None


class ProblemsView(QWidget):
    """Errors and warnings at the left, the code of the selected one at the right."""

    open_requested = Signal(str, int)
    # somebody chose all warnings or only the new ones
    only_new_picked = Signal(bool)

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
        self.list.customContextMenuRequested.connect(lambda at: self._menu(at, self.list))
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
        hint(self.editor_button, Hint("Open in editor", "editor"))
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
        self.calls = CallList()
        self.calls.hide()
        self.calls.currentItemChanged.connect(self._call_picked)
        self.calls.itemDoubleClicked.connect(self._call_opened)
        self.calls.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.calls.customContextMenuRequested.connect(lambda at: self._menu(at, self.calls))
        right.addWidget(self.calls)
        self.code = CodeEditor()
        self.code.setAccessibleName("Code")
        right.addWidget(self.code, 1)
        self.rest = QWidget()
        self.rest.setObjectName("content")
        right.addWidget(self.rest, 1)
        self.body = Splitter(Qt.Orientation.Horizontal)
        self.body.setHandleWidth(1)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self._build_left())
        self.body.addWidget(side)
        self.body.setStretchFactor(1, 1)
        self._moved = False
        self.body.splitterMoved.connect(self._splitter_moved)
        self.stack.addWidget(self.body)
        self.problems: list[Problem] = []
        self.report: Report | None = None
        self.only_new = True
        # where the text of a file comes from. A test looks at the patched files
        self.loader: Callable[[str], bytes | None] = from_disk
        self._job: Job | None = None
        # what the code is shown for
        self._place: Problem | None = None
        self._texts: dict[str, Lines | None] = {}
        self.say("No build yet")

    def _build_left(self) -> QWidget:
        """The list below the choice of the warnings, which is only there when it matters."""
        left = QWidget()
        left.setObjectName("content")
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.choice = QWidget()
        self.choice.setObjectName("fileBar")
        row = QHBoxLayout(self.choice)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(4)
        name = QLabel("Warnings")
        name.setObjectName("dim")
        row.addWidget(name)
        row.addStretch()
        group = QButtonGroup(self)
        self.new_button, self.all_button = QToolButton(), QToolButton()
        for button, only_new, tip in (
            (self.new_button, True, "Warnings since the last patch"),
            (self.all_button, False, "All warnings"),
        ):
            button.setObjectName("chip")
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda *_, on=only_new: self.only_new_picked.emit(on))
            group.addButton(button)
            row.addWidget(button)
        column.addWidget(self.choice)
        self.none = QLabel("No new warnings")
        self.none.setObjectName("dim")
        self.none.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.none, 1)
        column.addWidget(self.list, 1)
        return left

    @property
    def count(self) -> int:
        """How many problems are listed, which leaves out the warnings that nobody asked for."""
        return len(self._wanted()) if self.report is not None else 0

    def _wanted(self) -> list[Problem]:
        problems = self.report.problems
        errors = [p for p in problems if p.kind == "error"]
        others = [p for p in problems if p.kind != "error" and (p.fresh or not self.only_new)]
        return [*errors, *others]

    def show_only_new(self, on: bool):
        if on == self.only_new:
            return
        self.only_new = on
        if self.report is not None:
            current = self.current()
            self._fill()
            if current in self.problems:
                self.list.setCurrentRow(self.problems.index(current))

    def say(self, text: str, icon: str = "hammer", tone: str = "faint"):
        """Nothing to list, only a few words."""
        self.problems, self.report = [], None
        self.list.clear()
        self.empty_text.setText(text)
        self.empty_icon.show_icon(icon, tone)
        self.stack.setCurrentIndex(0)

    def show_report(self, report: Report, loader: Callable[[str], bytes | None] | None = None):
        self.loader = loader or from_disk
        self._texts.clear()
        if not report.problems:
            if report.stopped == "cancelled":
                self.say("Cancelled", "x-circle", "faint")
            elif report.ok:
                self.say("No problems", "check-circle", "ok")
            else:
                self.say("Failed without a message, see Output", "alert", "warn")
            return
        self.report = report
        self._fill()

    def _fill(self):
        report = self.report
        problems = self.problems = self._wanted()[:SHOWN]
        self.choice.setVisible(report.warnings > 0)
        self.new_button.setText(f"New  {report.fresh}")
        self.all_button.setText(f"All  {report.warnings}")
        (self.new_button if self.only_new else self.all_button).setChecked(True)
        self.list.clear()
        self.list.setVisible(bool(problems))
        self.none.setVisible(not problems)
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
        if not problems:
            self._picked()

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
        if problem is not None:
            place = self.calls.current() or problem
            if place.path:
                self.open_requested.emit(place.path, max(1, place.line))

    def _call_picked(self, *_):
        call, problem = self.calls.current(), self.current()
        if call is not None and problem is not None:
            self._show_place(replace(problem, path=call.path, line=call.line))

    def _call_opened(self, item):
        if item.data(ROLE_INFO)[0].line:
            self.open_current()

    def _picked(self, *_):
        problem = self.current()
        if problem is None:
            self.file.setText("")
            self.editor_button.hide()
            self.message.hide()
            self.calls.hide()
            self.code.hide()
            self.rest.show()
            return
        self.message.setText("\n".join((problem.text, *problem.details)))
        self._fit_message()
        self.calls.show_calls(problem, self.report.root if self.report else "")
        self._show_place(problem)

    def _show_place(self, problem: Problem):
        """The code of a problem, or of one of the calls that led to it."""
        self._place = problem
        self.file.setText(problem.where or problem.source)
        self.file.setToolTip(problem.path)
        self.editor_button.setVisible(bool(problem.path))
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

    def showEvent(self, event):
        super().showEvent(event)
        # the list has its width only after this
        QTimer.singleShot(0, self._fit_message)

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
            return Lines.colored(rows, colors_of(text, path), cut=2000)

        job = Job(work, self)
        self._job = job

        def finished():
            job.deleteLater()
            if self._job is not job:
                return
            self._job = None
            self._texts[path] = job.value
            if self._place is problem and self.current() is not None:
                self._show_code(problem, job.value)

        job.finished.connect(finished)
        job.start()

    def _show_code(self, problem: Problem, lines: Lines | None):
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

    def _menu(self, point, place: QListWidget):
        problem = self.current()
        if problem is None:
            return
        menu = QMenu(self)
        copy = QApplication.clipboard().setText
        menu.addAction(icons.icon("copy"), "Copy message", lambda: copy(problem.as_text()))
        if problem.calls:
            stack = "\n".join(call.as_text() for call in problem.calls)
            menu.addAction(icons.icon("layers"), "Copy calls", lambda: copy(stack))
        action = menu.addAction(
            icons.icon("code"), in_menu("Open in editor", "editor"), self.open_current
        )
        action.setEnabled(bool(problem.path))
        menu.exec(place.viewport().mapToGlobal(point))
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
