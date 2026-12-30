"""Tooltips that name the hotkey of a control and keep up when it changes."""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QWidget

from .keys import KEYS, named, sequences


class Hint(NamedTuple):
    text: str
    # the action in keys.py
    name: str


def hint(widget: QWidget, tip: str | Hint):
    """Give a control its tooltip and its name for screen readers."""
    if isinstance(tip, Hint):
        widget.setProperty("hint", tip.text)
        widget.setProperty("hotkey", tip.name)
        widget.setToolTip(named(*tip))
        widget.setAccessibleName(tip.text)
    else:
        widget.setProperty("hotkey", None)
        widget.setToolTip(tip)
        widget.setAccessibleName(tip.split(" (")[0])


def refresh_hints(root: QWidget):
    for widget in root.findChildren(QWidget):
        name = widget.property("hotkey")
        if name:
            widget.setToolTip(named(widget.property("hint"), name))


def pressed(event: QKeyEvent, name: str) -> bool:
    """Whether a key press in a certain view is the hotkey of an action."""
    if not KEYS[name]:
        return False
    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    keys = QKeySequence(modifiers.value | event.key())
    return any(keys == QKeySequence(wanted) for wanted in sequences(name))
