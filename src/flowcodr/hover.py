"""The card over a name: what it is, where it comes from and what stands around it."""

from __future__ import annotations

import html

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QTextLayout
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import icons
from .components import mono
from .diff import highlighted
from .glance import Excerpt, Glance
from .popups import Panel
from .symbols import Declaration
from .theme import MONO_FAMILY, C, shown

KIND_ICONS = {
    "function": "function",
    "class": "class",
    "enum": "enum",
    "namespace": "braces",
    "macro": "hash",
    "alias": "link",
    "type parameter": "class",
    "module": "archive",
    "value": "dot",
}
HOVER_DELAY = 350
DOC_LINES, DOC_LENGTH = 6, 420


def kind_icon(kind: str) -> str:
    return KIND_ICONS.get(kind, "variable")


def code_html(text: str, path: str) -> str:
    """Code with syntax colors for a label."""
    rows = []
    for line, spans in zip(text.split("\n"), highlighted(text, path), strict=False):
        data = line.encode("utf-16-le")
        cells, position = [], 0
        for start, length, color, _, _ in spans:
            begin, end = start * 2, (start + length) * 2
            cells.append(html.escape(data[position:begin].decode("utf-16-le", "replace")))
            part = html.escape(data[begin:end].decode("utf-16-le", "replace"))
            cells.append(f'<span style="color:{shown(color)}">{part}</span>')
            position = end
        cells.append(html.escape(data[position:].decode("utf-16-le", "replace")))
        rows.append("".join(cells))
    return (
        f"<pre style=\"font-family:'{MONO_FAMILY}'; font-size:9.5pt; margin:0; "
        f'white-space:pre-wrap">{"<br>".join(rows)}</pre>'
    )


def place_html(d: Declaration, word: str = "", more: int = 0) -> str:
    parts = [f'<span style="color:{C.DIM}">{html.escape(d.path)}:{d.line}</span>']
    if word:
        parts.append(f'<span style="color:{C.FAINT}">{word}</span>')
    if d.removed:
        parts.append(f'<span style="color:{C.REMOVED}">removed</span>')
    elif d.changed:
        parts.append(f'<span style="color:{C.ADDED}">changed</span>')
    if more > 0:
        parts.append(f'<span style="color:{C.FAINT}">+{more} more</span>')
    return "&nbsp;&nbsp;&nbsp;".join(parts)


def short_doc(text: str) -> str:
    """The beginning of a long comment."""
    lines = text.split("\n")
    shown = "\n".join(lines[:DOC_LINES]).rstrip()
    if len(shown) > DOC_LENGTH:
        shown = shown[:DOC_LENGTH].rsplit(" ", 1)[0]
    return shown if len(shown) == len(text) else shown.rstrip(" .,") + " …"


class ExcerptView(QWidget):
    """A few numbered lines of code. The patch's own lines have a green edge."""

    MARGIN = 6

    def __init__(self):
        super().__init__()
        self._excerpt: Excerpt | None = None
        self._lines: list[tuple[int, str, tuple]] = []
        self._font = mono(9)

    def set_excerpt(self, excerpt: Excerpt | None):
        self._excerpt = excerpt
        self.setVisible(excerpt is not None)
        self._lines = []
        if excerpt is None:
            return
        colors = highlighted("\n".join(text for _, text in excerpt.rows), excerpt.path)
        for (number, text), spans in zip(excerpt.rows, colors, strict=False):
            self._lines.append((number, text, spans))
        self.setFixedHeight(self._row() * (len(self._lines) + excerpt.more) + 2 * self.MARGIN)

    def _row(self) -> int:
        return QFontMetrics(self._font).height() + 3

    def _numbers(self) -> int:
        digits = max(len(str(number)) for number, *_ in self._lines)
        return QFontMetrics(self._font).horizontalAdvance("9") * digits + 18

    def wanted_width(self) -> int:
        if not self._lines:
            return 0
        metrics = QFontMetrics(self._font)
        return self._numbers() + max(metrics.horizontalAdvance(t) for _, t, _ in self._lines) + 26

    def paintEvent(self, event):
        if self._excerpt is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.CODE))
        painter.drawRoundedRect(QRectF(self.rect()), 4, 4)
        painter.setFont(self._font)
        metrics = QFontMetrics(self._font)
        height, left = self._row(), self._numbers()
        room = self.width() - left - 20
        top = self.MARGIN
        for number, text, spans in self._lines:
            row = QRect(0, top, self.width(), height)
            focused = number == self._excerpt.focus
            if focused:
                painter.fillRect(row, QColor(C.SIGNAL_SOFT))
            if number in self._excerpt.added:
                painter.fillRect(0, top, 3, height, QColor(C.ADDED))
            painter.setPen(QColor(C.SIGNAL if focused else C.FAINT))
            painter.drawText(
                row.adjusted(0, 0, left - 10 - row.width(), 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                str(number),
            )
            self._text(painter, QPoint(left, top + 1), room, text, spans, metrics)
            top += height
        if self._excerpt.more:
            painter.setPen(QColor(C.FAINT))
            painter.drawText(QPoint(left, top + metrics.ascent()), "…")
        painter.end()

    def _text(self, painter, at: QPoint, room: int, text: str, spans, metrics):
        cut = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
        layout = QTextLayout(cut, self._font)
        ranges = []
        for start, length, color, *_ in spans:
            part = QTextLayout.FormatRange()
            part.start, part.length = start, length
            part.format.setForeground(QColor(shown(color)))
            ranges.append(part)
        layout.setFormats(ranges)
        layout.beginLayout()
        layout.createLine()
        layout.endLayout()
        painter.setPen(QColor(C.TEXT))
        layout.draw(painter, at.toPointF())


class HoverCard(Panel):
    """The declaration of the name under the mouse, with what helps to understand it."""

    WIDTH, WIDEST = 620, 760

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(9)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.code = self._label("", Qt.TextFormat.RichText)
        head.addWidget(self.code, 1)
        layout.addLayout(head)
        was = QHBoxLayout()
        was.setSpacing(9)
        self.was_icon = QLabel()
        self.was_icon.setFixedSize(16, 16)
        self.was_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        was.addWidget(self.was_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.was = self._label("hoverWas", Qt.TextFormat.PlainText)
        was.addWidget(self.was, 1)
        layout.addLayout(was)
        self.doc = self._label("hoverDoc", Qt.TextFormat.PlainText)
        layout.addWidget(self.doc)
        self.excerpt = ExcerptView()
        layout.addWidget(self.excerpt)
        foot = QHBoxLayout()
        foot.setSpacing(16)
        self.where = self._label("hoverPlace", Qt.TextFormat.RichText, wraps=False)
        self.uses = self._label("hoverPlace", Qt.TextFormat.PlainText, wraps=False)
        foot.addWidget(self.where, 1)
        foot.addWidget(self.uses, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(foot)

    @staticmethod
    def _label(name: str, form: Qt.TextFormat, wraps: bool = True) -> QLabel:
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(form)
        label.setWordWrap(wraps)
        return label

    def show_glance(self, glance: Glance, area: QRect):
        best = glance.best
        ratio = self.devicePixelRatioF()
        self.icon.setPixmap(icons.pixmap(kind_icon(best.kind), "signal", 16, ratio))
        self.code.setText(code_html(glance.headline, best.path))
        self.was_icon.setPixmap(icons.pixmap("history", "error", 13, ratio))
        self.was.setText(glance.was)
        for part in (self.was, self.was_icon):
            part.setVisible(bool(glance.was))
        doc = short_doc(best.doc) if best.doc and not self._beside(glance) else ""
        self.doc.setText(doc)
        self.doc.setVisible(bool(doc))
        self.excerpt.set_excerpt(glance.excerpt)
        self.where.setText(self._places(glance))
        self.uses.setText("")
        width = self._width(glance, doc)
        inner = width - 26
        for label, room in ((self.code, inner - 25), (self.was, inner - 25), (self.doc, inner)):
            label.setFixedWidth(room)
        self.excerpt.setFixedWidth(inner)
        # without this the window keeps the smallest size of the card before
        for layout in (self.frame.layout(), self.layout()):
            layout.invalidate()
            layout.activate()
        self.place(area, QSize(width, self.frame.layout().heightForWidth(width) + 4), 12)
        self.show()

    def show_uses(self, text: str):
        self.uses.setText(text)

    @staticmethod
    def _beside(glance: Glance) -> bool:
        """Whether the comment can be read in the lines below already."""
        rows = dict(glance.excerpt.rows) if glance.excerpt else {}
        return glance.best.doc in rows.get(glance.best.line, "")

    @staticmethod
    def _places(glance: Glance) -> str:
        best, other = glance.best, glance.other
        words = ("definition", "declaration")
        if other is None:
            return place_html(best, more=glance.more)
        first, second = words if best.definition else reversed(words)
        return f"{place_html(best, first, glance.more)}<br>{place_html(other, second)}"

    def _width(self, glance: Glance, doc: str) -> int:
        def longest(font, text: str) -> int:
            metrics = QFontMetrics(font)
            return max((metrics.horizontalAdvance(line) for line in text.split("\n")), default=0)

        text = max(
            longest(mono(9.5), glance.headline) + 60,
            longest(mono(9.5), glance.was) + 60,
            longest(self.doc.font(), doc) + 40,
        )
        # the number of uses comes a moment later
        uses = QFontMetrics(mono(9)).horizontalAdvance("999+ uses in 99 files") + 16
        wide = max(self.excerpt.wanted_width(), self.where.sizeHint().width() + uses) + 26
        return max(min(self.WIDTH, text), min(self.WIDEST, wide))


class Hover(QObject):
    """Shows the card after the mouse rested on a name, for every editor with code."""

    def __init__(self, tools):
        super().__init__(tools)
        self.tools = tools
        self.card: HoverCard | None = None
        self._spot: tuple | None = None
        self._ask = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(HOVER_DELAY)
        self._timer.timeout.connect(self._rested)

    def moved(self, editor, row: int, column: int, place):
        """The mouse is over a character. `place` turns it into a Place of the repository."""
        word = editor.word(row, column) if row >= 0 and editor.has_names else None
        spot = (editor, row, word) if word else None
        if spot == self._spot:
            return
        self._spot, self._ask = spot, place
        self.hide()
        self._timer.stop()
        if spot and not QApplication.activePopupWidget() and editor.isActiveWindow():
            self._timer.start()

    def hide(self):
        self.tools.drop("hover")
        self.tools.drop("uses")
        if self.card is not None:
            self.card.hide()

    def _rested(self):
        spot, workspace = self._spot, self.tools.workspace()
        if spot is None or workspace is None or self.tools.writing():
            return
        editor, row, word = spot
        place = self._ask(row, word[0])
        if place is None:
            return

        def done(glance: Glance | None):
            if self._spot != spot or glance is None or QApplication.activePopupWidget():
                return
            if self.card is None:
                self.card = HoverCard(self.tools.tab)
            self.card.show_glance(glance, editor.word_area(row, word[0]))
            self.tools.run("uses", lambda: workspace.uses(place), counted)

        def counted(text: str):
            if self._spot == spot and self.card is not None and self.card.isVisible():
                self.card.show_uses(text)

        self.tools.run("hover", lambda: workspace.glance(place), done)
