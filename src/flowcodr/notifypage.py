"""The page of the settings for notifications."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .buildsetup import Dropdown, small_button
from .components import Stepper, Switch
from .news import EVERYWHERE, FAVORITES, KINDS, MINUTES, PROJECT, SECONDS, Wishes
from .sounds import FILE, NAMES, NONE


class NotifyPage(QWidget):
    def __init__(self, window, heading):
        super().__init__()
        self.window_of = window
        wishes = window.notifier.wishes
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.on = Switch("Show on the desktop")
        self.on.setChecked(wishes.on)
        layout.addWidget(self.on)
        self.rest = QWidget()
        layout.addWidget(self.rest)
        column = QVBoxLayout(self.rest)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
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
            box.setEnabled(switch.isChecked())
            switch.toggled.connect(box.setEnabled)
            box.activated.connect(lambda *_: self._sounds_chosen())
            row.addWidget(switch, 1)
            row.addWidget(box)
            row.addWidget(listen)
            column.addLayout(row)
        grid = QGridLayout()
        grid.setContentsMargins(8, 4, 8, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 100)
        grid.setColumnStretch(1, 1)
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
        column.addWidget(heading("Display"))
        grid = QGridLayout()
        grid.setContentsMargins(8, 0, 8, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 100)
        grid.setColumnStretch(1, 1)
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
        self.front = self._switch(column, "While FlowCodr is in front", wishes.front)
        self.quiet = self._switch(column, "Silent in full screen", wishes.quiet)
        self.quiet.setToolTip("Games and presentations")
        column.addWidget(heading("Background"))
        grid = QGridLayout()
        grid.setContentsMargins(8, 0, 8, 4)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 100)
        grid.setColumnStretch(1, 1)
        places = [(EVERYWHERE, "All"), (FAVORITES, "Favorites")]
        places += [(f"{PROJECT}{p.id}", p.name) for p in window.projects.all()]
        if wishes.scope not in dict(places):
            places.append((wishes.scope, "Deleted project"))
        self.scope = self._choice(grid, 0, "Repositories", places, wishes.scope)
        times = [(n, "1 minute" if n == 1 else f"{n} minutes") for n in MINUTES]
        self.minutes = self._choice(grid, 1, "Check every", times, wishes.minutes)
        column.addLayout(grid)
        self.tray = self._switch(column, "Keep running when closed", wishes.tray)
        self.tray.setToolTip("With an icon beside the clock")
        self.on.toggled.connect(self.rest.setEnabled)
        self.rest.setEnabled(wishes.on)
        self._sounds_chosen()

    @staticmethod
    def _switch(column, text: str, on: bool) -> Switch:
        switch = Switch(text)
        switch.setChecked(on)
        column.addWidget(switch)
        return switch

    @staticmethod
    def _choice(grid, row: int, name: str, choices, chosen) -> Dropdown:
        box = Dropdown()
        box.setAccessibleName(name)
        for value, label in choices:
            box.addItem(label, value)
        box.setCurrentIndex(max(0, box.findData(chosen)))
        grid.addWidget(QLabel(name), row, 0)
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
            front=self.front.isChecked(),
            quiet=self.quiet.isChecked(),
            tray=self.tray.isChecked(),
        )
