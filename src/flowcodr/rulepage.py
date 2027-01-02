"""The page of the settings for the own rules of the review."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QVBoxLayout, QWidget

from . import icons
from .buildsetup import Dropdown, small_button
from .components import Switch, explained
from .entries import EntryList, TryField, beside, fields, problem_label
from .exchange import RULES
from .patternfield import PatternDialog, PatternEdit, found_in
from .rules import (
    CPP,
    CSHARP,
    EVERYWHERE,
    EXPRESSION,
    KINDS,
    LEVELS,
    PRESETS,
    PROJECT,
    PYTHON,
    REPOSITORY,
    SOURCE,
    TEXT,
    TONES,
    WARNING,
    WHERE,
    Rule,
)

FILES = (("C++", CPP), ("C#", CSHARP), ("Python", PYTHON), ("All code", SOURCE), ("All files", "*"))


class RulePage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        self._loading = False
        # the lines of code in the larger window
        self._example = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.list = EntryList("Rules", "rule")
        self.list.look = self._look
        self.list.switched = lambda rule, on: replace(rule, on=on)
        self.add_button = self.list.add_button("plus", "Add", self._add_menu)
        self.copy_button = self.list.add_button("copy", "Duplicate", self._duplicate)
        self.up_button = self.list.add_button(
            "chevron-up", "Up (Alt+Up)", lambda: self.list.move(-1)
        )
        self.down_button = self.list.add_button(
            "chevron-down", "Down (Alt+Down)", lambda: self.list.move(1)
        )
        self.remove_button = self.list.add_button("trash", "Remove (Del)", self.list.remove)
        self.list.bar.addStretch()
        self.list.add_exchange(RULES, window.places)
        self.list.empty.clicked.connect(self._add_menu)
        layout.addWidget(self.list)
        self.form = QWidget()
        layout.addWidget(self.form)
        column = QVBoxLayout(self.form)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(heading("Rule"))
        grid = fields()
        self.name = QLineEdit()
        self.pattern = PatternEdit()
        self.enlarge_button = small_button("fit", "Larger field", lambda _=False: self.enlarge())
        self.kind = self._choice(KINDS, "Kind of pattern")
        self.where = self._choice(WHERE, "Look in")
        self.files = QLineEdit()
        self.files.setObjectName("path")
        self.files.setPlaceholderText("*.cpp; *.h; src/net")
        self.files_button = self._files_button()
        self.unless = PatternEdit()
        self.unless.setPlaceholderText("Regular expression")
        self.advice = QLineEdit()
        self.advice.setPlaceholderText("What to do instead")
        self.level = self._choice(LEVELS, "Level")
        for at, (key, _) in enumerate(LEVELS):
            self.level.setItemIcon(at, icons.icon("flag", TONES[key]))
        places = [(EVERYWHERE, "All repositories")]
        places += [(f"{PROJECT}{p.id}", p.name) for p in window.projects.all()]
        places += [(f"{REPOSITORY}{root}", Path(root).name) for root in window.saved_repos()]
        self.scope = self._choice(places, "Repositories")
        self.sample = TryField("Paste a line of code")
        for row, (text, field, button, tip) in enumerate(
            (
                ("Name", self.name, None, ""),
                ("Kind", self.kind, None, ""),
                ("Pattern", self.pattern, self.enlarge_button, ""),
                ("Except", self.unless, None, "A line that fits this expression is fine"),
                ("Look in", self.where, None, ""),
                ("Files", self.files, self.files_button, ""),
                ("Level", self.level, None, ""),
                ("Advice", self.advice, None, "Shown with every line that is found"),
                ("Repositories", self.scope, None, ""),
                ("Try", self.sample, None, ""),
            )
        ):
            field.setAccessibleName(text)
            label = QLabel(text)
            name = explained(label, tip) if tip else label
            if isinstance(field, PatternEdit):
                # beside the first line of a field that grows
                name.setContentsMargins(0, 4, 0, 0)
                grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            else:
                grid.addWidget(name, row, 0)
            if button is None:
                grid.addWidget(field, row, 1)
            else:
                line = beside(field, button)
                if isinstance(field, PatternEdit):
                    line.setAlignment(button, Qt.AlignmentFlag.AlignTop)
                grid.addLayout(line, row, 1)
        column.addLayout(grid)
        self.problem = problem_label()
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 8, 0)
        row.addWidget(self.problem)
        column.addLayout(row)
        self.case = Switch("Match case")
        self.new_only = Switch(
            "Only new lines", "Otherwise every line of a file that the patch changes"
        )
        column.addWidget(self.case)
        column.addWidget(self.new_only)
        for field in (self.name, self.pattern, self.files, self.unless, self.advice):
            field.textEdited.connect(self._edited)
        for box in (self.kind, self.where, self.level, self.scope):
            box.activated.connect(self._edited)
        for switch in (self.case, self.new_only):
            switch.toggled.connect(self._edited)
        self.sample.textChanged.connect(self._try)
        self.list.chosen.connect(self._chosen)
        self.list.set_entries(window.own_rules)

    @staticmethod
    def _choice(choices, name: str) -> Dropdown:
        box = Dropdown()
        box.setAccessibleName(name)
        for key, text in choices:
            box.addItem(text, key)
        return box

    def enlarge(self):
        """The pattern in a window of its own, for long ones and to try them with more lines."""
        rule = self.list.current()
        if rule is None:
            return
        dialog = PatternDialog(self.window(), rule, self._example or self.sample.text())
        if dialog.exec() == PatternDialog.DialogCode.Accepted:
            self.list.replace(dialog.rule())
            self._chosen(self.list.row())
        self._example = dialog.sample.toPlainText()
        dialog.deleteLater()

    def _files_button(self):
        return small_button("chevron-down", "Kinds of files", lambda _=False: self._files_menu())

    def _files_menu(self):
        menu = QMenu(self)
        for text, files in FILES:
            menu.addAction(text, lambda f=files: self._take_files(f))
        menu.exec(self.files_button.mapToGlobal(QPoint(0, self.files_button.height())))

    def _take_files(self, files: str):
        self.files.setText(files)
        self._edited()

    @staticmethod
    def _look(rule: Rule):
        where = dict(WHERE)[rule.where]
        return rule.name, where, ("flag", TONES[rule.level]), bool(rule.problem())

    # the list

    def _add_menu(self):
        menu = QMenu(self)
        menu.addAction(icons.icon("plus"), "Empty rule", self._add_empty)
        menu.addSeparator()
        known = {rule.name for rule in self.list.entries}
        for preset in PRESETS:
            action = menu.addAction(icons.icon("flag", TONES[preset.level]), preset.name)
            action.setEnabled(preset.name not in known)
            action.triggered.connect(lambda _=False, p=preset: self._add(replace(p, on=True)))
        button = self.add_button if self.list.entries else self.list.empty
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def _add(self, rule: Rule):
        self.list.add(rule)

    def _add_empty(self):
        self._add(Rule("New rule", "", CPP, kind=TEXT, level=WARNING))
        self.name.setFocus()
        self.name.selectAll()

    def _duplicate(self):
        rule = self.list.current()
        if rule is not None:
            self._add(replace(rule, name=f"{rule.name} copy"))

    def _chosen(self, row: int):
        rule = self.list.current() if row >= 0 else None
        self.form.setVisible(rule is not None)
        for button in (self.copy_button, self.remove_button):
            button.setEnabled(rule is not None)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < len(self.list.entries) - 1)
        if rule is None:
            return
        self._loading = True
        for field, text in (
            (self.name, rule.name),
            (self.pattern, rule.pattern),
            (self.files, rule.files),
            (self.unless, rule.unless),
            (self.advice, rule.advice),
        ):
            if field.text() != text:
                field.setText(text)
                field.setCursorPosition(0)
        for box, key in (
            (self.kind, rule.kind),
            (self.where, rule.where),
            (self.level, rule.level),
            (self.scope, rule.scope),
        ):
            at = box.findData(key)
            if at < 0:
                # a project or a repository that is gone
                box.addItem("Removed", key)
                at = box.count() - 1
            box.setCurrentIndex(at)
        self.case.setChecked(rule.case)
        self.new_only.setChecked(rule.new_only)
        self._loading = False
        self._check(rule)

    # the fields

    def _edited(self, *_):
        rule = self.list.current()
        if self._loading or rule is None:
            return
        fresh = replace(
            rule,
            name=self.name.text().strip() or "Rule",
            pattern=self.pattern.text(),
            files=self.files.text().strip(),
            unless=self.unless.text(),
            advice=self.advice.text().strip(),
            kind=self.kind.currentData(),
            where=self.where.currentData(),
            level=self.level.currentData(),
            scope=self.scope.currentData(),
            case=self.case.isChecked(),
            new_only=self.new_only.isChecked(),
        )
        self.list.replace(fresh)
        self._check(fresh)

    def _check(self, rule: Rule):
        problem = rule.problem() if rule.pattern or rule.kind == EXPRESSION else ""
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        expression = rule.kind == EXPRESSION
        self.pattern.setPlaceholderText("Regular expression" if expression else "Text")
        self.pattern.colors.use(expression)
        self._try()

    def _try(self, *_):
        rule, text = self.list.current(), self.sample.text()
        if rule is None or not text or rule.problem():
            self.sample.show_result(None)
            return
        found = found_in(rule, text)
        self.sample.show_result(bool(found), TONES[rule.level], "Fits" if found else "No match")

    def rules(self) -> tuple[Rule, ...]:
        """Everything that is complete. An empty rule is not kept."""
        return tuple(rule for rule in self.list.entries if rule.pattern)
