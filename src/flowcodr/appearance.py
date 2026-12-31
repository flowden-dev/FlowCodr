"""The theme of the running app: dark, light or the one Windows uses."""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QLabel

from . import theme
from .theme import C, stylesheet

ROLES = (
    (QPalette.ColorRole.Window, "PANEL"),
    (QPalette.ColorRole.Base, "CODE"),
    (QPalette.ColorRole.AlternateBase, "PANEL"),
    (QPalette.ColorRole.Button, "RAISED"),
    (QPalette.ColorRole.WindowText, "TEXT"),
    (QPalette.ColorRole.Text, "TEXT"),
    (QPalette.ColorRole.ButtonText, "TEXT"),
    (QPalette.ColorRole.PlaceholderText, "FAINT"),
    (QPalette.ColorRole.Highlight, "SIGNAL_SOFT"),
    (QPalette.ColorRole.HighlightedText, "TEXT"),
    (QPalette.ColorRole.ToolTipBase, "TIP"),
    (QPalette.ColorRole.ToolTipText, "ON_TIP"),
)


class Appearance(QObject):
    """Applies a theme to the whole app and follows the system while it is asked to."""

    changed = Signal()

    def __init__(self, app, mono: str):
        super().__init__(app)
        self.app, self.mono = app, mono
        self.choice = ""
        self._busy = False
        self.hints = QGuiApplication.styleHints()
        self.hints.colorSchemeChanged.connect(self._system_changed)
        if sys.platform == "win32":
            app.installEventFilter(self)

    def choose(self, choice: str):
        """`system`, `dark` or `light`. Anything else counts as `system`."""
        choice = choice if choice in theme.THEMES else "system"
        if choice == self.choice:
            return
        first, self.choice = not self.choice, choice
        schemes = {"dark": Qt.ColorScheme.Dark, "light": Qt.ColorScheme.Light}
        self._busy = True
        try:
            self.hints.setColorScheme(schemes.get(choice, Qt.ColorScheme.Unknown))
        finally:
            self._busy = False
        self._apply(first)

    def _wanted(self) -> str:
        if self.choice != "system":
            return self.choice
        # a system without the setting gets the dark theme
        return "light" if self.hints.colorScheme() == Qt.ColorScheme.Light else "dark"

    def _system_changed(self, *_):
        if self.choice == "system" and not self._busy:
            self._apply(False)

    def _keep_fonts(self):
        """Windows gives lists and menus a font of their own, again with every other scheme."""
        font = self.app.font()
        for name in ("QAbstractItemView", "QMenu"):
            if self.app.font(name) != font:
                self.app.setFont(font, name)

    def _apply(self, first: bool):
        if not theme.use(self._wanted()) and not first:
            self._keep_fonts()
            return
        palette = self.app.palette()
        for role, name in ROLES:
            palette.setColor(role, QColor(getattr(C, name)))
        self.app.setPalette(palette)
        self.app.setStyleSheet(stylesheet(self.mono))
        self._keep_fonts()
        if not first:
            self._recolor_labels()
        for window in self.app.topLevelWidgets():
            if window.isVisible():
                self._title_bar(window)
        self.changed.emit()

    def _recolor_labels(self):
        """Labels keep colors inside their text, everything else reads them when it paints."""
        for widget in self.app.allWidgets():
            if isinstance(widget, QLabel) and "color:" in widget.text():
                widget.setText(theme.swapped(widget.text()))
            sheet = widget.styleSheet()
            if "color:" in sheet:
                widget.setStyleSheet(theme.swapped(sheet))

    @staticmethod
    def _title_bar(window):
        from .desktop import style_title_bar

        style_title_bar(window, C.BAR, C.LINE_STRONG, C.TEXT, theme.theme() == "dark")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and watched.isWidgetType() and watched.isWindow():
            self._title_bar(watched)
        return False
