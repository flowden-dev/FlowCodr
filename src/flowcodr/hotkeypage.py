"""The hotkeys in the settings: every action with its keys, in groups."""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .components import SearchField, icon_label
from .hints import hint
from .keys import ACTIONS, GROUPS, KEYS, Action, default_keys, problem_of, shown_keys, users_of
from .popups import tool_button

_MODIFIER_KEYS = (
    Qt.Key.Key_Control,
    Qt.Key.Key_Shift,
    Qt.Key.Key_Alt,
    Qt.Key.Key_AltGr,
    Qt.Key.Key_Meta,
)


def keys_of(event, numbered: bool = False) -> str:
    """The keys of a key press as text, or nothing while only Ctrl, Alt or Shift are down."""
    if event.key() in _MODIFIER_KEYS or event.key() in (0, Qt.Key.Key_unknown):
        return ""
    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    if numbered:
        # with Shift the key writes something else
        code = event.nativeScanCode() - 1 if sys.platform == "win32" else 0
        if not (Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_9 or 1 <= code <= 9):
            return ""
        name = QKeySequence(modifiers.value | Qt.Key.Key_1).toString(
            QKeySequence.SequenceFormat.PortableText
        )
        return name.removesuffix("1").removesuffix("+")
    text = event.text()
    if text and text.isprintable() and not text.isalnum() and not text.isspace():
        # Shift only helped to write the sign
        modifiers &= ~Qt.KeyboardModifier.ShiftModifier
    key = Qt.Key.Key_Return if event.key() == Qt.Key.Key_Enter else event.key()
    if key == Qt.Key.Key_Backtab:
        key = Qt.Key.Key_Tab
    return QKeySequence(modifiers.value | key).toString(QKeySequence.SequenceFormat.PortableText)


class KeyField(QPushButton):
    """The keys of an action. After a click the next keys take their place."""

    chosen = Signal(str)

    def __init__(self, action: Action):
        super().__init__()
        self.action, self.keys = action, ""
        self.setObjectName("keyField")
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedWidth(150)
        self.toggled.connect(lambda _: self._show())

    def set_keys(self, keys: str):
        self.keys = keys
        self._show()

    def _show(self):
        keys = shown_keys(self.keys, self.action.numbered)
        waiting = "Press with a number" if self.action.numbered else "Press keys"
        self.setText(waiting if self.isChecked() else keys or "None")
        self.setProperty("empty", not keys)
        self.setAccessibleName(f"{self.action.text}: {keys or 'no hotkey'}")
        self.setToolTip("Esc cancels, Backspace removes" if self.isChecked() else "")
        self.style().unpolish(self)
        self.style().polish(self)

    def focusOutEvent(self, event):
        self.setChecked(False)
        super().focusOutEvent(event)

    def event(self, event):
        if self.isChecked() and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if self.isChecked() and event.type() == QEvent.Type.KeyPress:
            # also Tab, which would go on to the next control
            self._pressed(event)
            return True
        return super().event(event)

    def _pressed(self, event):
        event.accept()
        if event.key() == Qt.Key.Key_Escape:
            self.setChecked(False)
        elif event.key() == Qt.Key.Key_Backspace and not event.modifiers():
            self.setChecked(False)
            self.chosen.emit("")
        else:
            keys = keys_of(event, self.action.numbered)
            if keys:
                self.setChecked(False)
                self.chosen.emit(keys)


class HotkeyRow(QWidget):
    def __init__(self, action: Action):
        super().__init__()
        self.setObjectName("hotkeyRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.action = action
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 2, 8, 2)
        row.setSpacing(10)
        row.addWidget(icon_label(action.icon))
        self.name = QLabel(action.text)
        row.addWidget(self.name, 1)
        self.reset_button = tool_button("undo", "Default")
        keep = self.reset_button.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.reset_button.setSizePolicy(keep)
        row.addWidget(self.reset_button)
        self.field = KeyField(action)
        row.addWidget(self.field)

    def show_keys(self, keys: str, usual: str):
        self.field.set_keys(keys)
        self.reset_button.setVisible(keys != usual)
        if keys != usual:
            tip = shown_keys(usual, self.action.numbered)
            self.reset_button.setToolTip(f"Default ({tip})")


class HotkeyPage(QWidget):
    """The changes are only kept here until the settings are saved."""

    def __init__(self):
        super().__init__()
        self.chosen = dict(KEYS.chosen)
        self.rows: dict[str, HotkeyRow] = {}
        self.groups: list[tuple[QLabel, list[HotkeyRow]]] = []

    def build(self):
        """So many rows take a moment, so they are only made for somebody who opens the page."""
        if self.rows:
            return
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 8, 0)
        head.setSpacing(8)
        self.search = SearchField("search", "Search action or keys")
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search, 1)
        head.addStretch(1)
        self.keyboard = QLabel(KEYS.keyboard.title)
        self.keyboard.setObjectName("dim")
        self.keyboard.setToolTip("Keyboard in use")
        head.addWidget(icon_label("keyboard"))
        head.addWidget(self.keyboard)
        self.reset_all = QToolButton()
        self.reset_all.setObjectName("ghost")
        self.reset_all.setIcon(icons.icon("undo"))
        self.reset_all.setIconSize(QSize(16, 16))
        self.reset_all.setCursor(Qt.CursorShape.PointingHandCursor)
        hint(self.reset_all, "All defaults")
        self.reset_all.clicked.connect(self._reset_all)
        head.addWidget(self.reset_all)
        column.addLayout(head)
        body = QWidget()
        rows = QVBoxLayout(body)
        rows.setContentsMargins(0, 0, 8, 8)
        rows.setSpacing(0)
        for title, actions in GROUPS:
            heading = QLabel(title)
            heading.setObjectName("cardTitle")
            heading.setContentsMargins(8, 12, 8, 4)
            rows.addWidget(heading)
            members = []
            for action in actions:
                row = HotkeyRow(action)
                row.field.chosen.connect(lambda keys, action=action: self._choose(action, keys))
                row.reset_button.clicked.connect(lambda _=False, a=action: self._reset(a))
                rows.addWidget(row)
                members.append(row)
                self.rows[action.name] = row
            self.groups.append((heading, members))
        rows.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        self.scroll = scroll
        column.addWidget(scroll, 1)
        self.note = QLabel()
        self.note.setObjectName("warnNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setContentsMargins(8, 0, 8, 0)
        self.note.hide()
        column.addWidget(self.note)
        self._show()

    def _show(self):
        keys = KEYS.worked_out(self.chosen)
        for name, row in self.rows.items():
            row.show_keys(keys[name], default_keys(ACTIONS[name], KEYS.keyboard))
        self.reset_all.setEnabled(bool(self.chosen))

    def _say(self, text: str = ""):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _choose(self, action: Action, keys: str):
        problem = problem_of(keys, action) if keys else ""
        if problem:
            self._say(f"{shown_keys(keys)}: {problem}")
            self._show()
            return
        before = KEYS.worked_out(self.chosen)
        losers = users_of(keys, action, before)
        for name in losers:
            self.chosen[name] = ""
        if keys == default_keys(action, KEYS.keyboard):
            self.chosen.pop(action.name, None)
        else:
            self.chosen[action.name] = keys
        names = " and ".join(ACTIONS[name].text for name in losers)
        self._say(f"No hotkey left for {names}" if losers else "")
        self._show()

    def _reset(self, action: Action):
        self._choose(action, default_keys(action, KEYS.keyboard))

    def _reset_all(self):
        self.chosen = {}
        self._say()
        self._show()

    def _filter(self, text: str):
        words = text.casefold().split()
        for heading, members in self.groups:
            any_shown = False
            for row in members:
                known = f"{heading.text()} {row.action.text} {row.field.text()}".casefold()
                shown = all(word in known for word in words)
                row.setVisible(shown)
                any_shown |= shown
            heading.setVisible(any_shown)
