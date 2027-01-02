"""The page of the settings for words that must not get into certain repositories."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from . import icons
from .buildsetup import Dropdown, small_button
from .components import Switch, explained
from .entries import EntryList, Fold, TryField, beside, fields, problem_label
from .exchange import WORDS
from .jobs import Job
from .leaks import Added
from .phraselist import PhraseList
from .protection import Protection
from .storage import path_key
from .words import (
    CHOSEN,
    MODES,
    SCOPES,
    Guard,
    WordGroup,
    meaning,
    owner_of,
)


def listed(text: str) -> tuple[str, ...]:
    """The parts of a field with several values."""
    return tuple(dict.fromkeys(part.strip() for part in text.split(",") if part.strip()))


class WordPage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        self.window_of = window
        self._loading = False
        self._job: Job | None = None
        # the lists before the last change
        self._last: tuple = ()
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(500)
        self._later.timeout.connect(self._count)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.on = Switch("Check before apply, commit and push")
        self.on.setChecked(window.option("check_words"))
        layout.addWidget(self.on)
        self.rest = QWidget()
        layout.addWidget(self.rest)
        outer = QVBoxLayout(self.rest)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        self.list = EntryList("Word lists", "words")
        self.list.look = self._look
        self.list.switched = lambda group, on: replace(group, on=on)
        self.list.add_button("plus", "Add", self._add)
        self.remove_button = self.list.add_button("trash", "Remove (Del)", self.list.remove)
        self.list.bar.addStretch()
        self.list.add_exchange(WORDS, window.places)
        self.list.export_button.setToolTip("Export. The file has the words in it.")
        self.list.empty.clicked.connect(self._add)
        outer.addWidget(self.list)
        self.form = QWidget()
        outer.addWidget(self.form)
        column = QVBoxLayout(self.form)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        grid = fields()
        self.name = QLineEdit()
        self.name.setAccessibleName("Name")
        grid.setContentsMargins(8, 6, 8, 0)
        grid.addWidget(QLabel("Name"), 0, 0)
        grid.addWidget(self.name, 0, 1)
        column.addLayout(grid)
        words = QLabel("Words and phrases")
        words.setObjectName("cardTitle")
        words.setContentsMargins(8, 8, 0, 0)
        column.addWidget(
            explained(words, "A phrase counts as a whole. Each of its words alone is fine.")
        )
        self.words = PhraseList("Words and phrases", "Add word or phrase")
        self.words.note_of = self._meaning
        holder = QHBoxLayout()
        holder.setContentsMargins(8, 0, 8, 4)
        holder.addWidget(self.words)
        column.addLayout(holder)
        grid = fields()
        self.sample = TryField("Type a text to see whether it is private")
        self.mode = self._choice(MODES)
        self.allowed = QLineEdit()
        self.allowed.setPlaceholderText("Text, other text")
        for row, (text, field) in enumerate((("Try", self.sample),)):
            field.setAccessibleName(text)
            grid.addWidget(QLabel(text), row, 0)
            grid.addWidget(field, row, 1)
        column.addLayout(grid)
        self.problem = problem_label()
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 8, 0)
        row.addWidget(self.problem)
        column.addLayout(row)
        column.addWidget(heading("Repositories"))
        grid = fields()
        self.scope = self._choice(SCOPES)
        self.owners = QLineEdit()
        self.owners.setPlaceholderText("Account or organization")
        self.owners_button = small_button(
            "chevron-down", "Known owners", lambda _=False: self._owners_menu()
        )
        self.chosen_button = QPushButton()
        self.chosen_button.setAutoDefault(False)
        self.chosen_button.clicked.connect(self._places_menu)
        self.skip = QLineEdit()
        self.skip.setObjectName("path")
        self.skip.setPlaceholderText("*.lock; third_party")
        self.covered = QLabel()
        self.covered.setObjectName("dim")
        self.chosen_label = QLabel("Chosen")
        rows = (
            (QLabel("Where"), self.scope, None, ""),
            (self.chosen_label, self.chosen_button, None, ""),
            (QLabel("Except owners"), self.owners, self.owners_button, ""),
            (QLabel("Protected"), self.covered, None, ""),
        )
        self._place(grid, rows)
        column.addLayout(grid)
        self.more = Fold("More")
        column.addWidget(self.more)
        grid = fields()
        rows = (
            (QLabel("Match"), self.mode, None, ""),
            (
                QLabel("Allowed"),
                self.allowed,
                None,
                "Text that is fine although a private word is in it",
            ),
            (QLabel("Except files"), self.skip, None, ""),
        )
        self._place(grid, rows)
        self.more.inside.addLayout(grid)
        self.case = Switch("Match case")
        self.names = Switch("File names")
        self.messages = Switch("Commit messages and author")
        for switch in (self.case, self.names, self.messages):
            self.more.inside.addWidget(switch)
        for field in (self.name, self.allowed, self.owners, self.skip):
            field.textEdited.connect(self._edited)
        self.words.edited.connect(self._edited)
        self.words.removed.connect(self._word_removed)
        for box in (self.mode, self.scope):
            box.activated.connect(self._edited)
        for switch in (self.case, self.names, self.messages):
            switch.toggled.connect(self._edited)
        self.sample.textChanged.connect(self._try)
        self.on.toggled.connect(self.rest.setEnabled)
        self.rest.setEnabled(self.on.isChecked())
        self.list.chosen.connect(self._chosen)
        self.list.set_entries(window.private_words)

    @staticmethod
    def _place(grid, rows):
        for row, (label, field, button, tip) in enumerate(rows):
            field.setAccessibleName(label.text())
            grid.addWidget(explained(label, tip) if tip else label, row, 0)
            if button is None:
                grid.addWidget(field, row, 1)
            else:
                grid.addLayout(beside(field, button), row, 1)

    def _meaning(self, text: str) -> tuple[str, bool]:
        """What a row stands for, and whether it cannot be used."""
        group = self.list.current()
        if group is None:
            return "", False
        alone = replace(group, words=(text,), allowed=())
        return meaning(text, group.mode, group.case), bool(alone.problem())

    def _word_removed(self, text: str):
        before = self._last
        self.list.say(f"{text} removed", lambda: self.list.put_back(before))

    @staticmethod
    def _choice(choices) -> Dropdown:
        box = Dropdown()
        for key, text in choices:
            box.addItem(text, key)
        return box

    @staticmethod
    def _look(group: WordGroup):
        count = len(group.words)
        return (
            group.name,
            "1 entry" if count == 1 else f"{count} entries",
            ("lock", "warn"),
            bool(group.problem()),
        )

    # the list

    def _add(self):
        names = {group.name for group in self.list.entries}
        number = next(n for n in range(1, 1000) if f"Private {n}" not in names and n > 0)
        name = "Private" if "Private" not in names else f"Private {number}"
        self.list.add(WordGroup(name))
        self.words.field.setFocus()

    def _chosen(self, row: int):
        group = self.list.current() if row >= 0 else None
        self.form.setVisible(group is not None)
        self.remove_button.setEnabled(group is not None)
        if group is None:
            return
        self._loading = True
        for field, text in (
            (self.name, group.name),
            (self.allowed, ", ".join(group.allowed)),
            (self.owners, ", ".join(group.owners)),
            (self.skip, group.skip),
        ):
            field.setText(text)
        self.words.set_phrases(group.words)
        self.mode.setCurrentIndex(max(0, self.mode.findData(group.mode)))
        self.scope.setCurrentIndex(max(0, self.scope.findData(group.scope)))
        for switch, on in (
            (self.case, group.case),
            (self.names, group.names),
            (self.messages, group.messages),
        ):
            switch.setChecked(on)
        usual = WordGroup("")
        self.more.open(
            any(
                getattr(group, part) != getattr(usual, part)
                for part in ("mode", "allowed", "skip", "case", "names", "messages")
            )
        )
        self._loading = False
        self._check(group)

    # the fields

    def _edited(self, *_):
        group = self.list.current()
        if self._loading or group is None:
            return
        fresh = replace(
            group,
            name=self.name.text().strip() or "Private",
            words=self.words.phrases(),
            mode=self.mode.currentData(),
            case=self.case.isChecked(),
            scope=self.scope.currentData(),
            owners=listed(self.owners.text()),
            allowed=listed(self.allowed.text()),
            skip=self.skip.text().strip(),
            names=self.names.isChecked(),
            messages=self.messages.isChecked(),
        )
        self._last = tuple(self.list.entries)
        self.list.replace(fresh)
        self.words.renew()
        self._check(fresh)

    def _check(self, group: WordGroup):
        problem = group.problem()
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        chosen = group.scope == CHOSEN
        self.chosen_label.setVisible(chosen)
        self.chosen_button.setVisible(chosen)
        count = len(group.projects) + len(group.repositories)
        self.chosen_button.setText(f"{count} chosen" if count else "Choose")
        self._try()
        self.covered.setText("…")
        self._later.start()

    def _try(self, *_):
        group, text = self.list.current(), self.sample.text()
        if group is None or not text or not group.words or group.problem():
            self.sample.show_result(None)
            return
        guard = Guard((replace(group, on=True),))
        found = guard.in_added([Added("", ((1, text),))])
        self.sample.show_result(bool(found), "warn", "Private" if found else "Fine")

    # repositories

    def _owners_menu(self):
        """Owners of the saved repositories, the most frequent ones first."""
        engine = self.window_of.engine
        counted: Counter[str] = Counter()
        for root in self.window_of.saved_repos() if engine is not None else ():
            counted.update(filter(None, map(owner_of, engine.remotes(Path(root)))))
        menu = QMenu(self)
        chosen = listed(self.owners.text())
        low = {name.casefold() for name in chosen}
        for name, count in counted.most_common(20):
            action = menu.addAction(f"{name}\t{count}")
            action.setCheckable(True)
            action.setChecked(name.casefold() in low)
            action.triggered.connect(lambda on, n=name: self._take_owner(n, on))
        if not counted:
            menu.addAction("No owners").setEnabled(False)
        menu.exec(self.owners_button.mapToGlobal(QPoint(0, self.owners_button.height())))

    def _take_owner(self, name: str, on: bool):
        kept = [n for n in listed(self.owners.text()) if n.casefold() != name.casefold()]
        self.owners.setText(", ".join([*kept, name] if on else kept))
        self._edited()

    def _places_menu(self):
        """Projects first, then single repositories."""
        group = self.list.current()
        menu = QMenu(self)
        for project in self.window_of.projects.all():
            action = menu.addAction(icons.icon("disc-full", project.color), project.name)
            action.setCheckable(True)
            action.setChecked(project.id in group.projects)
            action.triggered.connect(lambda on, n=project.id: self._take_place(n, "", on))
        menu.addSeparator()
        here = {path_key(root) for root in group.repositories}
        for root in self.window_of.saved_repos():
            action = menu.addAction(icons.icon("repo"), Path(root).name)
            action.setCheckable(True)
            action.setChecked(path_key(root) in here)
            action.triggered.connect(lambda on, r=str(root): self._take_place(None, r, on))
        menu.exec(self.chosen_button.mapToGlobal(QPoint(0, self.chosen_button.height())))

    def _take_place(self, number: int | None, root: str, on: bool):
        group = self.list.current()
        if number is not None:
            kept = tuple(n for n in group.projects if n != number)
            fresh = replace(group, projects=(*kept, number) if on else kept)
        else:
            left = tuple(r for r in group.repositories if path_key(r) != path_key(root))
            fresh = replace(group, repositories=(*left, root) if on else left)
        self.list.replace(fresh)
        self._check(fresh)

    def _count(self):
        """Which of the saved repositories are protected. Servers are asked in the background."""
        group, window = self.list.current(), self.window_of
        engine = window.engine
        if group is None or self._job is not None:
            return
        if engine is None or not group.words or group.problem() or not group.on:
            self.covered.setText("None")
            self.covered.setToolTip("")
            return
        places = [(str(root), window.projects.ids(root)) for root in window.saved_repos()]

        def work():
            return [
                root
                for root, projects in places
                if Protection(False, groups=(group,), projects=projects).ready(engine, root).words
            ]

        job = self._job = Job(work, window)

        def finished():
            job.deleteLater()
            if job.abandoned or not isValid(self):
                return
            self._job = None
            if group != self.list.current():
                self._later.start()
                return
            found = job.value or []
            total = len(places)
            self.covered.setText(f"{len(found):,} of {total:,}" if found else "None")
            names = [Path(root).name for root in found]
            more = f"\nand {len(names) - 30} more" if len(names) > 30 else ""
            self.covered.setToolTip("\n".join(names[:30]) + more)

        job.finished.connect(finished)
        job.start()

    def close_jobs(self):
        self._later.stop()
        job, self._job = self._job, None
        if job is not None:
            job.token.cancel()
            self.window_of.retire(job)

    def groups(self) -> tuple[WordGroup, ...]:
        return tuple(group for group in self.list.entries if group.words)
