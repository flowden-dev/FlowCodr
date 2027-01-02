"""The files of a commit on its page. A click on a name opens the changed lines below it, in a
frame of their own, so the code always belongs to the line above."""

from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QPlainTextEdit, QScrollBar, QToolTip

from . import icons
from .commits import Changed
from .components import KIND_ICONS, FileRow, file_tag, mono, paint_path, paint_tag
from .excerpt import Excerpt
from .lines import ADDED, REMOVED, Lines
from .theme import C
from .widgets import CodeEditor

# pixels of the letters that give the rows between the code their height
HEAD_SIZE, BREAK_SIZE, TOP_SIZE, END_SIZE = 23, 17, 4, 11
# so many files of a commit are open from the start. More would hide which files there are
OPEN_FILES = 6
RADIUS = 6
# the part of the last row that still belongs to the frame
FOOT = 6
NOTHING = Excerpt(Lines.of(()), {}, {})


class ChangeFeed(CodeEditor):
    """Text to read and to copy. Long lines go on below, because the page is narrow."""

    # a file somebody wants to see before and after
    open_wanted = Signal(int)
    # another file is chosen
    chosen = Signal(int)
    # a file was opened or closed
    folded = Signal()

    def __init__(self, parent=None):
        self.excerpt, self.files = NOTHING, ()
        self._heads: list[int] = []
        self._over, self._over_icon = -1, False
        self._current = -1
        # the files whose lines are shown
        self._open: set[int] = set()
        self._pressed = -1
        super().__init__(parent)
        self.gutter.hide()
        self.setObjectName("feed")
        self.setAccessibleName("Changed files")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setVerticalScrollBar(QScrollBar(Qt.Orientation.Vertical, self))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        # the name of a file stays at the top, so moving the picture is not enough
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())

    # content

    def show_changes(self, excerpt: Excerpt, files: tuple[Changed, ...], opened: bool = True):
        """`opened` shows the lines at once, as long as there are only a few files."""
        self.excerpt, self.files = excerpt, files
        self._heads = sorted(excerpt.heads)
        self._over, self._current = -1, -1
        few = len(files) <= OPEN_FILES
        self._open = set(excerpt.tops) if opened and few else set()
        self.gutter.setVisible(bool(files))
        self.set_lines(excerpt.lines)
        self._space_rows()
        self._fold(range(len(files)))
        self.verticalScrollBar().setValue(0)
        self.viewport().update()
        self.folded.emit()

    def clear_changes(self):
        if self.files:
            self.show_changes(NOTHING, ())

    def gutter_width(self):
        # the signs in front of a name need some room too
        return max(58, super().gutter_width())

    def _space_rows(self):
        """Names, gaps and the edges of a frame have a height of their own."""
        cursor, found = QTextCursor(self.document()), self.excerpt
        cursor.beginEditBlock()
        for rows, size in (
            (found.heads, HEAD_SIZE),
            (found.breaks, BREAK_SIZE),
            (found.tops.values(), TOP_SIZE),
            (found.ends.values(), END_SIZE),
        ):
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

    # open and closed files

    def has_lines(self, index: int) -> bool:
        return index in self.excerpt.tops

    def is_open(self, index: int) -> bool:
        return index in self._open

    def all_open(self) -> bool:
        return bool(self.excerpt.tops) and self._open >= set(self.excerpt.tops)

    def _fold(self, files):
        """Bring the rows of some files in line with `_open`."""
        document = self.document()
        first, last = None, 0
        for index in files:
            if index not in self.excerpt.tops:
                continue
            shown = index in self._open
            block = document.findBlockByNumber(self.excerpt.tops[index])
            while block.isValid() and block.blockNumber() <= self.excerpt.ends[index]:
                if block.isVisible() != shown:
                    block.setVisible(shown)
                    # the scroll bar counts lines, and a hidden one has none
                    block.setLineCount(max(1, block.layout().lineCount()) if shown else 0)
                    begin = block.position()
                    first = begin if first is None else min(first, begin)
                    last = max(last, begin + block.length())
                block = block.next()
        if first is not None:
            document.markContentsDirty(first, last - first)
            layout = document.documentLayout()
            layout.documentSizeChanged.emit(layout.documentSize())
            self.viewport().update()
            self.gutter.update()

    def set_open(self, index: int, wanted: bool):
        if not self.has_lines(index) or wanted == self.is_open(index):
            return
        self._open.symmetric_difference_update((index,))
        self._fold((index,))
        self.folded.emit()

    def open_all(self, wanted: bool):
        self._open = set(self.excerpt.tops) if wanted else set()
        self._fold(range(len(self.files)))
        if not wanted:
            self.verticalScrollBar().setValue(0)
        self.folded.emit()

    # the chosen file

    def count(self) -> int:
        return len(self.files)

    def current_file(self) -> int:
        return self._current

    def choose(self, index: int, scroll: bool = True):
        """Mark a file and bring it on screen."""
        if not 0 <= index < len(self.files):
            return
        if index != self._current:
            self._current = index
            self.viewport().update()
            self.chosen.emit(index)
        if scroll:
            self._reach(index)

    def _reach(self, index: int):
        area = self.head_area(index)
        block = self.document().findBlockByNumber(self.excerpt.row_of(index))
        if not self.is_open(index):
            inside = area.top() >= 0 and area.bottom() <= self.viewport().height()
            if inside and not self._is_pinned(index):
                return
        self.verticalScrollBar().setValue(block.firstLineNumber())

    def _is_pinned(self, index: int) -> bool:
        pinned = self._pinned()
        return pinned is not None and pinned[0] == index

    # places

    def _area(self, block) -> QRectF:
        area = self.blockBoundingGeometry(block).translated(self.contentOffset())
        return QRectF(0, area.top(), self.viewport().width(), area.height())

    def _pinned(self) -> tuple[int, QRectF] | None:
        """The open file whose name scrolled away, and where it is shown instead."""
        first = self.firstVisibleBlock()
        row = first.blockNumber()
        at = bisect_right(self._heads, row) - 1
        if at < 0 or self._heads[at] == row:
            return None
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

    def icon_area(self, area: QRectF) -> QRectF:
        """The sign in a line that leads to both versions."""
        return QRectF(area.right() - 28, area.center().y() - 12, 24, 24)

    # painting

    def _on_screen(self):
        """Every visible row with its place."""
        block, bottom = self.firstVisibleBlock(), self.viewport().height()
        while block.isValid():
            if block.isVisible():
                area = self._area(block)
                if area.top() > bottom:
                    return
                yield block.blockNumber(), area
                block = block.next()
            else:
                row = self.row_after_hidden(block.blockNumber())
                block = self.document().findBlockByNumber(row)

    def row_after_hidden(self, row: int) -> int:
        """Behind the whole file, because a closed one can have thousands of lines."""
        at = bisect_right(self._heads, row)
        return self._heads[at] if at < len(self._heads) else self.blockCount()

    def paintEvent(self, event):
        if not self._heads:
            super().paintEvent(event)
            return
        found, rows = self.excerpt, list(self._on_screen())
        tops, ends = set(found.tops.values()), set(found.ends.values())
        painter = QPainter(self.viewport())
        for row, area in rows:
            if row not in found.heads and row not in tops and row not in ends:
                painter.fillRect(area, QColor(C.CODE))
        painter.end()
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # a frame goes on below the gutter, so its left edge is drawn there
        for row, area in rows:
            if row in found.heads:
                self._paint_head(painter, area, found.heads[row])
            elif row in tops or row in ends:
                self._paint_edge(painter, area, row in tops, -20, area.width())
            else:
                if row in found.breaks:
                    self._paint_break(painter, area, found.breaks[row])
                painter.fillRect(
                    QRectF(area.right() - 1, area.top(), 1, area.height()), QColor(C.LINE)
                )
        pinned = self._pinned()
        if pinned is not None:
            painter.fillRect(pinned[1], QColor(C.PANEL))
            self._paint_head(painter, pinned[1], pinned[0])
            line = QRectF(0, pinned[1].bottom() - 1, pinned[1].width(), 1)
            painter.fillRect(line, QColor(C.LINE))
        painter.end()
        self.gutter.update()

    @staticmethod
    def _paint_edge(painter, area: QRectF, top: bool, left: float, right: float):
        """The rounded beginning or end of a frame, which reaches out to both sides."""
        painter.fillRect(area, QColor(C.PANEL))
        frame = QRectF(left + 0.5, area.top() + 0.5, right - left - 1, area.height() + RADIUS * 2)
        if not top:
            frame = QRectF(
                left + 0.5, area.top() - RADIUS * 2, right - left - 1, FOOT + RADIUS * 2 - 0.5
            )
        path = QPainterPath()
        path.addRoundedRect(frame, RADIUS, RADIUS)
        painter.save()
        painter.setClipRect(area)
        painter.fillPath(path, QColor(C.CODE))
        painter.setPen(QPen(QColor(C.LINE), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.restore()

    def _row_fill(self, index: int) -> QColor | None:
        if index == self._current:
            return QColor(C.SIGNAL_SOFT)
        return QColor(C.ROW) if index == self._over else None

    def _paint_head(self, painter, area: QRectF, index: int):
        file, over = self.files[index], index == self._over
        fill = self._row_fill(index)
        if fill is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            # the left end is in the gutter
            painter.drawRoundedRect(area.adjusted(-20, 1, 0, -1), 4, 4)
        sign = self.icon_area(area)
        if over:
            tone = "signal" if self._over_icon else "text"
            icons.icon("columns", tone).paint(painter, sign.toRect().adjusted(5, 5, -5, -5))
        else:
            name, tone = KIND_ICONS.get(file.kind, KIND_ICONS["Modified"])
            place = sign.toRect().adjusted(6, 6, -6, -6)
            icons.icon(name, tone).paint(painter, place)
        right = int(sign.left()) - 8
        painter.setFont(mono(8.75))
        metrics, middle = QFontMetrics(mono(8.75)), Qt.AlignmentFlag.AlignVCenter
        removed, added = file.counts or (0, 0)
        for number, text_sign, tone in ((added, "+", C.ADDED), (removed, "−", C.REMOVED)):
            if number:
                text = f"{text_sign}{number:,}"
                wide = metrics.horizontalAdvance(text)
                painter.setPen(QColor(tone))
                painter.drawText(
                    QRectF(right - wide, area.top(), wide, area.height()), middle, text
                )
                right -= wide + 10
        note = self.excerpt.notes.get(index, "")
        if note and not file.counts:
            painter.setFont(self._small_font())
            wide = QFontMetrics(painter.font()).horizontalAdvance(note)
            painter.setPen(QColor(C.FAINT))
            painter.drawText(QRectF(right - wide, area.top(), wide, area.height()), middle, note)
            right -= wide + 10
        row = FileRow(file.path, file.kind, file.counts, file.binary)
        line = QRect(4, int(area.top()), 0, int(area.height()))
        paint_path(painter, line, right, row)

    @staticmethod
    def _small_font() -> QFont:
        font = QFont()
        font.setPointSizeF(8.5)
        return font

    def _paint_break(self, painter, area: QRectF, text: str):
        painter.fillRect(area, QColor(C.CODE))
        painter.fillRect(area, glass_color(7))
        font = mono(8)
        painter.setFont(font)
        painter.setPen(QColor(C.FAINT))
        shown = QFontMetrics(font).elidedText(
            text or "⋯", Qt.TextElideMode.ElideRight, int(area.width()) - 20
        )
        painter.drawText(area.adjusted(4, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, shown)

    def paint_gutter(self, event):
        found, lines, wide = self.excerpt, self.lines, self.gutter.width()
        painter = QPainter(self.gutter)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(event.rect(), QColor(C.PANEL))
        tops, ends = set(found.tops.values()), set(found.ends.values())
        marks = {ADDED: QColor(C.ADDED), REMOVED: QColor(C.REMOVED)}
        for row, area in self._on_screen():
            if row in found.heads:
                self._paint_sign(painter, area, found.heads[row], wide)
            elif row in tops or row in ends:
                self._paint_edge(
                    painter, QRectF(0, area.top(), wide, area.height()), row in tops, 0, wide + 20
                )
            else:
                inner = QRectF(0, area.top(), wide, area.height())
                painter.fillRect(inner, QColor(C.CODE))
                if row in found.breaks:
                    painter.fillRect(inner, glass_color(7))
                mark = marks.get(lines.kinds[row])
                if mark is not None:
                    fill = self._fills[lines.kinds[row]][0]
                    painter.fillRect(inner, fill)
                    painter.fillRect(QRectF(1, area.top(), 3, area.height()), mark)
                painter.fillRect(QRectF(0, area.top(), 1, area.height()), QColor(C.LINE))
                if lines.numbers[row]:
                    # the language of a file is written in another one
                    painter.setFont(self.font())
                    painter.setPen(QColor(C.FAINT))
                    place = inner.adjusted(0, 0, -10, 0)
                    painter.drawText(place, Qt.AlignmentFlag.AlignRight, str(lines.numbers[row]))
        pinned = self._pinned()
        if pinned is not None:
            area = QRectF(0, pinned[1].top(), wide, pinned[1].height())
            painter.fillRect(area, QColor(C.PANEL))
            self._paint_sign(painter, area, pinned[0], wide)
            painter.fillRect(QRectF(0, area.bottom() - 1, wide, 1), QColor(C.LINE))

    def _paint_sign(self, painter, area: QRectF, index: int, wide: int):
        """What stands in front of a name: an arrow when it has lines, and the language."""
        fill = self._row_fill(index)
        if fill is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(0, area.top() + 1, wide + 20, area.height() - 2), 4, 4)
        if self.has_lines(index):
            name = "chevron-down" if self.is_open(index) else "chevron-right"
            place = QRect(3, round(area.center().y()) - 7, 14, 14)
            icons.icon(name, "text" if index == self._over else "dim").paint(painter, place)
        file = self.files[index]
        tag, color = file_tag(file.path, file.binary)
        paint_tag(painter, QRectF(wide - 34, area.center().y() - 8, 30, 16), tag, color)

    # mouse and keys

    def _hover(self, index: int, on_icon: bool = False):
        if (index, on_icon) != (self._over, self._over_icon):
            self._over, self._over_icon = index, on_icon
            shape = Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.IBeamCursor
            self.viewport().setCursor(shape)
            self.viewport().update()

    def _on_icon(self, index: int, point: QPoint) -> bool:
        return index >= 0 and self.icon_area(self.head_area(index)).contains(point)

    def mouseMoveEvent(self, event):
        if not event.buttons():
            point = event.position().toPoint()
            index = self.head_at(point)
            self._hover(index, self._on_icon(index, point))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        # a click on a name is none into the text
        self._pressed = self.head_at(event.position().toPoint())
        if self._pressed < 0:
            super().mousePressEvent(event)
        else:
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def mouseReleaseEvent(self, event):
        point = event.position().toPoint()
        index, pressed, self._pressed = self.head_at(point), self._pressed, -1
        if pressed < 0:
            super().mouseReleaseEvent(event)
        elif index == pressed and event.button() == Qt.MouseButton.LeftButton:
            self.click(index, self._on_icon(index, point))

    def gutter_pressed(self, point):
        index = self.head_at(QPoint(1, point.y()))
        if index >= 0:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.click(index)

    def gutter_moved(self, point):
        # without a point the mouse left it
        self._hover(self.head_at(QPoint(1, point.y())) if point is not None else -1)

    def click(self, index: int, on_icon: bool = False):
        """The name opens and closes the lines. Without any it leads to both versions, like the
        sign at the right end."""
        self.choose(index, scroll=False)
        if on_icon or not self.has_lines(index):
            self.open_wanted.emit(index)
            return
        pinned = self._is_pinned(index)
        self.set_open(index, not self.is_open(index))
        if pinned:
            # its lines are gone, so the name has to come back to where the mouse is
            self._reach(index)

    def mouseDoubleClickEvent(self, event):
        index = self.head_at(event.position().toPoint())
        if index < 0:
            super().mouseDoubleClickEvent(event)
        else:
            self._pressed = index

    def keyPressEvent(self, event):
        key, last = event.key(), len(self.files) - 1
        if not self.files or event.modifiers() not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            super().keyPressEvent(event)
        elif key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            step = 1 if key == Qt.Key.Key_Down else -1
            self.choose(max(0, min(last, self._current + step)) if self._current >= 0 else 0)
        elif key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.choose(0 if key == Qt.Key.Key_Home else last)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self._current >= 0:
            self.set_open(self._current, key == Qt.Key.Key_Right)
        elif key == Qt.Key.Key_Space and self._current >= 0:
            self.set_open(self._current, not self.is_open(self._current))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._current >= 0:
            self.open_wanted.emit(self._current)
        else:
            super().keyPressEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self.head_at(event.pos())
            tip = ""
            if index >= 0:
                file = self.files[index]
                moved = f"{file.old_path}\n→ " if file.old_path != file.path else ""
                tip = "Before and after" if self._on_icon(index, event.pos()) else moved + file.path
            QToolTip.showText(event.globalPos(), tip, self)
            return True
        return super().viewportEvent(event)

    def createMimeDataFromSelection(self) -> QMimeData:
        """The rows between the code are drawn, so their words are put in here. Closed files and
        the edges of the frames are left out."""
        cursor, data, found = self.textCursor(), QMimeData(), self.excerpt
        block = self.document().findBlock(cursor.selectionStart())
        edges = {*found.tops.values(), *found.ends.values()}
        texts = []
        for text in cursor.selectedText().split("\u2029"):
            row = block.blockNumber()
            if row in found.heads:
                texts.append(self.files[found.heads[row]].path)
            elif row in found.breaks:
                texts.append(found.breaks[row])
            elif block.isVisible() and row not in edges:
                texts.append(text)
            block = block.next()
        data.setText("\n".join(texts))
        return data


def glass_color(part: int) -> QColor:
    """A breath of the text color over whatever is below."""
    color = QColor(C.TEXT)
    color.setAlpha(part)
    return color
