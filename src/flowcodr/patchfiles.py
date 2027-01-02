"""The files of a patch beside the comparison, in the order they are best read. Lines between the
sections say what comes next, like the days in a list of commits."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTreeWidget, QTreeWidgetItem

from . import icons
from .components import (
    ROLE_INDEX,
    ROLE_INFO,
    ROLE_STUDY,
    FileDelegate,
    FileNote,
    SectionRow,
    file_tag,
    paint_day,
)
from .overview import ChangeCountDelegate
from .rules import LEVELS
from .study import Study
from .triage import RISKY, SIGN, Order

LEVEL_ORDER = [name for name, _ in LEVELS]


@dataclass(frozen=True)
class _Head:
    """What `paint_day` draws."""

    text: str
    date: str = ""
    note: str = ""


def described(reason) -> str:
    """A sign of a risk as a line of a tooltip."""
    text = reason.text
    if reason.line:
        text += f", line {reason.line}" + ("" if reason.after else " before the patch")
    return text + (f" and {reason.more} more" if reason.more else "")


class PatchFiles(QTreeWidget):
    """Every file has its number in the patch, which is not its place in the list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # the heads with the files below them. Qt scrolls already while the list is set up
        self._heads: list[tuple[QTreeWidgetItem, tuple[int, ...]]] = []
        self.setObjectName("files")
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setItemDelegateForColumn(0, FileDelegate(self))
        self.setItemDelegateForColumn(1, ChangeCountDelegate(self))
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setUniformRowHeights(False)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(16)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.header().setStretchLastSection(False)
        self._items: list[QTreeWidgetItem] = []
        self._order: tuple[int, ...] = ()
        self._sections: tuple = ()
        self._needle = ""
        self.verticalScrollBar().valueChanged.connect(lambda _: self._repaint_head())

    def show_patch(self, patch, study: Study, order: Order):
        """Fill the list with the files of another patch."""
        with QSignalBlocker(self):
            self.clear()
            self._items, self._heads, self._order, self._sections = [], [], (), ()
            self._needle = ""
            for index, change in enumerate(patch.files):
                info = "binary" if change.binary else f"−{change.removed:,}  +{change.added:,}"
                path = PurePosixPath(change.path)
                folder = str(path.parent) if str(path.parent) != "." else ""
                item = QTreeWidgetItem([change.path, info])
                item.setData(0, ROLE_INDEX, index)
                tag, color = file_tag(change.path, change.binary)
                item.setData(0, ROLE_INFO, (path.name, folder, change.kind, tag, color, "new"))
                if not change.binary:
                    item.setData(1, ROLE_INDEX, (change.removed, change.added))
                    item.setToolTip(
                        1, f"Patch: {change.removed:,} lines removed, {change.added:,} lines added"
                    )
                self._items.append(item)
            self._tips = [
                f"{change.kind}: {change.old or '∅'} → {change.new or '∅'}"
                for change in patch.files
            ]
            self.show_study(study, order)

    def show_study(self, study: Study, order: Order):
        """What was found out about the files, which can change their order. The chosen file and
        its place on the screen stay."""
        for index, found in enumerate(study.files[: len(self._items)]):
            self._describe(index, found)
        sections = study.sections
        if sections == self._sections and self._order:
            return
        self._sections, self._order = sections, study.order
        chosen = self.currentItem()
        bar = self.verticalScrollBar()
        place = self.visualItemRect(chosen).top() if chosen is not None else 0
        with QSignalBlocker(self):
            # the items are only taken out, so they keep everything they know
            while self.topLevelItemCount():
                self.takeTopLevelItem(self.topLevelItemCount() - 1)
            self._heads = []
            several = len(sections) > 1 or (len(sections) == 1 and sections[0][0] == RISKY)
            for name, files in sections:
                if name and several:
                    self._add_head(name, files, order)
                for index in files:
                    self.addTopLevelItem(self._items[index])
            self._hide()
            if chosen is not None:
                self.setCurrentItem(chosen)
        if chosen is not None:
            self.updateGeometries()
            bar.setValue(bar.value() + self.visualItemRect(chosen).top() - place)
            self._keep_below_head(self.indexFromItem(chosen))

    def _add_head(self, name: str, files: tuple[int, ...], order: Order):
        icon, tone = order.icon_of(name)
        head = QTreeWidgetItem([order.name_of(name)])
        head.setData(0, ROLE_INFO, SectionRow(order.name_of(name), icon, tone, len(files)))
        # nothing to choose, neither with the mouse nor with the keys
        head.setFlags(Qt.ItemFlag.NoItemFlags)
        self.addTopLevelItem(head)
        head.setFirstColumnSpanned(True)
        self._heads.append((head, files))

    def _describe(self, index: int, found):
        item, reasons, findings = self._items[index], found.verdict.reasons, found.findings
        worst = min((LEVEL_ORDER.index(f.level) for f in findings), default=-1)
        note = FileNote(
            reasons[0].text if reasons else "",
            max(0, len(reasons) - 1),
            len(findings),
            LEVEL_ORDER[worst] if worst >= 0 else "",
        )
        if item.data(0, ROLE_STUDY) != note:
            item.setData(0, ROLE_STUDY, note)
            item.setSizeHint(0, QSize())
        tip = [self._tips[index]]
        weights = sorted(reasons, key=lambda reason: -SIGN[reason.sign].weight)
        tip += [described(reason) for reason in weights]
        if findings:
            tip.append(f"{len(findings)} against your rules")
        item.setToolTip(0, "\n".join(tip))

    # files

    def item_of(self, index: int) -> QTreeWidgetItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def index_at(self, point) -> int:
        """The number of the file at a point, or -1."""
        item = self.itemAt(point)
        index = item.data(0, ROLE_INDEX) if item is not None else None
        return -1 if index is None else index

    def section_at(self, point) -> tuple[int, ...]:
        """The files of the section whose line is at a point."""
        item = self.itemAt(point)
        return next((files for head, files in self._heads if head is item), ())

    def shown(self) -> list[int]:
        """The numbers of the files on the list, from top to bottom."""
        return [index for index in self._order if not self._items[index].isHidden()]

    def set_state(self, index: int, state: str):
        item = self.item_of(index)
        info = item.data(0, ROLE_INFO) if item is not None else None
        if info and info[5] != state:
            item.setData(0, ROLE_INFO, (*info[:5], state))

    def reveal(self, index: int):
        """Show a file although it does not fit the search."""
        item = self.item_of(index)
        if item is not None and item.isHidden():
            item.setHidden(False)
            self._hide_heads()

    def search(self, text: str):
        self._needle = text.casefold()
        self._hide()

    def _hide(self):
        for index in self._order:
            item = self._items[index]
            item.setHidden(bool(self._needle) and self._needle not in item.text(0).casefold())
        self._hide_heads()

    def _hide_heads(self):
        for head, files in self._heads:
            head.setHidden(all(self._items[index].isHidden() for index in files))

    def sections(self) -> Iterable[tuple[str, tuple[int, ...]]]:
        return self._sections

    # the line of a section stays in sight

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        super().scrollTo(index, hint)
        self._keep_below_head(index)

    def _keep_below_head(self, index):
        """The line of the section must not cover the chosen file."""
        above = self.visualRect(index).top()
        if self._heads and index.isValid() and -FileDelegate.HEAD < above < FileDelegate.HEAD:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - (FileDelegate.HEAD - above))

    def _repaint_head(self):
        self.viewport().update(QRect(0, 0, self.viewport().width(), FileDelegate.HEAD * 2))

    def pinned(self) -> tuple[SectionRow, int] | None:
        """The section whose line scrolled away above, and how far the next one pushes it."""
        above, shift = None, 0
        for head, _ in self._heads:
            if head.isHidden():
                continue
            top = self.visualItemRect(head).top()
            if top < 0:
                above, shift = head, 0
            else:
                shift = min(0, top - FileDelegate.HEAD) if above is not None else 0
                break
        return (above.data(0, ROLE_INFO), shift) if above is not None else None

    def paintEvent(self, event):
        super().paintEvent(event)
        pinned = self.pinned() if self._heads else None
        if pinned is None:
            return
        row, shift = pinned
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRect(0, shift, self.viewport().width(), FileDelegate.HEAD)
        painter.fillRect(area, self.palette().base())
        paint_section(painter, area, row, self.font())
        painter.end()

    def changeEvent(self, event):
        super().changeEvent(event)
        self.viewport().update()


def paint_section(painter: QPainter, rect: QRect, row: SectionRow, font: QFont):
    """The sign and the name of a section, how many files it has, and a line to the edge."""
    strong, small = QFont(font), QFont(font)
    strong.setPixelSize(12)
    strong.setWeight(QFont.Weight.DemiBold)
    small.setPixelSize(11)
    area = QRect(rect.left() + 9, rect.center().y() - 6, 13, 13)
    icons.icon(row.icon, row.tone).paint(painter, area)
    place = QRect(rect.left() + 16, rect.top(), rect.width() - 22, rect.height())
    paint_day(painter, place, _Head(row.text, f"{row.count:,}"), strong, small)
