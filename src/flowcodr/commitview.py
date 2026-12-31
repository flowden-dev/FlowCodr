"""The commits of one or several repositories: the list, one commit, and what it changed."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path, PurePosixPath

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QMenu,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import commits, helpers, icons
from .commits import Changed, Commit, Details
from .components import (
    ROLE_INFO,
    ElidedLabel,
    FileList,
    FileRow,
    mono,
    rule,
)
from .glide import COMPLETE, WRAPPED
from .hints import Hint, hint, pressed
from .jobs import Job
from .popups import tool_button
from .sidepanel import PanelHeader
from .theme import C, shown
from .widgets import DiffView, prepared

# rows of a list with many repositories. Older ones are in the list of their repository
SHOWN = 2000
# the colors of the people, readable in both themes. Red and green mean something else
PEOPLE = ("#3fdcf5", "#c792ea", "#ffd166", "#8fc7ff", "#ff8f6b")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# after so many characters a message is only in the repository
MAX_MESSAGE = 20_000


@dataclass(frozen=True)
class Head:
    """A line between the commits, such as a day."""

    text: str


@dataclass(frozen=True)
class Older:
    """The last line while there are more commits."""

    root: str


def ago(moment: float, now: float | None = None) -> str:
    """How long ago, and the date for everything older than a week."""
    present = datetime.now() if now is None else datetime.fromtimestamp(now)
    then = datetime.fromtimestamp(moment)
    seconds = (present - then).total_seconds()
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if then.date() == present.date() or seconds < 6 * 3600:
        return f"{int(seconds // 3600)} h ago"
    days = (present.date() - then.date()).days
    if days < 8:
        return "yesterday" if days == 1 else f"{days} days ago"
    return f"{then:%Y-%m-%d}"


def exact(moment: float) -> str:
    return f"{datetime.fromtimestamp(moment):%Y-%m-%d %H:%M}"


def day_name(day: date, today: date) -> str:
    if day >= today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    if today - day < timedelta(days=7):
        return DAYS[day.weekday()]
    return f"{day:%Y-%m-%d}"


def initials(name: str) -> str:
    words = [word for word in name.replace("-", " ").replace("_", " ").split() if word[0].isalnum()]
    if not words:
        return "?"
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


@lru_cache(maxsize=512)
def person_color(name: str) -> str:
    """The same person has the same color everywhere."""
    return PEOPLE[hashlib.md5(name.casefold().encode(), usedforsecurity=False).digest()[0] % 5]


def paint_person(painter: QPainter, area: QRectF, name: str):
    color = QColor(shown(person_color(name)))
    fill = QColor(color)
    fill.setAlpha(44)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawEllipse(area)
    painter.setPen(color)
    painter.drawText(area, Qt.AlignmentFlag.AlignCenter, initials(name))


class Person(QWidget):
    """The round sign of a person."""

    def __init__(self, size: int = 28, parent=None):
        super().__init__(parent)
        self.name = ""
        self.setFixedSize(size, size)

    def set_name(self, name: str):
        self.name = name
        self.update()

    def paintEvent(self, event):
        if self.name:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            font = QFont(self.font())
            font.setPointSizeF(self.width() * 0.33)
            font.setBold(True)
            painter.setFont(font)
            paint_person(painter, QRectF(self.rect()), self.name)


def with_heads(found: Sequence[Commit], single: bool, older: str = "") -> list:
    """The commits under their days. In one repository those that are not here yet come first."""
    today = date.today()
    rows, last = [], ""
    waiting = [commit for commit in found if commit.incoming] if single else []
    if waiting:
        rows += [Head("Not pulled"), *waiting]
    for commit in found:
        if waiting and commit.incoming:
            continue
        name = day_name(datetime.fromtimestamp(commit.when).date(), today)
        if name != last:
            rows.append(Head(name))
            last = name
        rows.append(commit)
    if older:
        rows.append(Older(older))
    return rows


class CommitModel(QAbstractListModel):
    """Holds plain rows, so thousands of commits need no object of Qt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list = []

    def set_rows(self, rows: list):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def flags(self, index):
        if not index.isValid() or isinstance(self.rows[index.row()], Head):
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == ROLE_INFO:
            return row
        if isinstance(row, Commit):
            if role == Qt.ItemDataRole.ToolTipRole:
                state = "\nNot pulled" if row.incoming else "\nNot pushed" if row.outgoing else ""
                return f"{row.subject}\n{row.author}, {exact(row.when)}\n{row.oid[:10]}{state}"
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
                return f"{row.subject}, {row.author}, {ago(row.when)}"
        elif role == Qt.ItemDataRole.DisplayRole:
            return row.text if isinstance(row, Head) else "Older commits"
        return None


class CommitDelegate(QStyledItemDelegate):
    """Who, what, where and when on one line."""

    HEIGHT = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.several = False
        self.widths = 0, 0
        # how the repositories are called in the list beside this one
        self.names: dict[str, str] = {}
        self.set_fonts()

    def name_of(self, root: str) -> str:
        return self.names.get(root) or Path(root).name

    def set_fonts(self):
        """Kept, because a new font has to look for its characters with every row."""
        self.font = QFont(self.parent().font())
        self.small = QFont(self.font)
        self.small.setPointSizeF(9)
        self.code = mono(8.75)
        self.sign = QFont(self.font)
        self.sign.setPointSizeF(6.6)
        self.sign.setBold(True)
        self.metrics, self.code_metrics = QFontMetrics(self.font), QFontMetrics(self.code)

    def measure(self, rows: list, several: bool):
        """The names of people and repositories form two columns."""
        self.several = several
        # the style sheet sets the font of the list only now
        self.parent().ensurePolished()
        self.set_fonts()
        metrics, small = self.metrics, self.code_metrics
        found = [row for row in rows if isinstance(row, Commit)]
        people = {commit.author for commit in found}
        places = {self.name_of(root) for root in {c.root for c in found}} if several else ()
        self.widths = (
            min(150, max(map(metrics.horizontalAdvance, people), default=0) + 2),
            min(170, max(map(small.horizontalAdvance, places), default=0) + 2),
        )

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, painter, option, index):
        row, rect = index.data(ROLE_INFO), option.rect
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font, small, metrics = self.font, self.small, self.metrics
        if isinstance(row, Head):
            painter.setFont(small)
            painter.setPen(QColor(C.DIM))
            painter.drawText(rect.adjusted(14, 0, -12, -5), Qt.AlignmentFlag.AlignBottom, row.text)
            painter.restore()
            return
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        if chosen:
            painter.fillRect(rect, QColor(C.SIGNAL_SOFT))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.ROW))
        if isinstance(row, Older):
            painter.setFont(font)
            painter.setPen(QColor(C.SIGNAL))
            painter.drawText(rect.adjusted(66, 0, -12, 0), middle, "Older commits")
            painter.restore()
            return
        y = rect.center().y()
        self._paint_state(painter, QRect(rect.left() + 14, y - 6, 13, 13), row)
        painter.setFont(self.sign)
        paint_person(painter, QRectF(rect.left() + 36, y - 9.5, 20, 20), row.author)
        people, places = self.widths
        painter.setFont(font)
        left, right = rect.left() + 66, rect.right() - 14
        # a narrow list leaves out the repository first, and then the name of the person
        wide_enough = rect.width() >= 560, rect.width() >= 420
        if wide_enough[1]:
            painter.setPen(QColor(C.TEXT if chosen else C.DIM))
            name = metrics.elidedText(row.author, Qt.TextElideMode.ElideRight, people)
            painter.drawText(QRect(left, rect.top(), people, rect.height()), middle, name)
            left += people + 18
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        # the day is above it already
        when = ago(row.when)
        if not (row.incoming and not self.several) and not when.endswith(
            ("now", "min ago", "h ago")
        ):
            when = f"{datetime.fromtimestamp(row.when):%H:%M}"
        wide = 74
        far = middle | Qt.AlignmentFlag.AlignRight
        painter.drawText(QRect(right - wide, rect.top(), wide, rect.height()), far, when)
        right -= wide + 14
        if self.several and wide_enough[0]:
            painter.setFont(self.code)
            name = self.code_metrics.elidedText(
                self.name_of(row.root), Qt.TextElideMode.ElideMiddle, places
            )
            painter.drawText(QRect(right - places, rect.top(), places, rect.height()), far, name)
            right -= places + 18
        painter.setFont(font)
        painter.setPen(QColor(C.SIGNAL if chosen else C.TEXT))
        room = max(0, right - left)
        text = metrics.elidedText(row.subject, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRect(left, rect.top(), room, rect.height()), middle, text)
        painter.restore()

    @staticmethod
    def _paint_state(painter: QPainter, place: QRect, commit: Commit):
        if commit.incoming:
            icons.icon("download", "signal").paint(painter, place)
        elif commit.outgoing:
            icons.icon("upload", "warn").paint(painter, place)
        elif commit.new:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.SIGNAL))
            painter.drawEllipse(QRectF(place.center().x() - 2.5, place.center().y() - 2.5, 6, 6))


class CommitList(QListView):
    picked = Signal(object)
    opened = Signal(object)
    older_wanted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("commits")
        self.setAccessibleName("Commits")
        self.setModel(CommitModel(self))
        self.setItemDelegate(CommitDelegate(self))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # until the user chose a commit, the latest one is shown
        self.touched = False
        self.clicked.connect(self._clicked)
        self.activated.connect(self._activated)

    def rows(self) -> list:
        return self.model().rows

    def current(self) -> Commit | None:
        row = self.currentIndex().data(ROLE_INFO)
        return row if isinstance(row, Commit) else None

    def show_rows(self, rows: list, several: bool):
        """Keeps the chosen commit and what is on screen, also when others came above it."""
        if rows == self.rows() and several == self.itemDelegate().several:
            return
        before, bar = self.current(), self.verticalScrollBar()
        line = self.itemDelegate().HEIGHT
        at = self.currentIndex().row() * line - bar.value() if before is not None else 0
        top = bar.value() == 0
        self.itemDelegate().measure(rows, several)
        self.model().set_rows(rows)
        found = None
        if before is not None and self.touched:
            found = next(
                (
                    i
                    for i, row in enumerate(rows)
                    if isinstance(row, Commit) and row.oid == before.oid
                ),
                None,
            )
        first = next((i for i, row in enumerate(rows) if isinstance(row, Commit)), None)
        wanted = first if found is None else found
        if wanted is not None:
            self.setCurrentIndex(self.model().index(wanted))
        if found is None or top:
            self.scrollToTop()
        else:
            self.updateGeometries()
            bar.setValue(found * line - at)
        if wanted is None:
            self.picked.emit(None)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        row = current.data(ROLE_INFO)
        if isinstance(row, Commit):
            self.picked.emit(row)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.itemDelegate().set_fonts()

    def _clicked(self, index):
        row = index.data(ROLE_INFO)
        if isinstance(row, Older):
            self.older_wanted.emit(row.root)

    def _activated(self, index):
        row = index.data(ROLE_INFO)
        if isinstance(row, Older):
            self.older_wanted.emit(row.root)
        elif isinstance(row, Commit):
            self.opened.emit(row)

    def mousePressEvent(self, event):
        self.touched = True
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        self.touched = True
        if event.matches(QKeySequence.StandardKey.Copy):
            commit = self.current()
            if commit is not None:
                QApplication.clipboard().setText(commit.oid)
            return
        super().keyPressEvent(event)


class CommitDetail(QWidget):
    """One commit: the whole message, who made it, when, and the files."""

    # a file of the commit on screen, and whether somebody chose it
    file_picked = Signal(int, bool)
    ready = Signal()

    def __init__(self, host, panels):
        super().__init__()
        self.host = host
        self.setObjectName("sidebar")
        self.commit: Commit | None = None
        self.details: Details | None = None
        self._job: Job | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(PanelHeader.HEIGHT)
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 0, 6, 0)
        row.setSpacing(4)
        title = QLabel("Commit")
        title.setObjectName("section")
        row.addWidget(title)
        row.addStretch(1)
        self.web_button = tool_button("external", "Open in browser", self._open_page)
        self.copy_button = tool_button("copy", "Copy commit ID", self._copy)
        for button in (self.web_button, self.copy_button):
            button.setFixedSize(24, 26)
            row.addWidget(button)
        column.addWidget(head)
        column.addWidget(rule())
        self.message = QScrollArea()
        self.message.setWidgetResizable(True)
        self.message.setFrameShape(QFrame.Shape.NoFrame)
        self.message.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        words = QVBoxLayout(page)
        words.setContentsMargins(12, 12, 12, 12)
        words.setSpacing(10)
        self.subject = QLabel()
        self.subject.setObjectName("commitSubject")
        words.addWidget(self.subject)
        who = QHBoxLayout()
        who.setSpacing(10)
        self.person = Person()
        who.addWidget(self.person)
        names = QVBoxLayout()
        names.setSpacing(1)
        self.author = ElidedLabel()
        self.when = QLabel()
        self.when.setObjectName("patchMeta")
        names.addWidget(self.author)
        names.addWidget(self.when)
        who.addLayout(names, 1)
        words.addLayout(who)
        self.body = QLabel()
        self.body.setObjectName("commitBody")
        words.addWidget(self.body)
        words.addStretch(1)
        for label in (self.subject, self.body):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label in (self.subject, self.body, self.author, self.when):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWidget(page)
        column.addWidget(self.message)
        self.line = rule()
        column.addWidget(self.line)
        self.summary = QLabel()
        self.summary.setObjectName("patchMeta")
        self.summary.setContentsMargins(12, 9, 12, 7)
        column.addWidget(self.summary)
        self.files = FileList()
        self.files.setObjectName("historyFiles")
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.files.itemClicked.connect(lambda _: self._pick(True))
        self.files.itemActivated.connect(lambda _: self._pick(True))
        self.files.currentRowChanged.connect(lambda _: self._pick(False))
        column.addWidget(self.files, 1)
        self.setMinimumWidth(280)
        # the buttons and files of the last commit stay while the next one is read in a moment
        self._late = QTimer(self)
        self._late.setSingleShot(True)
        self._late.setInterval(150)
        self._late.timeout.connect(self._show_files)
        self.show_commit(None)

    def show_commit(self, commit: Commit | None):
        same = commit is not None and self.commit is not None and commit.oid == self.commit.oid
        self.commit = commit
        if same:
            self._show_times()
            return
        self.stop()
        self.details = None
        for part in (self.message, self.line, self.summary, self.copy_button):
            part.setVisible(commit is not None)
        self.web_button.setVisible(False)
        if commit is None:
            self.files.show_rows(())
            return
        self.subject.setText(commit.subject)
        self.person.set_name(commit.author)
        self.author.setText(commit.author)
        self.author.setToolTip(commit.email)
        self.body.hide()
        self._show_times()
        self._fit()
        self._read()

    def _read(self):
        engine, commit = self.host.engine, self.commit
        if engine is None:
            return
        job = self._job = Job(lambda: commits.details(engine, commit), self)

        def finished():
            job.deleteLater()
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Commit %s: %s", commit.oid, job.error)
                self._show_files(str(job.error).splitlines()[0])
                return
            self.details = job.value
            self._show_details()
            self.ready.emit()

        self._late.start()
        job.finished.connect(finished)
        job.start()

    def stop(self):
        """Nobody waits for the commit any more. It ends in the background."""
        self._late.stop()
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            self.host.retire(job)

    def _show_times(self):
        commit = self.commit
        self.when.setText(f"{ago(commit.when)}   {commit.oid[:10]}")
        times = exact(commit.when)
        if abs(commit.written - commit.when) > 60:
            times = f"Written {exact(commit.written)}\nCommitted {times}"
        self.when.setToolTip(f"{times}\n{commit.oid}")

    def _show_details(self):
        found = self.details
        body = found.body
        # the first paragraph is above already
        head, _, rest = body.partition("\n\n")
        if " ".join(head.split()) == found.commit.subject.strip():
            body = rest
        body = body.strip()
        if len(body) > MAX_MESSAGE:
            body = body[:MAX_MESSAGE].rstrip() + "…"
        self.body.setText(body)
        self.body.setVisible(bool(body))
        if found.committer and found.committer != found.commit.author:
            self.author.setToolTip(f"{found.commit.email}\nCommitted by {found.committer}")
        self.web_button.setVisible(bool(found.address))
        self._fit()
        self._show_files()

    def _show_files(self, problem: str = ""):
        self._late.stop()
        found = self.details
        if found is None:
            self.summary.setText(problem)
            self.files.show_rows(())
            return
        files = found.files
        count = "1 file" if len(files) == 1 else f"{len(files):,} files"
        counts = [file.counts for file in files if file.counts]
        for number, sign, color in (
            (sum(c[0] for c in counts), "−", C.REMOVED),
            (sum(c[1] for c in counts), "+", C.ADDED),
        ):
            if number:
                count += f'&nbsp;&nbsp;&nbsp;<span style="color:{color}">{sign}{number:,}</span>'
        self.summary.setText(count)
        self.files.blockSignals(True)
        self.files.show_rows(
            tuple(FileRow(file.path, file.kind, file.counts, file.binary) for file in files)
        )
        self.files.blockSignals(False)

    def _pick(self, chosen: bool):
        row = self.files.currentRow()
        if self.details is not None and 0 <= row < len(self.details.files):
            self.file_picked.emit(row, chosen)

    def step(self, direction: int) -> str:
        """The next or previous file. Tells when it started over."""
        total = min(self.files.count(), len(self.details.files) if self.details else 0)
        if not total:
            return "none"
        row = self.files.currentRow()
        wanted = (row + direction) % total if row >= 0 else 0
        self.files.setCurrentRow(wanted)
        if total == 1:
            return "only"
        return "" if row < 0 or 0 <= row + direction < total else "wrap"

    def _fit(self):
        """The message gets the height it needs, and at most half of the room."""
        page = self.message.widget()
        wide = self.width() or 300
        needed = page.layout().heightForWidth(wide)
        self.message.setFixedHeight(max(80, min(needed + 2, self.height() // 2)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.commit is not None:
            self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and self.details is not None:
            self._show_files()

    def _open_page(self):
        if self.details is not None and self.details.address:
            QDesktopServices.openUrl(QUrl(self.details.address))

    def _copy(self):
        if self.commit is not None:
            QApplication.clipboard().setText(self.commit.oid)
            self.copy_button.setIcon(icons.icon("check", "ok"))
            QTimer.singleShot(
                1500, self, lambda: self.copy_button.setIcon(icons.icon("copy", "dim"))
            )


class ChangesPage(QWidget):
    """A file of a commit, before and after it."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.commit: Commit | None = None
        self.file: Changed | None = None
        self._job: Job | None = None
        self.diff = DiffView()
        self.diff.old_label.setText("Before")
        self.diff.new_label.setText("After")
        for label, text in zip(self.diff.formatted_labels, ("Before", "After"), strict=True):
            label.findChild(QLabel, "paneTitle").setText(text)
        self.diff.left.setAccessibleName("File before the commit")
        self.diff.right.setAccessibleName("File after the commit")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("fileBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(8)
        self.title = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.title.setObjectName("fileTitle")
        self.folder = ElidedLabel("", Qt.TextElideMode.ElideMiddle)
        self.folder.setObjectName("fileDir")
        for label in (self.title, self.folder):
            label.setTextFormat(Qt.TextFormat.PlainText)
            row.addWidget(label)
        row.addWidget(self.diff.summary)
        row.addStretch(1)
        self.raw_button = tool_button("markdown", "")
        hint(self.raw_button, Hint("Raw text", "raw_text"))
        self.raw_button.setCheckable(True)
        self.raw_button.toggled.connect(self._show_raw)
        self.raw_button.hide()
        row.addWidget(self.raw_button)
        self.editor_button = tool_button("code", "")
        hint(self.editor_button, Hint("Open in editor", "editor"))
        self.editor_button.clicked.connect(self.open_in_editor)
        row.addWidget(self.editor_button)
        row.addSpacing(8)
        row.addWidget(self.diff.change_count)
        self.previous = tool_button("chevron-up", "")
        hint(self.previous, Hint("Previous change", "prev_change"))
        self.previous.clicked.connect(lambda: self.step_change(-1))
        self.next = tool_button("chevron-down", "")
        hint(self.next, Hint("Next change", "next_change"))
        self.next.clicked.connect(lambda: self.step_change(1))
        row.addWidget(self.previous)
        row.addWidget(self.next)
        bar.setMinimumWidth(1)
        self.bar = bar
        column.addWidget(bar)
        column.addWidget(self.diff, 1)
        for view in (*self.diff.editors(), self.diff.formatted):
            view.installEventFilter(self)
        self.diff.moved.connect(self._controls)
        self.clear()

    def clear(self, text: str = "No file"):
        self.stop()
        self.commit = self.file = None
        self.bar.hide()
        self.diff.clear(text)

    def stop(self):
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            self.host.retire(job)

    def show_file(self, commit: Commit, file: Changed):
        if self.commit is not None and (self.commit.oid, self.file) == (commit.oid, file):
            return
        self.stop()
        self.commit, self.file = commit, file
        place = PurePosixPath(file.path)
        self.title.setText(place.name)
        self.title.setToolTip(file.path)
        folder = "" if str(place.parent) == "." else str(place.parent)
        if file.old_path != file.path:
            folder = f"{folder}   was {file.old_path}".strip()
        self.folder.setText(folder)
        self.bar.show()
        if file.link:
            self.diff.clear("Another repository")
            return
        engine = self.host.engine
        self.diff.clear("Preparing comparison…", keep_picture=True)
        job = self._job = Job(
            lambda: prepared(helpers.compare(commits.comparison(engine, commit, file))), self
        )

        def finished():
            job.deleteLater()
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("flowcodr").warning("%s: %s", file.path, job.error)
                self.diff.clear(str(job.error).splitlines()[0])
                return
            self.diff.show_render(job.value, file.counts)
            self._controls()

        job.finished.connect(finished)
        job.start()

    def _controls(self):
        self.raw_button.setVisible(self.diff.has_forms)
        for button in (self.previous, self.next):
            button.setEnabled(bool(self.diff.changes))
        self.editor_button.setVisible(self.file is not None and self.file.kind != "Deleted")

    def switch_raw(self):
        if self.diff.has_forms:
            self.raw_button.toggle()

    def _show_raw(self, raw: bool):
        self.diff.set_raw_text(raw)
        self._controls()

    def step_change(self, direction: int):
        changes, index = self.diff.changes, self.diff.change_index
        self.diff.navigate(direction)
        if len(changes) == 1:
            self.host.notice.say("Only change")
        elif changes and not 0 <= index + direction < len(changes):
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def look_on(self, direction: int):
        state = self.diff.look_on(direction)
        if not state:
            self.host.notice.say("No changes")
        elif state == COMPLETE:
            self.host.notice.say("All changes visible", "check")
        elif state == WRAPPED:
            self.host.notice.say("First change" if direction > 0 else "Last change", "wrap")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and self.file is not None:
            for name, work, direction in (
                ("look_on", self.look_on, 1),
                ("look_back", self.look_on, -1),
                ("file_below", self.host.repo_view.step_file, 1),
                ("file_above", self.host.repo_view.step_file, -1),
            ):
                if pressed(event, name):
                    work(direction)
                    return True
        return super().eventFilter(watched, event)

    def open_in_editor(self):
        """The file as it is now, which may be newer than the commit."""
        if self.file is None:
            return
        path = Path(self.commit.root) / self.file.path
        if not path.is_file():
            self.host.repo_view.status.note("The file no longer exists", "warn")
            return
        self.host.open_code(path, self.diff.line_number(True) if self.diff.changes else 1)

    def set_code_font(self, size: int, family: str):
        for editor in self.diff.editors():
            editor.set_code_font(size, family)

    def show_whitespace(self, visible: bool):
        for editor in self.diff.editors():
            editor.show_whitespace(visible)


def commit_menu(parent, commit: Commit, details: Details | None, point: QPoint):
    """What can be done with a commit of the list."""
    menu = QMenu(parent)
    copy = QApplication.clipboard().setText
    menu.addAction(icons.icon("copy"), "Copy commit ID\tCtrl+C", lambda: copy(commit.oid))
    menu.addAction(icons.icon("text"), "Copy message", lambda: copy(_message(commit, details)))
    if details is not None and details.commit.oid == commit.oid and details.address:
        address = details.address
        menu.addAction(
            icons.icon("external"),
            "Open in browser",
            lambda: QDesktopServices.openUrl(QUrl(address)),
        )
    menu.exec(point)
    menu.deleteLater()


def _message(commit: Commit, details: Details | None) -> str:
    known = details is not None and details.commit.oid == commit.oid
    return details.body if known else commit.subject
