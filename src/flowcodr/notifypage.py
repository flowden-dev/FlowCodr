"""The page of the settings for notifications."""

from __future__ import annotations

import re

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import desktop
from .buildsetup import Dropdown, small_button
from .components import Stepper, Switch, explained
from .entries import beside, fields
from .news import (
    EVERYWHERE,
    FAVORITES,
    GAMING,
    IN_FRONT,
    KINDS,
    MINUTES,
    PROJECT,
    SECONDS,
    WATCHING,
    Wishes,
)
from .sounds import FILE, NAMES, NONE

# the names are at the left of one column on the whole page
FIRST = 158


class NotifyPage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        self.window_of = window
        wishes = window.notifier.wishes
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.on = Switch("Notifications")
        self.on.setChecked(wishes.on)
        layout.addWidget(self.on)
        self.rest = QWidget()
        layout.addWidget(self.rest)
        column = QVBoxLayout(self.rest)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.sound = self._switch(column, "Sound", wishes.sound)
        column.addWidget(heading("Events"))
        self.kinds: dict[str, Switch] = {}
        self.sounds: dict[str, QComboBox] = {}
        for kind in KINDS:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 8, 0)
            row.setSpacing(8)
            switch = self.kinds[kind.name] = Switch(kind.text)
            switch.setChecked(kind.name in wishes.shown)
            box = self.sounds[kind.name] = Dropdown()
            box.setAccessibleName(f"Sound of {kind.text}")
            box.setFixedWidth(120)
            for name, label in NAMES:
                box.addItem(label, name)
            box.setCurrentIndex(max(0, box.findData(wishes.sound_of(kind.name))))
            listen = small_button("play", "Preview", lambda _=False, k=kind.name: self._preview(k))
            switch.toggled.connect(self._enable)
            box.activated.connect(lambda *_: self._sounds_chosen())
            row.addWidget(switch, 1)
            row.addWidget(box)
            row.addWidget(listen)
            column.addLayout(row)
        grid = fields(FIRST)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setPageStep(10)
        self.volume.setValue(wishes.volume)
        self.volume.setAccessibleName("Volume")
        self.percent = QLabel()
        self.percent.setObjectName("dim")
        self.percent.setMinimumWidth(38)
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.volume.valueChanged.connect(self._show_percent)
        self._show_percent(wishes.volume)
        grid.addWidget(QLabel("Volume"), 0, 0)
        grid.addWidget(self.volume, 0, 1)
        grid.addWidget(self.percent, 0, 2)
        self.file = QLineEdit(wishes.file)
        self.file.setObjectName("path")
        self.file.setPlaceholderText("WAV file")
        self.file.setAccessibleName("Own file")
        self.file_label = QLabel("Own file")
        self.browse = small_button("folder", "Browse", self._choose_file)
        for at, part in enumerate((self.file_label, self.file, self.browse)):
            grid.addWidget(part, 1, at)
        column.addLayout(grid)
        self._add_quiet_times(column, heading, wishes)
        column.addWidget(heading("Display"))
        grid = fields(FIRST)
        self.side = self._choice(
            grid, 0, "Position", (("right", "Bottom right"), ("left", "Bottom left")), wishes.side
        )
        self.seconds = Stepper(*SECONDS, wishes.seconds, "s", "Duration")
        grid.addWidget(QLabel("Duration"), 1, 0)
        grid.addWidget(self.seconds, 1, 1, Qt.AlignmentFlag.AlignLeft)
        column.addLayout(grid)
        self.stays = self._switch(column, "Until closed", wishes.stays)
        self.stays.toggled.connect(lambda on: self.seconds.setEnabled(not on))
        self.seconds.setEnabled(not wishes.stays)
        column.addWidget(heading("Background"))
        grid = fields(FIRST)
        places = [(EVERYWHERE, "All"), (FAVORITES, "Favorites")]
        places += [(f"{PROJECT}{p.id}", p.name) for p in window.projects.all()]
        if wishes.scope not in dict(places):
            places.append((wishes.scope, "Deleted project"))
        self.scope = self._choice(grid, 0, "Repositories", places, wishes.scope)
        times = [(n, "1 minute" if n == 1 else f"{n} minutes") for n in MINUTES]
        self.minutes = self._choice(grid, 1, "Check every", times, wishes.minutes)
        column.addLayout(grid)
        self.tray = self._switch(
            column,
            "Keep running when closed",
            wishes.tray,
            "Closing the window leaves an icon beside the clock, and news still arrive",
        )
        self.on.toggled.connect(self.rest.setEnabled)
        self.rest.setEnabled(wishes.on)
        self.sound.toggled.connect(self._enable)
        self._enable()
        self._sounds_chosen()

    def _add_quiet_times(self, column, heading, wishes: Wishes):
        """What happens while something else has the attention."""
        column.addWidget(heading("Quiet times"))
        grid = fields(FIRST)
        self.gaming = self._choice(
            grid,
            0,
            "Games and full screen",
            GAMING,
            wishes.gaming,
            "Games, films and presentations that fill the screen.\n"
            "Show later keeps the messages until they end.",
        )
        self.watching = self._choice(
            grid,
            1,
            "Video playing",
            WATCHING,
            wishes.watching,
            "Players, browsers and calls that keep the screen awake,\nalso in a small window",
        )
        self.in_front = self._choice(grid, 2, "FlowCodr in front", IN_FRONT, wishes.in_front)
        self.programs = QLineEdit("; ".join(wishes.programs))
        self.programs.setObjectName("path")
        self.programs.setPlaceholderText("game.exe; player.exe")
        self.programs.setAccessibleName("Quiet programs")
        self.programs_button = small_button(
            "chevron-down", "Running programs", lambda _=False: self._programs_menu()
        )
        name = explained(
            QLabel("Quiet programs"), "They count as a game while their window is in front"
        )
        grid.addWidget(name, 3, 0)
        grid.addLayout(beside(self.programs, self.programs_button), 3, 1)
        column.addLayout(grid)

    def _programs_menu(self):
        menu = QMenu(self)
        chosen = {name.casefold() for name in self._programs()}
        running = desktop.programs_with_windows()
        for name in running:
            action = menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(name.casefold() in chosen)
            action.triggered.connect(lambda on, n=name: self._take_program(n, on))
        if not running:
            menu.addAction("No programs").setEnabled(False)
        below = QPoint(0, self.programs_button.height())
        menu.exec(self.programs_button.mapToGlobal(below))

    def _take_program(self, name: str, on: bool):
        kept = [n for n in self._programs() if n.casefold() != name.casefold()]
        self.programs.setText("; ".join([*kept, name] if on else kept))

    def _programs(self) -> tuple[str, ...]:
        """Only the names of the files count, also when somebody pastes a whole path."""
        names = re.split(r"[;,\n]", self.programs.text())
        found = (re.split(r"[\\/]", name.strip().strip('"'))[-1] for name in names)
        return tuple(dict.fromkeys(name for name in found if name))

    def _enable(self, *_):
        """What does nothing at the moment is gray."""
        loud = self.sound.isChecked()
        for name, switch in self.kinds.items():
            self.sounds[name].setEnabled(loud and switch.isChecked())
        for part in (self.volume, self.percent, self.file, self.browse):
            part.setEnabled(loud)

    @staticmethod
    def _switch(column, text: str, on: bool, tip: str = "") -> Switch:
        switch = Switch(text, tip)
        switch.setChecked(on)
        column.addWidget(switch)
        return switch

    @staticmethod
    def _choice(grid, row: int, name: str, choices, chosen, tip: str = "") -> Dropdown:
        box = Dropdown()
        box.setAccessibleName(name)
        for value, label in choices:
            box.addItem(label, value)
        box.setCurrentIndex(max(0, box.findData(chosen)))
        label = QLabel(name)
        grid.addWidget(explained(label, tip) if tip else label, row, 0)
        grid.addWidget(box, row, 1)
        return box

    def _show_percent(self, value: int):
        self.percent.setText(f"{value} %")

    def _sounds_chosen(self):
        """The field for a file is only there when a sound needs it."""
        own = any(box.currentData() == FILE for box in self.sounds.values())
        for part in (self.file_label, self.file, self.browse):
            part.setVisible(own)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a sound", "", "Sounds (*.wav)")
        if path:
            self.file.setText(path)

    def _preview(self, kind: str):
        self.window_of.notifier.preview(self.wishes(), kind)

    def wishes(self) -> Wishes:
        return Wishes(
            on=self.on.isChecked(),
            shown=frozenset(name for name, box in self.kinds.items() if box.isChecked()),
            sounds=tuple((n, box.currentData() or NONE) for n, box in self.sounds.items()),
            volume=self.volume.value(),
            file=self.file.text().strip().strip('"'),
            seconds=self.seconds.value(),
            stays=self.stays.isChecked(),
            side=self.side.currentData(),
            scope=self.scope.currentData(),
            minutes=self.minutes.currentData(),
            sound=self.sound.isChecked(),
            in_front=self.in_front.currentData(),
            gaming=self.gaming.currentData(),
            watching=self.watching.currentData(),
            programs=self._programs(),
            tray=self.tray.isChecked(),
        )
