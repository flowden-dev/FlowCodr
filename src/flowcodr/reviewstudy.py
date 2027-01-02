"""Shows in the review what was found out about a patch: the order of the files, code that only
moved and places that break a rule of the user."""

from __future__ import annotations

import logging
from functools import partial
from pathlib import PurePosixPath

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import helpers, icons
from .components import mono
from .feedback import Remark
from .hints import hint
from .jobs import Job
from .popups import Panel, tool_button
from .rules import TONES, Finding, for_repository
from .study import FileStudy, Study, Work, changed_files, of_review, quick
from .widgets import Flag

log = logging.getLogger("flowcodr")


class PatchStudy(QObject):
    """Belongs to one patch tab. The work happens in a helper process, once for the whole patch."""

    def __init__(self, tab):
        super().__init__(tab)
        self.tab = tab
        self.study = Study()
        self._key: tuple = ()
        self._job: Job | None = None
        self._popup = None

    # the work

    def first_order(self) -> Study:
        """What the patch alone shows, for the list before anything else is known."""
        self.stop()
        self._key = ()
        self.study = quick(self.tab.patch, self.tab.host.review_order)
        return self.study

    def _wishes(self) -> tuple:
        host, root = self.tab.host, self.tab.patch_root()
        projects = host.projects.ids(root) if root else ()
        return host.review_order, host.moved_code, for_repository(host.own_rules, root, projects)

    def start(self):
        """Study the patch with everything that is known about its files by now."""
        tab = self.tab
        if tab.patch is None:
            return
        review, wishes = tab.review, self._wishes()
        key = tab.patch.digest, id(review) if review is not None else 0, wishes
        if key == self._key:
            return
        self.stop()
        self._key = key

        def work() -> Study:
            order, moves, rules = wishes
            if review is not None:
                return helpers.study(of_review(review, order, moves, rules))
            return helpers.study(Work(changed_files(tab.patch), order, moves, rules))

        job = self._job = Job(work, self)

        def finished():
            job.deleteLater()
            if job.abandoned or self._job is not job:
                return
            self._job = None
            if job.error is not None:
                # the comparison works without it
                log.warning("Study of %s: %s", tab.patch.name, job.error)
                return
            self.study = job.value
            self._arrived()

        job.finished.connect(finished)
        job.start()

    def running(self) -> bool:
        return self._job is not None

    def stop(self) -> list[Job]:
        job, self._job = self._job, None
        if job is None:
            return []
        job.token.cancel()
        self.tab.host.retire(job)
        return [job]

    def settings_changed(self):
        """Another order or other rules, also for a patch that is open."""
        if self.tab.patch is not None:
            self.start()
            self.show()

    def _arrived(self):
        self.tab.study_arrived()
        self.show()

    # the comparison

    def of(self, index: int) -> FileStudy | None:
        return self.study.files[index] if 0 <= index < len(self.study.files) else None

    def show(self):
        """Put what is known about the file on screen into the editors."""
        tab, view = self.tab, self.tab.diff
        moves = tab.host.moved_code
        view.skips_quiet = moves.on and moves.skip
        found = self.of(tab._current)
        if found is None or view.rendered.limited:
            view.show_study(({}, {}), ({}, {}))
            self._count()
            return
        gone, come = (found.gone, found.come) if moves.on else ({}, {})
        flags: tuple[dict, dict] = {}, {}
        for reason in found.verdict.reasons:
            if reason.line:
                place = flags[1 if reason.after else 0]
                place.setdefault(reason.line, []).append(Flag(0, 0, "warn", reason.text, "alert"))
        for finding in found.findings:
            flags[1].setdefault(finding.line, []).insert(
                0, Flag(finding.start, finding.length, TONES[finding.level], finding.words)
            )
        view.show_study(
            (
                {line: self._where(place, "Moved to", True) for line, place in gone.items()},
                {line: self._where(place, "Moved from", False) for line, place in come.items()},
            ),
            tuple({line: tuple(row) for line, row in side.items()} for side in flags),
        )
        self._count()

    def _where(self, place, verb: str, after: bool) -> str:
        change = self.tab.patch.files[place.file]
        path = (change.new if after else change.old) or change.path
        same = place.file == self.tab._current
        name = "line" if same else PurePosixPath(path).name + ","
        return f"{verb} {name} {place.line}" if same else f"{verb} {name} line {place.line}"

    def other_place(self, after: bool, line: int) -> tuple[str, int] | None:
        """Where the other copy of a moved line is, as a path and a line."""
        found = self.of(self.tab._current)
        place = (found.come if after else found.gone).get(line) if found is not None else None
        if place is None:
            return None
        change = self.tab.patch.files[place.file]
        path = change.old if after else change.new
        return (path, place.line) if path else None

    # broken rules

    def findings(self) -> list[tuple[int, Finding]]:
        """Every finding with the number of its file, in the order of the list."""
        return [
            (index, finding)
            for index in self.study.order
            if index < len(self.study.files)
            for finding in self.study.files[index].findings
        ]

    def _count(self):
        button, count = self.tab.findings_button, self.study.found
        button.setEnabled(bool(count))
        button.set_count(count)

    def step(self):
        """Go to the next place that breaks a rule, and start over after the last one."""
        places = self.findings()
        if not places:
            self.tab.host.notice.say("No findings")
            return
        tab = self.tab
        order = {index: at for at, index in enumerate(self.study.order)}
        here = order.get(tab._current, -1), tab.diff.line_number(True)
        following = [place for place in places if (order[place[0]], place[1].line) > here]
        if not following:
            tab.host.notice.say("First finding", "wrap")
        self.go_to(*(following or places)[0])

    def go_to(self, index: int, finding: Finding):
        path = self.tab.patch.files[index].path
        self.tab.show_line(path, finding.line, True, finding.start, finding.length)

    def advice_at(self, after: bool, line: int) -> str:
        """The beginning of an annotation for a line that breaks a rule."""
        found = self.of(self.tab._current) if after else None
        rows = [f.words for f in found.findings if f.line == line] if found is not None else []
        return "\n".join(dict.fromkeys(rows))

    def annotate(self, places: list[tuple[int, Finding]]) -> int:
        """Write findings down as annotations, which are copied for Claude in one go."""
        tools, files = self.tab.tools, self.tab.patch.files
        fresh = []
        for index, finding in places:
            path = files[index].path
            if tools.remark_at(path, True, finding.line) < 0:
                fresh.append(
                    Remark(path, finding.line, finding.line, finding.words, True, finding.text)
                )
        tools.add_remarks(fresh)
        return len(fresh)

    def show_list(self, button: QWidget):
        places = self.findings()
        if not places:
            return
        popup = FindingsPopup(self.tab, [(self.tab.patch.files[i].path, f) for i, f in places])
        popup.picked.connect(lambda at: self.go_to(*places[at]))
        popup.annotate_wanted.connect(partial(self._annotate_all, places))
        popup.settings_wanted.connect(lambda: self.tab.host.settings("Rules"))
        self._popup = popup
        popup.open_at(QRect(button.mapToGlobal(QPoint(0, 0)), button.size()))

    def _annotate_all(self, places):
        count = self.annotate(places)
        words = f"{count} annotation{'' if count == 1 else 's'} added" if count else "All annotated"
        self.tab._status(words, "ok")


class FindingsPopup(Panel):
    """What breaks the rules of the user in this patch."""

    picked = Signal(int)
    annotate_wanted = Signal()
    settings_wanted = Signal()
    WIDTH = 520

    def __init__(self, parent, places: list[tuple[str, Finding]]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        head = QWidget()
        head.setObjectName("popupHead")
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 7, 7, 7)
        row.setSpacing(4)
        title = QLabel(f"<b>Findings</b>&nbsp;&nbsp;{len(places)}")
        title.setObjectName("popupTitle")
        row.addWidget(title, 1)
        row.addWidget(tool_button("gears", "Rules", self._settings))
        row.addSpacing(4)
        self.annotate_button = QPushButton(icons.icon("comment-plus", "signal"), " Annotate all")
        self.annotate_button.setObjectName("batch")
        hint(self.annotate_button, "Write them down as annotations")
        self.annotate_button.clicked.connect(self._annotate)
        row.addWidget(self.annotate_button)
        layout.addWidget(head)
        self.list = QListWidget()
        self.list.setObjectName("findings")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setCursor(Qt.CursorShape.PointingHandCursor)
        for at, (path, finding) in enumerate(places):
            item = QListWidgetItem(icons.icon("flag", TONES[finding.level]), "")
            item.setData(Qt.ItemDataRole.UserRole, at)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{finding.rule} in {path}")
            item.setToolTip(f"{path}:{finding.line}\n{finding.words}")
            item.setSizeHint(QSize(0, 44))
            self.list.addItem(item)
            self.list.setItemWidget(item, self._row(path, finding))
        self.list.itemClicked.connect(self._picked)
        self.list.itemActivated.connect(self._picked)
        layout.addWidget(self.list, 1)

    def _row(self, path: str, finding: Finding) -> QWidget:
        part = QWidget()
        # the list itself reacts to the mouse
        part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column = QVBoxLayout(part)
        column.setContentsMargins(2, 4, 10, 4)
        column.setSpacing(1)
        top = QHBoxLayout()
        name = QLabel(finding.rule)
        name.setTextFormat(Qt.TextFormat.PlainText)
        place = QLabel(f"{PurePosixPath(path).name}:{finding.line}")
        place.setObjectName("dim")
        place.setFont(mono(8.5))
        top.addWidget(name)
        top.addStretch()
        top.addWidget(place)
        column.addLayout(top)
        code = QLabel()
        code.setObjectName("faint")
        code.setFont(mono(8.5))
        code.setTextFormat(Qt.TextFormat.PlainText)
        room = self.WIDTH - 64
        code.setText(code.fontMetrics().elidedText(finding.text, Qt.TextElideMode.ElideRight, room))
        column.addWidget(code)
        return part

    def _picked(self, item):
        at = item.data(Qt.ItemDataRole.UserRole)
        self.close()
        self.picked.emit(at)

    def _annotate(self):
        self.close()
        self.annotate_wanted.emit()

    def _settings(self):
        self.close()
        self.settings_wanted.emit()

    def open_at(self, area: QRect):
        height = min(self.list.count(), 9) * 44 + 54
        self.place(area, QSize(self.WIDTH, height), self.WIDTH - area.width())
        self.show()
        self.list.setFocus()
