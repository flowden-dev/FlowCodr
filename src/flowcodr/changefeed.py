"""The changed lines of a commit on its page: every file below the other, with its name above."""

from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QScrollBar, QToolTip

from . import icons
from .commits import Changed
from .components import FileRow, file_tag, mono, paint_path, paint_tag
from .excerpt import Excerpt
from .lines import Lines
from .theme import C
from .widgets import CodeEditor

# pixels of the letters that give the rows between the code their height
HEAD_SIZE, BREAK_SIZE = 25, 17
NOTHING = Excerpt(Lines.of(()), {}, {})


class ChangeFeed(CodeEditor):
    """Text to read and to copy. Long lines go on below, because the page is narrow."""

    # a file somebody wants to see completely
    open_wanted = Signal(int)
    # the file at the top of the page
    reached = Signal(int)

    def __init__(self, parent=None):
        self.excerpt, self.files = NOTHING, ()
        self._heads: list[int] = []
        self._over = -1
        self._front = -1
        super().__init__(parent)
        self.gutter.hide()
        self.setObjectName("feed")
        self.setAccessibleName("Changed lines")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setVerticalScrollBar(QScrollBar(Qt.Orientation.Vertical, self))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

    def show_changes(self, excerpt: Excerpt, files: tuple[Changed, ...]):
        self.excerpt, self.files = excerpt, files
        self._heads = sorted(excerpt.heads)
        self._over = self._front = -1
        # with several files the last one can go to the top too, however short it is
        self.setCenterOnScroll(len(files) > 1)
        self.gutter.setVisible(bool(files))
        self.set_lines(excerpt.lines)
        self._space_rows()
        self.verticalScrollBar().setValue(0)
        self._scrolled()

    def clear_changes(self):
        if self.files:
            self.show_changes(NOTHING, ())

    def _space_rows(self):
        """The names of the files and the gaps between two places are higher than a line."""
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for rows, size in ((self.excerpt.heads, HEAD_SIZE), (self.excerpt.breaks, BREAK_SIZE)):
            look, font = QTextCharFormat(), QFont(self.font())
            font.setPixelSize(size)
            look.setFont(font)
            for row in rows:
                cursor.setPosition(self.document().findBlockByNumber(row).position())
                cursor.movePosition(
                    QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
                )
                cursor.setCharFormat(look)
        cursor.endEditBlock()

    def set_code_font(self, size, family: str | None = None):
        super().set_code_font(max(8, size - 1), family)
        if self.files:
            self._space_rows()

    # places

    def file_of(self, row: int) -> int:
        """The file a row belongs to, by its position."""
        at = bisect_right(self._heads, row) - 1
        return self.excerpt.heads[self._heads[at]] if at >= 0 else -1

    def show_file(self, index: int):
        """Bring a file to the top."""
        if index in self.excerpt.heads.values():
            row = self.excerpt.row_of(index)
            # the scroll bar counts lines on screen, and a wrapped one has several
            block = self.document().findBlockByNumber(row)
            self.verticalScrollBar().setValue(block.firstLineNumber())

    def _scrolled(self, *_):
        # the name of the file stays at the top, so moving the picture is not enough
        self.viewport().update()
        front = self.file_of(self.firstVisibleBlock().blockNumber()) if self._heads else -1
        if front != self._front:
            self._front = front
            self.reached.emit(front)

    def _area(self, block) -> QRectF:
        area = self.blockBoundingGeometry(block).translated(self.contentOffset())
        return QRectF(0, area.top(), self.viewport().width(), area.height())

    def _pinned(self) -> tuple[int, QRectF] | None:
        """The file whose name scrolled away, and where it is shown instead."""
        first = self.firstVisibleBlock()
        row = first.blockNumber()
        at = bisect_right(self._heads, row) - 1
        if at < 0:
            return None
        above = self._area(first).top()
        if self._heads[at] == row and above >= 0:
            # the first one begins at the edge, although the text has a margin there
            wide = self.viewport().width()
            tall = above + self.blockBoundingRect(first).height()
            return self.excerpt.heads[row], QRectF(0, 0, wide, tall)
        tall = self.blockBoundingRect(self.document().findBlockByNumber(self._heads[at])).height()
        top = 0.0
        if at + 1 < len(self._heads):
            # the next name pushes it away
            following = self.document().findBlockByNumber(self._heads[at + 1])
            top = min(0.0, self._area(following).top() - tall)
        return self.excerpt.heads[self._heads[at]], QRectF(0, top, self.viewport().width(), tall)

    def head_at(self, point: QPoint) -> int:
        """The file whose name is under a point, or -1."""
        pinned = self._pinned()
        if pinned is not None and pinned[1].contains(point):
            return pinned[0]
        block = self.cursorForPosition(point).block()
        if block.blockNumber() in self.excerpt.heads and self._area(block).contains(point):
            return self.excerpt.heads[block.blockNumber()]
        return -1

    def head_area(self, index: int) -> QRectF:
        """Where the name of a file is on screen."""
        pinned = self._pinned()
        if pinned is not None and pinned[0] == index:
            return pinned[1]
        return self._area(self.document().findBlockByNumber(self.excerpt.row_of(index)))

    # painting

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._heads:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        block, bottom = self.firstVisibleBlock(), self.viewport().height()
        while block.isValid():
            area = self._area(block)
            if area.top() > bottom:
                break
            row = block.blockNumber()
            if row in self.excerpt.heads:
                self._paint_head(painter, area, self.excerpt.heads[row])
            elif row in self.excerpt.breaks:
                self._paint_break(painter, area, self.excerpt.breaks[row])
            block = block.next()
        pinned = self._pinned()
        if pinned is not None:
            self._paint_head(painter, pinned[1], pinned[0])
        painter.end()
        self.gutter.update()

    def _paint_head(self, painter, area: QRectF, index: int):
        file, over = self.files[index], index == self._over
        painter.fillRect(area, QColor(C.HOVER if over else C.RAISED))
        painter.fillRect(QRectF(0, area.bottom() - 1, area.width(), 1), QColor(C.LINE))
        # it begins at the edge of the page, above the numbers of the lines
        tag, color = file_tag(file.path, file.binary)
        chip = QRectF(4, area.center().y() - 8, 30, 16)
        paint_tag(painter, chip, tag, color)
        right = int(area.right()) - 34
        place = QRect(right + 10, round(area.center().y()) - 7, 14, 14)
        icons.icon("columns", "signal" if over else "dim").paint(painter, place)
        painter.setFont(mono(8.75))
        metrics, middle = QFontMetrics(mono(8.75)), Qt.AlignmentFlag.AlignVCenter
        removed, added = file.counts or (0, 0)
        for number, sign, tone in ((added, "+", C.ADDED), (removed, "−", C.REMOVED)):
            if number:
                text = f"{sign}{number:,}"
                wide = metrics.horizontalAdvance(text)
                painter.setPen(QColor(tone))
                painter.drawText(
                    QRectF(right - wide, area.top(), wide, area.height()), middle, text
                )
                right -= wide + 10
        row = FileRow(file.path, file.kind, file.counts, file.binary)
        line = QRect(int(chip.right()) + 10, int(area.top()), 0, int(area.height()))
        paint_path(painter, line, right, row)

    def _paint_break(self, painter, area: QRectF, text: str):
        painter.fillRect(area, QColor(C.PANEL))
        font = mono(8.5)
        painter.setFont(font)
        painter.setPen(QColor(C.FAINT))
        shown = QFontMetrics(font).elidedText(
            text or "⋯", Qt.TextElideMode.ElideRight, int(area.width()) - 20
        )
        painter.drawText(area.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, shown)

    def paint_gutter(self, event):
        super().paint_gutter(event)
        # the names and the gaps go through to the edge
        painter = QPainter(self.gutter)
        block, bottom = self.firstVisibleBlock(), self.gutter.height()
        wide = self.gutter.width()
        while block.isValid():
            area, row = self._area(block), block.blockNumber()
            if area.top() > bottom:
                break
            if row in self.excerpt.heads:
                self._fill_edge(painter, area, self.excerpt.heads[row], wide)
            elif row in self.excerpt.breaks:
                painter.fillRect(QRectF(0, area.top(), wide, area.height()), QColor(C.PANEL))
            block = block.next()
        pinned = self._pinned()
        if pinned is not None:
            self._fill_edge(painter, pinned[1], pinned[0], wide)

    def _fill_edge(self, painter, area: QRectF, index: int, wide: int):
        fill = C.HOVER if index == self._over else C.RAISED
        painter.fillRect(QRectF(0, area.top(), wide, area.height()), QColor(fill))
        painter.fillRect(QRectF(0, area.bottom() - 1, wide, 1), QColor(C.LINE))

    # mouse and keys

    def _hover(self, index: int):
        if index != self._over:
            self._over = index
            shape = Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.IBeamCursor
            self.viewport().setCursor(shape)
            self.viewport().update()

    def mouseMoveEvent(self, event):
        if not event.buttons():
            self._hover(self.head_at(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        # a click on a name is none into the text
        if self.head_at(event.position().toPoint()) < 0:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        index = self.head_at(event.position().toPoint())
        if index >= 0 and event.button() == Qt.MouseButton.LeftButton:
            if not self.textCursor().hasSelection():
                self.open_wanted.emit(index)
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.head_at(event.position().toPoint()) < 0:
            super().mouseDoubleClickEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self.head_at(event.pos())
            tip = f"{self.files[index].path}\nBefore and after" if index >= 0 else ""
            QToolTip.showText(event.globalPos(), tip, self)
            return True
        return super().viewportEvent(event)

    def createMimeDataFromSelection(self) -> QMimeData:
        """The rows between the code are drawn, so their words are put in here."""
        cursor, data = self.textCursor(), QMimeData()
        first = self.document().findBlock(cursor.selectionStart()).blockNumber()
        texts = cursor.selectedText().split("\u2029")
        for at in range(len(texts)):
            row = first + at
            if row in self.excerpt.heads:
                texts[at] = self.files[self.excerpt.heads[row]].path
            elif row in self.excerpt.breaks:
                texts[at] = self.excerpt.breaks[row]
        data.setText("\n".join(texts))
        return data
