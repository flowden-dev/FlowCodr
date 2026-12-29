"""Inspector pages: the declarations and references of a name with the code around them.

Every page is a tab beside Compare and Log and keeps its own history."""

from __future__ import annotations

import html
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .components import file_tag, fit_chip, mono, paint_tag
from .diff import Line, Rendered, character_index, utf16_length
from .hover import kind_icon, place_html
from .lookup import Found, Place, Reference
from .overview import OverviewData
from .popups import tool_button
from .symbols import Declaration, is_keyword
from .theme import C
from .widgets import CompareEditor

ROLE = Qt.ItemDataRole.UserRole
MAX_INSPECTORS = 12
MODES = (
    ("declaration", "Show declaration", "Declaration", "declaration"),
    ("references", "Find references", "References", "references"),
)


class PlaceDelegate(QStyledItemDelegate):
    """Rows of the reference list: a file, or a line of code with the name in color."""

    def sizeHint(self, option, index):
        kind = index.data(ROLE)[0]
        return QSize(100, 30 if kind == "file" else 25)

    def paint(self, painter, option, index):
        kind, item = index.data(ROLE)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if kind == "file":
            self._file(painter, rect, *item)
        else:
            if option.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(rect, QColor(C.HOVER))
                painter.fillRect(QRect(rect.left(), rect.top(), 2, rect.height()), QColor(C.SIGNAL))
            elif option.state & QStyle.StateFlag.State_MouseOver:
                painter.fillRect(rect, QColor(C.RAISED))
            self._line(painter, rect, *item)
        painter.restore()

    @staticmethod
    def _file(painter, rect, path: str, count: int):
        tag, color = file_tag(path)
        chip = QRectF(rect.left() + 10, rect.center().y() - 7, 28, 15)
        paint_tag(painter, chip, tag, color)
        place = PurePosixPath(path)
        name_font, small = mono(9, True), mono(8)
        x, room = int(chip.right()) + 8, rect.right() - int(chip.right()) - 40
        metrics = QFontMetrics(name_font)
        name = metrics.elidedText(place.name, Qt.TextElideMode.ElideMiddle, room)
        painter.setFont(name_font)
        painter.setPen(QColor(C.TEXT))
        painter.drawText(QRect(x, rect.top(), room, rect.height()), _MIDDLE, name)
        used = metrics.horizontalAdvance(name) + 10
        folder = "" if str(place.parent) == "." else str(place.parent)
        if folder and room - used > 40:
            painter.setFont(small)
            painter.setPen(QColor(C.FAINT))
            shown = QFontMetrics(small).elidedText(folder, Qt.TextElideMode.ElideLeft, room - used)
            painter.drawText(
                QRect(x + used, rect.top(), room - used, rect.height()), _MIDDLE, shown
            )
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        painter.drawText(
            rect.adjusted(0, 0, -10, 0), _MIDDLE | Qt.AlignmentFlag.AlignRight, str(count)
        )

    @staticmethod
    def _line(painter, rect, icon: str, tone: str, reference: Reference):
        icons.icon(icon, tone).paint(
            painter, QRect(rect.left() + 12, rect.center().y() - 6, 13, 13)
        )
        font, bold = mono(8.75), mono(8.75, True)
        metrics = QFontMetrics(font)
        painter.setFont(font)
        painter.setPen(QColor(C.FAINT))
        number = QRect(rect.left() + 28, rect.top(), 42, rect.height())
        painter.drawText(number, _MIDDLE | Qt.AlignmentFlag.AlignRight, str(reference.line))
        x, right = rect.left() + 80, rect.right() - 8
        lead = len(reference.text) - len(reference.text.lstrip())
        head = reference.text[lead : reference.column].expandtabs(4)
        name = reference.text[reference.column : reference.column + reference.length]
        tail = reference.text[reference.column + reference.length :].rstrip().expandtabs(4)[:300]
        width = QFontMetrics(bold).horizontalAdvance(name)
        # the name has to stay visible, so a long beginning is cut on its left
        head = metrics.elidedText(
            head,
            Qt.TextElideMode.ElideLeft,
            max(30, min(right - x - width - 40, (right - x) * 2 // 3)),
        )
        for text, used, color in ((head, font, C.DIM), (name, bold, C.SIGNAL), (tail, font, C.DIM)):
            room = right - x
            if room <= 4 or not text:
                continue
            painter.setFont(used)
            painter.setPen(QColor(color))
            shown = QFontMetrics(used)
            painter.drawText(
                QRect(x, rect.top(), room, rect.height()),
                _MIDDLE,
                shown.elidedText(text, Qt.TextElideMode.ElideRight, room),
            )
            x += shown.horizontalAdvance(text)


_MIDDLE = Qt.AlignmentFlag.AlignVCenter


@dataclass
class Step:
    """One name that was looked up, and how it was left."""

    found: Found
    mode: str
    row: int = -1
    untouched: bool = False
    # where the name was asked for, and the state of the repository back then
    place: Place | None = None
    age: int = 0


class Inspector(QWidget):
    """One page. `tools` answers questions about names and opens places; see CodeTools."""

    renamed = Signal()

    LIST_WIDTH = 440
    KEPT = 60

    def __init__(self, tools):
        super().__init__()
        self.setObjectName("content")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.tools = tools
        self.found: Found | None = None
        self.mode = "declaration"
        self.steps: list[Step] = []
        self.at = -1
        self._place: Place | None = None
        self._lost = False
        self._shown = ("", True)
        self._frame_number = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_head())
        layout.addWidget(self._build_body(), 1)
        layout.addWidget(self._build_foot())
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._spin)
        for part in (self.list, self.code, self.list.viewport(), self.code.viewport()):
            part.installEventFilter(self)
        self._update_arrows()

    def _build_head(self):
        head = QWidget()
        head.setObjectName("inspectorHead")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(head)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(6)
        self.back_button = tool_button("arrow-left", "Back (Alt+Left)", self.back)
        self.forward_button = tool_button("arrow-right", "Forward (Alt+Right)", self.forward)
        self.history_button = tool_button("history", "Searches")
        self.history_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.history_button)
        menu.aboutToShow.connect(lambda: self._fill_history(menu))
        self.history_button.setMenu(menu)
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        self.title = QLabel()
        self.title.setObjectName("popupTitle")
        self.title.setTextFormat(Qt.TextFormat.RichText)
        for part in (self.back_button, self.forward_button, self.history_button):
            row.addWidget(part)
        row.addSpacing(6)
        row.addWidget(self.icon)
        row.addWidget(self.title)
        row.addSpacing(8)
        self.declaration_chip = self._chip("declaration", "Declaration (F12)")
        self.references_chip = self._chip("references", "References in the repository (Shift+F12)")
        self.untouched_chip = self._chip("ring", "Only places the patch does not change", "warn")
        self.untouched_chip.setObjectName("chipWarn")
        self.declaration_chip.clicked.connect(lambda: self.show_mode("declaration"))
        self.references_chip.clicked.connect(lambda: self.show_mode("references"))
        self.untouched_chip.clicked.connect(lambda: self.show_mode("references"))
        for chip in (self.declaration_chip, self.references_chip, self.untouched_chip):
            row.addWidget(chip)
        row.addStretch()
        self.find_text = QLineEdit()
        self.find_text.setPlaceholderText("Search file")
        self.find_text.setFixedWidth(190)
        self.find_text.textChanged.connect(lambda: self._find(True))
        self.find_text.returnPressed.connect(self._find)
        self.find_text.installEventFilter(self)
        self.find_text.hide()
        self.find_button = tool_button("search", "Search file (Ctrl+F)", self.focus_find)
        self.go_button = tool_button("columns", "Show in Compare (Enter)", self.go, "signal")
        self.editor_button = tool_button("code", "Open in editor (Ctrl+E)", self.open_editor)
        for part in (self.find_text, self.find_button, self.go_button, self.editor_button):
            row.addWidget(part)
        return head

    def _build_body(self):
        self.list = QListWidget()
        self.list.setObjectName("places")
        self.list.setItemDelegate(PlaceDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setMinimumWidth(200)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._picked)
        self.list.itemDoubleClicked.connect(lambda *_: self.go())
        self.code = CompareEditor()
        self.code.has_names = True
        self.code.asked.connect(self.ask)
        self.code.menu_wanted.connect(self._menu)
        self.code.pointed.connect(
            lambda row, column: self.tools.hover.moved(self.code, row, column, self.place_of)
        )
        self.code.setObjectName("inspectorCode")
        self.code.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.message = QLabel()
        self.message.setObjectName("dim")
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.pages = QStackedWidget()
        self.pages.setMinimumWidth(240)
        self.pages.addWidget(self.code)
        self.pages.addWidget(self.message)
        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setHandleWidth(1)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.list)
        self.body.addWidget(self.pages)
        self.body.setStretchFactor(0, 0)
        self.body.setStretchFactor(1, 1)
        self.body.splitterMoved.connect(lambda *_: self.tools.keep_list_width(self.body.sizes()[0]))
        return self.body

    def _build_foot(self):
        foot = QWidget()
        foot.setObjectName("inspectorFoot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(foot)
        row.setContentsMargins(12, 4, 12, 5)
        self.where = QLabel()
        self.where.setObjectName("hoverPlace")
        self.where.setTextFormat(Qt.TextFormat.RichText)
        self.extra = QLabel()
        self.extra.setObjectName("faint")
        self.extra.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.where, 1)
        row.addWidget(self.extra)
        return foot

    @staticmethod
    def _chip(icon_name: str, tip: str, tone: str = "dim") -> QToolButton:
        chip = QToolButton()
        chip.setObjectName("chip")
        chip.setCheckable(True)
        chip.setIcon(icons.icon(icon_name, tone))
        chip.setIconSize(QSize(14, 14))
        chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        chip.setToolTip(tip)
        chip.setAccessibleName(tip.split(" (")[0])
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return chip

    # the names that were looked up

    def begin(self, mode: str, place: Place):
        """Search for the name at a place. It goes behind the one on screen, like a page in a
        browser."""
        self._leave()
        self.found, self.mode, self._lost, self._place = None, mode, True, place
        self.untouched_chip.setChecked(False)
        self._wait("Searching…")
        self.tools.search(self, place, self._arrived, self._failed)

    def _arrived(self, found: Found):
        del self.steps[self.at + 1 :]
        if self.steps and self.steps[-1].found == found:
            self.steps.pop()
        self.steps.append(Step(found, self.mode, place=self._place, age=self.tools.age))
        del self.steps[: -self.KEPT]
        self._show(len(self.steps) - 1)

    def _failed(self, text: str):
        """A keyword or another word without a declaration: stay where we were."""
        if self.steps:
            self._show(self.at)
            self.extra.setText(text)
        else:
            self._timer.stop()
            self._update_arrows()
            self.icon.setPixmap(icons.pixmap("info", "dim", 18, self.devicePixelRatioF()))
            self.title.clear()
            self.message.setText(text)

    def searching(self) -> bool:
        return self._timer.isActive()

    def interrupted(self):
        """The search was stopped, because files are written now."""
        if self.searching():
            self._failed("Stopped, files are being written")

    def _leave(self):
        if self.found is not None and 0 <= self.at < len(self.steps):
            step = self.steps[self.at]
            step.mode, step.row = self.mode, self.list.currentRow()
            step.untouched = self.untouched_chip.isChecked()

    def _show(self, at: int):
        self.at, self._lost = at, False
        step = self.steps[at]
        self.untouched_chip.setChecked(step.untouched)
        self.mode = step.mode
        self._show_found(step.found, step.row)
        self.refresh()

    def go_to_step(self, at: int):
        self._leave()
        self._show(at)

    def back(self):
        if self.back_button.isEnabled():
            self.go_to_step(self.at if self._lost else self.at - 1)

    def forward(self):
        if self.forward_button.isEnabled():
            self.go_to_step(self.at + 1)

    def refresh(self):
        """Look the name up again if the patch or its files are different since then."""
        if self.searching() or not self.isVisible() or not 0 <= self.at < len(self.steps):
            return
        workspace, step = self.tools.workspace(), self.steps[self.at]
        if workspace is None or step.place is None or step.age == self.tools.age:
            return
        age, self._shown = self.tools.age, ("", True)

        def done(found: Found):
            step.age = age
            if found.name == step.found.name and self.steps[self.at : self.at + 1] == [step]:
                self._leave()
                step.found = found
                self._show(self.at)

        self.tools.search(self, step.place, done, lambda _: None)

    def _update_arrows(self):
        searching = self.searching()
        self.back_button.setEnabled(not searching and (self.at > 0 or self._lost and self.at == 0))
        self.forward_button.setEnabled(
            not searching and not self._lost and self.at < len(self.steps) - 1
        )
        self.history_button.setEnabled(not searching and len(self.steps) > 1)

    def _fill_history(self, menu: QMenu):
        menu.clear()
        for i in range(len(self.steps) - 1, -1, -1):
            step = self.steps[i]
            best = step.found.declarations[0] if step.found.declarations else None
            icon = "references" if step.mode == "references" else "declaration"
            action = menu.addAction(
                icons.icon(icon, "signal" if i == self.at else "dim"),
                f"{best.container}::{step.found.name}"
                if best and best.container
                else step.found.name,
            )
            action.triggered.connect(partial(self.go_to_step, i))

    def heading(self) -> str:
        """The name on this page with its class."""
        found = self.found or (
            self.steps[self.at].found if 0 <= self.at < len(self.steps) else None
        )
        if found is None:
            return ""
        best = found.declarations[0] if found.declarations else None
        return f"{best.container}::{found.name}" if best and best.container else found.name

    # content

    def _wait(self, text: str):
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self.message.setText(text)
        self.pages.setCurrentIndex(1)
        self.title.setText(f'<span style="color:{C.DIM}">{html.escape(text)}</span>')
        for part in (self.declaration_chip, self.references_chip, self.untouched_chip):
            part.hide()
        for part in (self.go_button, self.editor_button):
            part.setEnabled(False)
        self.where.clear()
        self.extra.clear()
        self.list.setVisible(self.mode == "references")
        self.divide()
        self._timer.start()
        self._update_arrows()
        self._spin()

    def _spin(self):
        self._frame_number += 1
        frames = icons.spinner("signal", 18, self.devicePixelRatioF())
        self.icon.setPixmap(frames[self._frame_number % icons.SPINNER_FRAMES])

    def _show_found(self, found: Found, row: int = -1):
        self._timer.stop()
        self._update_arrows()
        self.found = found
        best = found.declarations[0] if found.declarations else None
        kind = best.kind if best else ""
        self.icon.setPixmap(
            icons.pixmap(
                kind_icon(kind) if kind else "search", "signal", 18, self.devicePixelRatioF()
            )
        )
        owner = (
            f'<span style="color:{C.DIM}">{html.escape(best.container)} › </span>'
            if (best and best.container)
            else ""
        )
        self.title.setText(f"{owner}<b>{html.escape(found.name)}</b>")
        self.show_mode(self.mode, row)
        self.renamed.emit()

    def _references(self) -> tuple[Reference, ...]:
        if self.untouched_chip.isChecked():
            return self.found.untouched
        return self.found.references

    def show_mode(self, mode: str, row: int = -1):
        if self.found is None:
            return
        self.mode = mode
        found = self.found
        declarations, references = found.declarations, found.references
        count = len(declarations)
        self.declaration_chip.setText(f" {count}" if count > 1 else "")
        self.declaration_chip.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if count > 1
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.references_chip.setText(f" {len(references)}{'+' if found.limited else ''}")
        self.untouched_chip.setText(f" {len(found.untouched)} not changed")
        for chip in (self.declaration_chip, self.references_chip, self.untouched_chip):
            fit_chip(chip)
        self.declaration_chip.setChecked(mode == "declaration")
        self.references_chip.setChecked(mode == "references")
        self.declaration_chip.setVisible(bool(declarations))
        self.references_chip.setVisible(bool(references))
        self.untouched_chip.setVisible(mode == "references" and bool(found.untouched))
        notes = []
        if mode == "references" and found.in_text:
            notes.append(f"{found.in_text} more in comments and text")
        if mode == "references" and found.elsewhere:
            notes.append(f"{found.elsewhere} in other languages")
        if found.limited:
            notes.append("Too many matches, not all are listed")
        self.extra.setText("   ".join(notes))
        self._fill(mode)
        self.list.setVisible(mode == "references" or count > 1)
        self.divide()
        first = next((i for i in range(self.list.count()) if self._entry(i)[0] != "file"), -1)
        if row < 0 and mode == "references":
            # start with a place that needs a look, if there is one
            row = next(
                (
                    i
                    for i in range(self.list.count())
                    if self._entry(i)[0] == "reference" and self._entry(i)[1][1] == "warn"
                ),
                first,
            )
        row = row if row >= 0 else first
        if row < 0:
            self.pages.setCurrentIndex(1)
            self.where.clear()
            for button in (self.go_button, self.editor_button):
                button.setEnabled(False)
            self.message.setText(
                f"No reference to {found.name} was found."
                if mode == "references"
                else f"{found.name} is not declared in {self.tools.repository_name()}.\n"
                "It probably comes from a library."
            )
            return
        self.list.setCurrentRow(row)
        if self.isVisible():
            (self.list if self.list.isVisibleTo(self) else self.code).setFocus()

    def _entry(self, row: int):
        return self.list.item(row).data(ROLE)

    def _fill(self, mode: str):
        self.list.blockSignals(True)
        self.list.clear()
        if mode == "declaration":
            for d in self.found.declarations:
                words = d.signature.split("\n")
                text = next((s for s in words if self.found.name in s), words[0]).strip()
                at = max(0, text.find(self.found.name))
                shown = Reference(d.path, d.line, at, len(self.found.name), text)
                tone = "error" if d.removed else "signal" if d.definition else "dim"
                self._add_file(d.path, sum(o.path == d.path for o in self.found.declarations))
                self._add("declaration", (kind_icon(d.kind), tone, shown), d)
        else:
            references = self._references()
            untouched = set(self.found.untouched)
            counts: dict[str, int] = {}
            for reference in references:
                counts[reference.path] = counts.get(reference.path, 0) + 1
            for reference in references:
                self._add_file(reference.path, counts[reference.path])
                look = (
                    ("declaration", "warn" if reference in untouched else "signal")
                    if reference.declaration
                    else ("check-circle", "ok")
                    if reference.changed
                    else ("ring", "warn")
                )
                self._add("reference", (*look, reference), reference)
        self.list.blockSignals(False)

    def _add_file(self, path: str, count: int):
        for i in range(self.list.count() - 1, -1, -1):
            kind, item = self._entry(i)
            if kind == "file":
                if item[0] == path:
                    return
                break
        item = QListWidgetItem()
        item.setData(ROLE, ("file", (path, count)))
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setToolTip(path)
        self.list.addItem(item)

    def _add(self, kind: str, look: tuple, source):
        item = QListWidgetItem()
        item.setData(ROLE, (kind, look))
        item.setData(ROLE + 1, source)
        words = {"check-circle": "Changed by the patch", "ring": "Not changed by the patch"}
        if look[:2] == ("declaration", "warn"):
            words["declaration"] = "Declaration, not changed by the patch"
        where = f" in {source.scope}" if isinstance(source, Reference) and source.scope else ""
        item.setToolTip(words.get(look[0], "Declaration") + where)
        self.list.addItem(item)

    def current(self):
        """The selected declaration or reference."""
        item = self.list.currentItem()
        return item.data(ROLE + 1) if item is not None else None

    def _picked(self, *_):
        entry = self.current()
        if entry is None or self.found is None:
            return
        after = self.found.after and not getattr(entry, "removed", False)
        declaration = entry if isinstance(entry, Declaration) else None
        self.where.setText(
            place_html(declaration)
            if declaration
            else f'<span style="color:{C.DIM}">{html.escape(entry.path)}:{entry.line}</span>'
            + (
                f'&nbsp;&nbsp;&nbsp;<span style="color:{C.FAINT}">{html.escape(entry.scope)}</span>'
                if entry.scope
                else ""
            )
        )
        self.go_button.setEnabled(self.tools.can_show(entry.path, after))
        self.editor_button.setEnabled(True)
        if self._shown == (entry.path, after) and self.pages.currentIndex() == 0:
            self._point(entry)
            return
        self.tools.load(self, entry.path, after, partial(self._loaded, entry, after))

    def _loaded(self, entry, after: bool, lines: tuple[Line, ...] | None):
        if self.current() is not entry:
            return
        if not lines:
            self.message.setText("This file cannot be shown.")
            self.pages.setCurrentIndex(1)
            return
        self._shown = (entry.path, after)
        self.code.set_lines(lines)
        self.code.overview.set_data(OverviewData.from_render(Rendered((), lines, (), "")))
        self.pages.setCurrentIndex(0)
        self._point(entry)

    def _point(self, entry):
        row = next((i for i, line in enumerate(self.code.lines) if line.number == entry.line), 0)
        text = self.code.lines[row].text if self.code.lines else ""
        name = self.found.name
        at = entry.column if isinstance(entry, Reference) else text.find(name)
        self.code.goto(row)
        self.code.set_active(row, row + 1)
        if at >= 0:
            begin, size = utf16_length(text[:at]), utf16_length(name)
            cursor = self.code.textCursor()
            cursor.setPosition(cursor.block().position() + begin)
            self.code.setTextCursor(cursor)
            self.code.show_words([self.code.word_mark(row, begin, size, C.SIGNAL_LINE)])

    # actions

    def place_of(self, row: int, column: int) -> Place | None:
        """A character of the shown code as a place of the repository."""
        if not 0 <= row < len(self.code.lines) or self.pages.currentIndex() != 0:
            return None
        line, (path, after) = self.code.lines[row], self._shown
        if line.number is None:
            return None
        return Place(path, line.number, character_index(line.text, max(0, column)), after)

    def ask(self, mode: str, row: int = -1, column: int = -1, other: bool = False):
        """Follow a name inside the shown code, here or with `other` on a new page."""
        if self.found is None or not self.code.lines or self.pages.currentIndex() != 0:
            return
        by_key = row < 0
        if by_key:
            row, column = self.code.current_place()
        word = self.code.word(row, column)
        text = self.code.document().findBlockByNumber(row).text()
        name = text_of(text, *word) if word else ""
        path = self._shown[0]
        if not word or by_key and (name == self.found.name or is_keyword(name, path)):
            step = self.steps[self.at]
            if other and step.place is not None:
                self.tools.inspectors.open(mode, step.place)
            else:
                self.show_mode(mode)
            return
        place = self.place_of(row, word[0])
        if place is None or not self.tools.ready():
            return
        if other:
            self.tools.inspectors.open(mode, place)
        else:
            self.begin(mode, place)

    def _menu(self, row: int, column: int, point: QPoint):
        named = column >= 0 and self.found is not None and self.code.word(row, column) is not None
        menu = QMenu(self)
        add_lookups(
            menu,
            named,
            lambda mode, other: self.ask(mode, row, column, other),
            "in new tab",
        )
        menu.addSeparator()
        action = menu.addAction(icons.icon("copy"), "Copy\tCtrl+C")
        action.setEnabled(self.code.textCursor().hasSelection())
        action.triggered.connect(self.code.copy)
        action = menu.addAction(icons.icon("code"), "Open in editor\tCtrl+E")
        action.setEnabled(self.current() is not None)
        action.triggered.connect(self.open_editor)
        menu.exec(point)
        menu.deleteLater()

    def go(self):
        """Show the place in the comparison, or in the editor if the patch leaves the file."""
        entry = self.current()
        if entry is None or self.found is None:
            return
        after = self.found.after and not getattr(entry, "removed", False)
        column = entry.column if isinstance(entry, Reference) else -1
        if self.tools.can_show(entry.path, after):
            self.tools.show_place(entry.path, entry.line, after, column, self.found.name)
        else:
            self.open_editor()

    def open_editor(self):
        """The line at the cursor, or the selected place while the list has the focus."""
        entry = self.current()
        if entry is None:
            return
        line = entry.line
        if not self.list.hasFocus() and self._shown[0] == entry.path:
            line = self.code.current_line_number() or line
        self.tools.open_editor(entry.path, line)

    # find in the shown file

    def focus_find(self):
        self.find_text.show()
        self.find_text.setFocus()
        self.find_text.selectAll()

    def _find(self, stay: bool = False, back: bool = False):
        text = self.find_text.text()
        found = not text or self.code.find_text(text, stay, back)
        if self.find_text.property("missing") != (not found):
            self.find_text.setProperty("missing", not found)
            self.find_text.style().unpolish(self.find_text)
            self.find_text.style().polish(self.find_text)

    def _close_find(self):
        self.find_text.clear()
        self.find_text.hide()
        self.code.setFocus()

    # window

    def divide(self):
        """The list keeps its width, the code gets the rest."""
        if self.list.isVisibleTo(self):
            wide = min(self.tools.list_width(self.LIST_WIDTH), self.width() * 45 // 100)
            wide = max(200, wide)
            self.body.setSizes([wide, max(0, self.width() - wide)])

    def showEvent(self, event):
        super().showEvent(event)
        self.tools.dress(self.code)
        self.divide()
        self.refresh()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if event.key() == Qt.Key.Key_Escape:
                if watched is self.find_text or self.find_text.isVisible():
                    self._close_find()
                else:
                    self.tools.show_compare()
                return True
            if watched is self.find_text:
                if enter and shift:
                    self._find(back=True)
                    return True
                return super().eventFilter(watched, event)
            if enter:
                self.go()
                return True
            alt = event.modifiers() & Qt.KeyboardModifier.AltModifier
            if event.key() == Qt.Key.Key_Backspace or alt and event.key() == Qt.Key.Key_Left:
                self.back()
                return True
            if alt and event.key() == Qt.Key.Key_Right:
                self.forward()
                return True
        if event.type() == QEvent.Type.MouseButtonPress:
            # the side buttons of a mouse
            if event.button() == Qt.MouseButton.BackButton:
                self.back()
                return True
            if event.button() == Qt.MouseButton.ForwardButton:
                self.forward()
                return True
        return super().eventFilter(watched, event)


def text_of(text: str, start: int, length: int) -> str:
    """Part of a text, with a position and a length counted like Qt does."""
    return text[character_index(text, start) : character_index(text, start + length)]


def add_lookups(menu: QMenu, named: bool, ask, elsewhere: str = ""):
    """The entries for a name. `elsewhere` names the second place where they can open."""
    from .keys import KEYS

    for icon, text, _, mode in MODES:
        action = menu.addAction(icons.icon(icon, "signal"), f"{text}\t{KEYS[mode]}")
        action.setEnabled(named)
        action.triggered.connect(partial(ask, mode, False))
    if elsewhere:
        menu.addSeparator()
        for icon, _, short, mode in MODES:
            keys = KEYS[f"{mode}_other"]
            action = menu.addAction(icons.icon(icon, "dim"), f"{short} {elsewhere}\t{keys}")
            action.setEnabled(named)
            action.triggered.connect(partial(ask, mode, True))


class Inspectors(QObject):
    """The inspector pages of one patch, in the row of tabs behind the log."""

    def __init__(self, tools, tabs):
        super().__init__(tools)
        self.tools, self.tabs = tools, tabs
        self.pages: list[Inspector] = []
        # the page a question from the comparison can go to
        self.last: Inspector | None = None
        tabs.currentChanged.connect(self._changed)
        tabs.tabBar().installEventFilter(self)

    def current(self) -> Inspector | None:
        page = self.tabs.currentWidget()
        return page if isinstance(page, Inspector) else None

    def open(self, mode: str, place: Place) -> Inspector:
        """Search on a new page and show it."""
        if len(self.pages) >= MAX_INSPECTORS:
            self.tools.tab._status(f"{MAX_INSPECTORS} inspectors open, last one used")
            return self.reuse(mode, place)
        page = Inspector(self.tools)
        self.pages.append(page)
        index = self.tabs.addTab(page, icons.icon("inspect", "signal"), "Inspector")
        close = tool_button("x", "Close (Ctrl+W)", partial(self.close, page))
        close.setIconSize(QSize(12, 12))
        close.setFixedSize(20, 16)
        close.setObjectName("closePage")
        # PySide does not keep the button alive by itself
        close.setParent(self.tabs.tabBar())
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
        page.renamed.connect(partial(self._name, page))
        self.tabs.setCurrentIndex(index)
        self._name(page)
        page.begin(mode, place)
        return page

    def reuse(self, mode: str, place: Place) -> Inspector:
        """Search on the page that was used last."""
        page = self.last
        if page is None:
            return self.open(mode, place)
        self.tabs.setCurrentWidget(page)
        page.begin(mode, place)
        return page

    def toggle(self):
        """Between the comparison and the page that was used last."""
        if self.current() is not None:
            self.tools.show_compare()
        elif self.last is not None:
            self.tabs.setCurrentWidget(self.last)
        else:
            self.tools.tab._status("No inspector open")

    def close(self, page: Inspector):
        if page not in self.pages:
            return
        self.tools.end(page)
        position = self.pages.index(page)
        self.pages.remove(page)
        if self.last is page:
            self.last = self.pages[min(position, len(self.pages) - 1)] if self.pages else None
        if self.current() is page:
            if self.last is not None:
                self.tabs.setCurrentWidget(self.last)
            else:
                self.tools.show_compare()
        self.tabs.removeTab(self.tabs.indexOf(page))
        page.deleteLater()
        self.tools.tab.name_pages()

    def close_others(self, page: Inspector | None = None):
        for other in list(self.pages):
            if other is not page:
                self.close(other)

    def refresh(self):
        page = self.current()
        if page is not None:
            page.refresh()

    def interrupted(self):
        for page in self.pages:
            page.interrupted()

    def _changed(self, _):
        self.tools.hover.hide()
        page = self.current()
        if page is not None:
            self.last = page

    def _name(self, page: Inspector):
        index = self.tabs.indexOf(page)
        if index >= 0:
            name = page.found.name if page.found else ""
            shown = name if len(name) <= 22 else f"{name[:12]}…{name[-9:]}"
            self.tabs.setTabText(index, shown.replace("&", "&&") or "Inspector")
            self.tools.tab.name_pages()

    def eventFilter(self, bar, event):
        if event.type() == QEvent.Type.MouseButtonRelease:
            page = self.tabs.widget(bar.tabAt(event.position().toPoint()))
            if event.button() == Qt.MouseButton.MiddleButton and isinstance(page, Inspector):
                self.close(page)
                return True
        if event.type() == QEvent.Type.ContextMenu:
            page = self.tabs.widget(bar.tabAt(event.pos()))
            if isinstance(page, Inspector):
                self._tab_menu(page, event.globalPos())
                return True
        return super().eventFilter(bar, event)

    def _tab_menu(self, page: Inspector, point: QPoint):
        menu = QMenu(self.tabs)
        menu.addAction("Close\tCtrl+W", partial(self.close, page))
        others = menu.addAction("Close other inspectors", partial(self.close_others, page))
        others.setEnabled(len(self.pages) > 1)
        menu.addAction("Close all inspectors", self.close_others)
        menu.exec(point)
        menu.deleteLater()
