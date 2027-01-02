"""A searchable list of applied patches and what became of them."""

from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import cancel, icons
from .actionbar import ActionBar, BarButton
from .commitview import head_of_day
from .components import (
    ROLE_INFO,
    FileList,
    FileRow,
    SearchField,
    Splitter,
    StatusBanner,
    mono,
    paint_day,
)
from .days import day_name
from .desktop import reveal
from .engine import read_recovery
from .hints import Hint
from .jobs import Job
from .keys import in_menu
from .overview import counts_html
from .patch import Patch, PatchError
from .repomenu import add_places
from .scopes import Scopes, add_project_entries
from .storage import HistoryEntry, path_key
from .theme import C

COLUMNS = ("Time", "Patch", "Repository", "Commit")
SEARCHED = 200
SHOWN = 1000
DETAIL_WIDTH = 420
# of the search, in a narrow window and with enough room
SEARCH_WIDTH = (150, 280)


def when_text(moment: float, now: datetime | None = None) -> str:
    """Today and yesterday by name, older days with their date."""
    now = now or datetime.now()
    then = datetime.fromtimestamp(moment)
    clock = f"{then:%H:%M}"
    if then.date() == now.date():
        return f"Today {clock}"
    if then.date() == (now - timedelta(days=1)).date():
        return f"Yesterday {clock}"
    return f"{then:%Y-%m-%d} {clock}"


def fate(entry: HistoryEntry, searched: bool = True) -> tuple[str, str, str]:
    """(icon, tone, words) for what happened after the apply."""
    if entry.undone:
        return "undo", "dim", "Undone"
    if entry.pushed:
        return "upload", "ok", "Committed and pushed"
    if entry.commit_id:
        return "commit", "signal", "Committed"
    return "bolt", "warn", "Applied, no commit found" if searched else "Applied"


@dataclass(frozen=True)
class Look:
    """What the disk says about an entry."""

    backup: bool
    repository: bool
    files: tuple[FileRow, ...]

    def can_undo(self, entry: HistoryEntry) -> bool:
        return self.backup and self.repository and not entry.undone and not entry.commit_id


def look_at(entry: HistoryEntry) -> Look:
    """Reads the recovery copy for the change in every file. Without it only the paths are known."""
    backup = Path(entry.backup)
    files = tuple(FileRow(path) for path in entry.files)
    kept = bool(entry.backup) and backup.is_file()
    if kept:
        try:
            with zipfile.ZipFile(backup) as archive:
                patch = Patch.parse(archive.read("reviewed.patch"), entry.patch)
            files = tuple(
                FileRow(c.path, c.kind, None if c.binary else (c.removed, c.added), c.binary)
                for c in patch.files
            )
        except (OSError, KeyError, ValueError, PatchError, zipfile.BadZipFile) as exc:
            logging.getLogger("flowcodr").info("Files of %s: %s", backup.name, exc)
    return Look(kept, Path(entry.repository).is_dir(), files)


class DayDelegate(QStyledItemDelegate):
    """Draws the lines between the days, and everything else as usual."""

    def paint(self, painter, option, index):
        head = index.data(ROLE_INFO)
        if head is None:
            super().paint(painter, option, index)
            return
        small = QFont(option.font)
        small.setPointSizeF(9)
        strong = QFont(small)
        strong.setBold(True)
        paint_day(painter, option.rect, head, strong, small)


class HistoryView(QWidget):
    """The view of the history. It is there at once, and everything that needs the disk or Git
    comes in from background jobs."""

    commit_found = Signal(object)

    def __init__(self, window):
        super().__init__(window.stack)
        self.host = window
        self.entries: list[HistoryEntry] = []
        self._items: dict[int, QTreeWidgetItem] = {}
        self._looks: dict[int, Look] = {}
        self._job: Job | None = None
        self._look_job: Job | None = None
        self._searched = False
        # only the newest entries are looked up in their repositories
        self._near: set[int] = set()
        self._divided = False
        self._today = date.today()
        self.commit_found.connect(self._update_entry)
        self.projects = window.projects
        self.projects.scoped.connect(self._regroup)
        self.projects.changed.connect(self._regroup)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_bar())
        self.parts = Splitter(Qt.Orientation.Horizontal)
        self.parts.setChildrenCollapsible(False)
        self.parts.setHandleWidth(1)
        self.parts.addWidget(self._build_list())
        self.parts.addWidget(self._build_detail())
        self.parts.setStretchFactor(0, 1)
        self.parts.setStretchFactor(1, 0)
        self.parts.splitterMoved.connect(self._divided_by_hand)
        self.bar.installEventFilter(self)
        self.parts.widget(1).installEventFilter(self)
        layout.addWidget(self.parts, 1)
        self.status = StatusBanner(self)
        layout.addWidget(self.status)
        # a long list is only filled again when nobody types for a moment
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(120)
        self._typed.timeout.connect(self._filter)
        # keeps the buttons as they are while the next entry is looked up in a moment
        self._late = QTimer(self)
        self._late.setSingleShot(True)
        self._late.setInterval(150)
        self._late.timeout.connect(self._show_look)
        # the lines between the days are others after midnight
        self._clock = QTimer(self)
        self._clock.setInterval(60_000)
        self._clock.timeout.connect(self._tick)
        self.status.set("Ready")

    # view

    def opened(self):
        """The view comes to the front. Patches and commits may be new since the last time."""
        self._searched = False
        self.status.set("Ready")
        self.load(self.current().id if self.current() else 0)
        self.search.setFocus()
        self._clock.start()

    def _regroup(self):
        """Other projects, or another part of the repositories."""
        if self.host.shows_history():
            self._filter()

    def show_repository(self, root: str):
        self.projects.reveal(root)
        self.search.setText(Path(root).name)
        self._filter()

    def offer_undo(self, text: str, undo):
        def back():
            self.status.set("Ready")
            undo()

        self.status.set(text)
        self.status.offer("undo", "Undo", back)

    def _tick(self):
        if self._today != date.today():
            self._filter()

    def leave(self):
        """Nobody waits for the jobs any more. They end in the background."""
        self._stop("_job")
        self._stop("_look_job")
        self._late.stop()
        self._typed.stop()
        self._clock.stop()

    def primary(self):
        self._open()

    def keyPressEvent(self, event):
        """What the search leaves over: the way down into the list."""
        keys = (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if event.key() in keys and self.search.hasFocus():
            if self._typed.isActive():
                self._filter()
            self.list.setFocus()
            return
        super().keyPressEvent(event)

    def focus_find(self):
        self.search.setFocus()
        self.search.selectAll()

    def divide(self):
        """The list gets the room, the details keep the width the user gave them."""
        saved = self.host.place("history_split", 1)
        room = self.parts.width() - self.parts.handleWidth()
        wide = saved[0] if saved else max(DETAIL_WIDTH, room * 34 // 100)
        wide = max(self.parts.widget(1).minimumWidth(), min(wide, room * 60 // 100))
        self.parts.setSizes([room - wide, wide])

    def _divided_by_hand(self, *_):
        self.host.keep_place("history_split", [self.parts.sizes()[1]])

    def eventFilter(self, watched, event):
        # the bar and the details get their new width one after the other
        if event.type() == QEvent.Type.Resize and watched in (self.bar, self.parts.widget(1)):
            self._align()
        return super().eventFilter(watched, event)

    def _align(self):
        """The search belongs to the list, so it ends where the list ends."""
        self.bar.indent = self.parts.widget(1).width() + self.parts.handleWidth()
        low, high = SEARCH_WIDTH
        self.search.setFixedWidth(low)
        self.search.setFixedWidth(min(high, low + max(0, self.bar.fit())))
        self.bar.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # the real width is only known now
        if not self._divided and self.isVisible():
            self._divided = True
            self.divide()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._divided:
            self._divided = True
            QTimer.singleShot(0, self, self.divide)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and self._items:
            # the rows and the line above the files have their colors in them
            for number, item in self._items.items():
                self._fill_item(item, next(e for e in self.entries if e.id == number))
            self._show_look()

    def _build_list(self) -> QTreeWidget:
        self.list = QTreeWidget()
        self.list.setObjectName("history")
        self.list.setItemDelegate(DayDelegate(self.list))
        self.list.setHeaderLabels(COLUMNS)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setIconSize(QSize(15, 15))
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumSize(490, 140)
        header = self.list.header()
        header.setStretchLastSection(False)
        for column, mode in enumerate(
            (
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
            )
        ):
            header.setSectionResizeMode(column, mode)
        self.list.currentItemChanged.connect(self._selected)
        # a double click or Enter
        self.list.itemActivated.connect(lambda *_: self._open())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        return self.list

    def _build_detail(self) -> QWidget:
        page = QWidget()
        page.setObjectName("sidebar")
        column = QVBoxLayout(page)
        column.setContentsMargins(12, 12, 0, 0)
        column.setSpacing(4)
        self.title = QLabel()
        self.title.setObjectName("commitSubject")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        column.addWidget(self.title)
        self.detail = QLabel()
        self.detail.setObjectName("patchLine")
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.setWordWrap(True)
        column.addWidget(self.detail)
        column.addSpacing(6)
        self.files = FileList()
        self.files.setObjectName("historyFiles")
        column.addWidget(self.files, 1)
        page.setMinimumWidth(280)
        return page

    def _build_bar(self) -> QWidget:
        bar = self.bar = ActionBar()
        self.open_button = BarButton(
            "patch", "Open", self._open, Hint("Open the patch again", "apply"), main=True
        )
        self.undo_button = BarButton("undo", "Undo", self._undo, "Put back the files from before")
        self.commit_button = BarButton("commit", "Commit ID", self._copy, "Copy the commit ID")
        self.folder_button = BarButton(
            "folder", "Folder", self.open_folder, "Open the repository folder"
        )
        self.backup_button = BarButton(
            "lifebuoy", "Recovery", self._backup, "Show the ZIP with the original files"
        )
        self.recovery_button = BarButton(
            "archive",
            "All copies",
            self.host.open_backups,
            "Open the folder with all recovery copies",
        )
        self.buttons = (
            self.open_button,
            self.undo_button,
            self.commit_button,
            self.folder_button,
            self.backup_button,
        )
        bar.add(self.open_button, self.undo_button)
        bar.add_divider()
        bar.add(self.commit_button, self.folder_button, self.backup_button, self.recovery_button)
        bar.add_stretch()
        self.scopes = Scopes(self.host, self)
        shown = QWidget()
        row = QHBoxLayout(shown)
        row.setContentsMargins(0, 0, 6, 0)
        row.setSpacing(2)
        for button in self.scopes.buttons:
            button.setFixedSize(26, 26)
            row.addWidget(button)
        bar.add(shown)
        self.search = SearchField("search", "Search patch, commit or file")
        self.search.textChanged.connect(self._filter_soon)
        bar.add(self.search)
        bar.spare = [self.recovery_button, self.backup_button, self.folder_button]
        return bar

    # background work

    def busy(self) -> bool:
        return self._job is not None or self._look_job is not None

    def _start(self, name: str, work, done):
        """Run one job per name. A newer one replaces it."""
        self._stop(name)
        job = Job(work, self.host)
        setattr(self, name, job)

        def finished():
            if job.abandoned:
                return
            setattr(self, name, None)
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("flowcodr").warning("History: %s\n%s", job.error, job.trace)
            done(job.value, job.error)

        job.finished.connect(finished)
        job.start()

    def _stop(self, name: str):
        job = getattr(self, name)
        if job is not None:
            setattr(self, name, None)
            job.token.cancel()
            self.host.retire(job)

    def load(self, selected: int = 0):
        store, writer = self.host.store, self.host.writer

        def work():
            writer.settle()
            return store.history(), store.backups_imported()

        def done(found, error):
            if error is not None:
                self.status.set("History not readable", "error")
                return
            self.entries, complete = found
            self._near = {entry.id for entry in self.entries[:SEARCHED]}
            self._looks.clear()
            self._filter(selected=selected)
            if complete:
                self._search_commits()
            else:
                self._import()

        self._start("_job", work, done)

    def _import(self):
        """Earlier versions had no history, but their recovery copies tell the same."""
        self.status.set_background("Reading the recovery copies of earlier versions")

        def done(count, error):
            self.status.set_background("")
            if count:
                entry = self.current()
                self.load(entry.id if entry else 0)
            else:
                self._search_commits()

        self._start("_job", self.host.store.import_backups, done)

    # entries

    def _filter_soon(self, *_):
        if len(self.entries) > 200:
            self._typed.start()
        else:
            self._filter()

    def _filter(self, *_, selected: int = 0):
        self._typed.stop()
        words = self.search.text().casefold().split()
        found = self.entries
        if self.projects.scope:
            found = [entry for entry in found if self.projects.shows(entry.repository)]
        if words:
            found = [entry for entry in found if entry.matches(words)]
        keep = selected or (self.current().id if self.current() else 0)
        self.list.blockSignals(True)
        self.list.clear()
        self._today = date.today()
        self._items = {entry.id: self._item(entry) for entry in found[:SHOWN]}
        rows, last = [], None
        for entry in found[:SHOWN]:
            day = min(datetime.fromtimestamp(entry.applied).date(), self._today)
            if day != last:
                rows.append(self._head(day))
                last = day
            rows.append(self._items[entry.id])
        self.list.addTopLevelItems(rows)
        for row in rows:
            if row.data(0, ROLE_INFO) is not None:
                row.setFirstColumnSpanned(True)
        self.list.blockSignals(False)
        self.search.set_note(f"{len(found):,}" if words else "")
        self.list.setCurrentItem(self._items.get(keep) or next(iter(self._items.values()), None))
        self._selected()

    def _head(self, day: date) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setData(0, ROLE_INFO, head_of_day(day, self._today))
        item.setData(0, Qt.ItemDataRole.AccessibleTextRole, day_name(day, self._today))
        item.setSizeHint(0, QSize(90, 32))
        return item

    def _item(self, entry: HistoryEntry) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        item.setFont(2, mono(9))
        if entry.commit_id:
            item.setFont(3, mono(9))
        item.setSizeHint(0, QSize(90, 32))
        self._fill_item(item, entry)
        return item

    def _fill_item(self, item: QTreeWidgetItem, entry: HistoryEntry):
        icon, tone, words = fate(entry, entry.id in self._near)
        name = Path(entry.repository).name or entry.repository
        commit = f"{entry.commit_id[:7]}  {entry.subject}" if entry.commit_id else words
        clock = f"{datetime.fromtimestamp(entry.applied):%H:%M}"
        texts = (clock, entry.title or entry.patch, name, commit)
        for column, text in enumerate(texts):
            item.setText(column, text)
        item.setData(0, Qt.ItemDataRole.UserRole, entry)
        item.setIcon(0, icons.icon(icon, tone))
        own = self.projects.of(entry.repository)
        # an empty ring keeps the names below each other
        if own:
            item.setIcon(2, icons.icon("disc-full", own[0].color, None))
        else:
            item.setIcon(2, icons.icon("disc", "faint") if self.projects.all() else QIcon())
        item.setToolTip(0, words)
        item.setToolTip(1, entry.patch)
        names = ", ".join(project.name for project in own)
        item.setToolTip(2, "\n".join(filter(None, (entry.repository, entry.branch, names))))
        item.setToolTip(3, entry.commit_id)
        for column, color in ((0, C.DIM), (1, C.TEXT), (2, C.TEXT), (3, C.DIM)):
            item.setForeground(column, QColor(C.FAINT if entry.undone else color))

    def _update_entry(self, entry: HistoryEntry):
        """A commit was found for an entry on screen."""
        self.entries = [entry if e.id == entry.id else e for e in self.entries]
        item = self._items.get(entry.id)
        if item is not None:
            self._fill_item(item, entry)
            if item is self.list.currentItem():
                self._show_look()

    def current(self) -> HistoryEntry | None:
        item = self.list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _selected(self, *_):
        entry = self.current()
        if entry is None or entry.id in self._looks:
            self._stop("_look_job")
            self._late.stop()
            self._show_look()
            return

        def done(look, error):
            if look is not None:
                self._looks[entry.id] = look
            self._late.stop()
            self._show_look()

        self._late.start()
        self._start("_look_job", lambda: look_at(entry), done)

    def _show_look(self):
        entry = self.current()
        if entry is None:
            for button in self.buttons:
                button.setEnabled(False)
            self.files.show_rows(())
            self.detail.clear()
            self.title.setText(
                "" if self._job is not None else "No match" if self.entries else "No patches yet"
            )
            return
        look = self._looks.get(entry.id) or Look(
            False, False, tuple(FileRow(path) for path in entry.files)
        )
        self.undo_button.setEnabled(look.can_undo(entry))
        self.open_button.setEnabled(look.backup)
        self.backup_button.setEnabled(look.backup)
        self.commit_button.setEnabled(bool(entry.commit_id))
        self.folder_button.setEnabled(look.repository)
        files = "1 file" if len(look.files) == 1 else f"{len(look.files):,} files"
        self.title.setText(entry.title or entry.patch)
        facts = [entry.patch] if entry.title else []
        if entry.branch:
            facts.append(entry.branch)
        lines = "".join(f"{_escape(fact)}<br>" for fact in facts)
        self.detail.setText(f"{lines}{files}&nbsp;&nbsp; {counts_html(entry.removed, entry.added)}")
        self.files.show_rows(look.files)

    # commits made in other programs

    def _search_commits(self):
        """Patches applied here may have been committed in Visual Studio later."""
        engine = self.host.engine
        if engine is None or self._searched:
            return
        self._searched = True
        due = [
            e
            for e in self.entries
            if e.id in self._near and not e.undone and not (e.commit_id and e.pushed)
        ]
        if not due:
            return
        store, found_one = self.host.store, self.commit_found
        there: dict[str, bool] = {}

        def work():
            for entry in due:
                cancel.check()
                root = Path(entry.repository)
                if entry.repository not in there:
                    there[entry.repository] = root.is_dir()
                if not there[entry.repository]:
                    continue
                try:
                    now = entry
                    if not now.commit_id:
                        patch = Patch.parse(read_recovery(Path(entry.backup)).patch, entry.patch)
                        found = engine.find_commit(root, patch, entry.applied)
                        if found is None:
                            continue
                        now = replace(now, commit_id=found.oid, subject=found.subject)
                        store.update_history(entry.id, commit_id=found.oid, subject=found.subject)
                    if engine.is_pushed(root, now.commit_id):
                        now = replace(now, pushed=True)
                        store.update_history(entry.id, pushed=1)
                    if now != entry:
                        cancel.check()
                        found_one.emit(now)
                except (PatchError, OSError) as exc:
                    logging.getLogger("flowcodr").info("History: %s", exc)

        self._start("_job", work, lambda *_: None)

    # actions

    def _menu(self, point: QPoint):
        """Everything for a patch and its repository."""
        item = self.list.itemAt(point)
        entry = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if entry is None:
            return
        # a click with the right button has chosen the row, and what the disk says about it may
        # still be on its way
        self.list.setCurrentItem(item)
        look = self._looks.get(entry.id) or Look(bool(entry.backup), True, ())
        root = entry.repository
        menu = QMenu(self)
        add = menu.addAction
        again = add(icons.icon("patch"), in_menu("Open", "apply"), lambda: self._open_again(entry))
        undo = add(icons.icon("undo"), "Undo", self._undo)
        menu.addSeparator()
        commit = add(icons.icon("copy"), "Copy commit ID", self._copy)
        add(
            icons.icon("text"),
            "Copy name",
            lambda: QApplication.clipboard().setText(entry.title or entry.patch),
        )
        copy = add(icons.icon("lifebuoy"), "Show recovery copy", self._backup)
        menu.addSeparator()
        known = path_key(root) in map(path_key, self.host.saved_repos())
        show = add(icons.icon("repo"), "Show in Repositories", lambda: self.host.show_repo(root))
        show.setEnabled(known and look.repository)
        add(icons.icon("filter"), "Only this repository", lambda: self.show_repository(root))
        menu.addSeparator()
        add_places(menu, self.host, root, history=False)
        if known:
            menu.addSeparator()
            add_project_entries(menu, self.host, [root])
        again.setEnabled(look.backup)
        copy.setEnabled(look.backup)
        undo.setEnabled(look.can_undo(entry))
        commit.setEnabled(bool(entry.commit_id))
        menu.exec(self.list.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _undo(self):
        entry = self.current()
        if entry is not None:

            def finished(problem: str):
                # an undo goes on while another view is on screen
                if self.host.shows_history():
                    self.load(entry.id)
                if problem:
                    self.status.set(problem, "error")
                else:
                    self.status.set("Undone", "ok")

            self.host.undo_entry(entry, finished)

    def _open(self):
        entry = self.current()
        if entry is not None and self.open_button.isEnabled():
            self._open_again(entry)

    def _open_again(self, entry: HistoryEntry):
        problem = self.host.open_entry(entry)
        if problem:
            self.status.set(problem, "error")

    def _copy(self):
        entry = self.current()
        if entry is not None and entry.commit_id:
            QApplication.clipboard().setText(entry.commit_id)
            self.status.note(f"Copied {entry.commit_id}", "ok")

    def open_folder(self):
        entry = self.current()
        if entry is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(entry.repository))

    def _backup(self):
        entry = self.current()
        if entry is not None:
            reveal(Path(entry.backup))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
