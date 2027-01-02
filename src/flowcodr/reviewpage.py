"""The page of the settings for the order of the files in a review and for moved code."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import QGridLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .components import Stepper, Switch, explained
from .entries import EntryList, fields
from .moved import LINES, Moves
from .triage import GROUP, OWN, SIGNS, Order, Section, own_name

# the names beside the fields need a little more room here
FIRST = 120


class ReviewPage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        order: Order = window.review_order
        moves: Moves = window.moved_code
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(heading("Files"))
        self.risky = self._switch(layout, "Important files first", order.risky)
        self.signs_part = QWidget()
        layout.addWidget(self.signs_part)
        part = QVBoxLayout(self.signs_part)
        part.setContentsMargins(0, 0, 0, 0)
        part.setSpacing(4)
        part.addWidget(heading("Check for"))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(0)
        self.signs: dict[str, Switch] = {}
        for at, sign in enumerate(sign for sign in SIGNS if sign.name != "paths"):
            switch = self.signs[sign.name] = Switch(sign.text, sign.tip)
            switch.setChecked(sign.name in order.signs)
            grid.addWidget(switch, at // 2, at % 2)
        part.addLayout(grid)
        rows = fields(FIRST)
        self.always, self.never = QLineEdit(order.always), QLineEdit(order.never)
        for row, (text, field) in enumerate(
            (("Always important", self.always), ("Never important", self.never))
        ):
            field.setObjectName("path")
            field.setPlaceholderText("src/net; *.def")
            field.setAccessibleName(text)
            rows.addWidget(QLabel(text), row, 0)
            rows.addWidget(field, row, 1)
        part.addLayout(rows)
        self.risky.toggled.connect(self.signs_part.setEnabled)
        self.signs_part.setEnabled(order.risky)
        layout.addWidget(heading("Sections"))
        self.lines = self._switch(
            layout,
            "Group files by kind",
            order.sections,
            "A line with a name above each kind of file in the list,\nsuch as Code, Tests and Docs",
        )
        self.sections_part = QWidget()
        layout.addWidget(self.sections_part)
        column = QVBoxLayout(self.sections_part)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.list = EntryList("Sections", "section", switches=False)
        self.list.look = self._look
        self.list.add_button("plus", "Add", self._add)
        self.up_button = self.list.add_button(
            "chevron-up", "Up (Alt+Up)", lambda: self.list.move(-1)
        )
        self.down_button = self.list.add_button(
            "chevron-down", "Down (Alt+Down)", lambda: self.list.move(1)
        )
        self.remove_button = self.list.add_button("trash", "Remove (Del)", self._remove)
        self.list.bar.addStretch()
        column.addWidget(self.list)
        self.form = QWidget()
        column.addWidget(self.form)
        rows = fields()
        self.form.setLayout(rows)
        self.name, self.files = QLineEdit(), QLineEdit()
        self.files.setObjectName("path")
        self.files.setPlaceholderText("client; *.lua")
        for row, (text, field) in enumerate((("Name", self.name), ("Files", self.files))):
            field.setAccessibleName(text)
            rows.addWidget(QLabel(text), row, 0)
            rows.addWidget(field, row, 1)
            field.textEdited.connect(self._edited)
        self.lines.toggled.connect(self.sections_part.setEnabled)
        self.sections_part.setEnabled(order.sections)
        self.list.chosen.connect(self._chosen)
        own = {own_name(section): section for section in order.own}
        self.list.set_entries([own.get(name, name) for name in order.groups])

        layout.addWidget(heading("Moved code"))
        self.dim = self._switch(
            layout,
            "Dim code that only moved",
            moves.on,
            "Lines that were cut from one place and put in another without a change",
        )
        self.moves_part = QWidget()
        layout.addWidget(self.moves_part)
        column = QVBoxLayout(self.moves_part)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.indented = self._switch(column, "Also with another indentation", moves.indented)
        self.skip = self._switch(
            column, "Skip with Next change", moves.skip, "Next change goes past moved code"
        )
        rows = fields()
        self.least = Stepper(*LINES, moves.lines, "lines", "Smallest block")
        rows.addWidget(
            explained(QLabel("Smallest block"), "Shorter pieces look the same by chance too often"),
            0,
            0,
        )
        rows.addWidget(self.least, 0, 2)
        column.addLayout(rows)
        self.dim.toggled.connect(self.moves_part.setEnabled)
        self.moves_part.setEnabled(moves.on)

    @staticmethod
    def _switch(layout, text: str, on: bool, tip: str = "") -> Switch:
        switch = Switch(text, tip)
        switch.setChecked(on)
        layout.addWidget(switch)
        return switch

    @staticmethod
    def _look(entry):
        if isinstance(entry, Section):
            return entry.name, entry.files, ("bookmark", "signal"), False
        group = GROUP[entry]
        return group.text, "", (group.icon, group.tone), False

    def _add(self):
        names = {entry.name for entry in self.list.entries if isinstance(entry, Section)}
        name = next(n for i in range(1, 1000) if (n := f"Section {i}") not in names)
        self.list.add(Section(name, ""))
        self.name.setFocus()
        self.name.selectAll()

    def _remove(self):
        if isinstance(self.list.current(), Section):
            self.list.remove()

    def _chosen(self, row: int):
        entry = self.list.current() if row >= 0 else None
        own = isinstance(entry, Section)
        self.form.setVisible(own)
        self.remove_button.setEnabled(own)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < len(self.list.entries) - 1)
        if own and (self.name.text(), self.files.text()) != (entry.name, entry.files):
            self.name.setText(entry.name)
            self.files.setText(entry.files)

    def _edited(self, *_):
        entry = self.list.current()
        if isinstance(entry, Section):
            name = self.name.text().strip().removeprefix(OWN) or entry.name
            self.list.replace(replace(entry, name=name, files=self.files.text().strip()))

    def order(self) -> Order:
        entries = self.list.entries
        own = {e.name: e for e in entries if isinstance(e, Section)}
        names = dict.fromkeys(own_name(e) if isinstance(e, Section) else e for e in entries)
        signs = {name for name, switch in self.signs.items() if switch.isChecked()}
        return Order(
            self.lines.isChecked(),
            self.risky.isChecked(),
            frozenset(signs | {"paths"}),
            self.always.text().strip(),
            self.never.text().strip(),
            tuple(names),
            tuple(own.values()),
        )

    def moves(self) -> Moves:
        return Moves(
            self.dim.isChecked(),
            self.least.value(),
            self.indented.isChecked(),
            self.skip.isChecked(),
        )
