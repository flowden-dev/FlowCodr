"""Palette, bundled fonts, Qt style sheet and code syntax colors."""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

from pygments.style import Style
from pygments.token import (
    Comment,
    Error,
    Generic,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Token,
)

RESOURCES = Path(__file__).resolve().parent / "resources"


class C:
    """Color roles of the theme in use. Surfaces are neutral, color carries meaning: the accent
    is focus and action, red and green are removed and added, amber needs attention.
    `use` swaps the values, so read them when something is painted and never keep a copy."""

    # areas from the frame to the content
    BAR = "#242427"
    PANEL = "#1f1f22"
    CODE = "#161618"
    VOID = "#1f1f22"
    # floats above everything: menus, popups, quiet buttons
    RAISED = "#2c2c2f"
    # a row under the mouse
    ROW = "#2b2b2f"
    HOVER = "#36363a"
    LINE = "#38383b"
    LINE_STRONG = "#515156"
    OUTLINE = "#7d7d82"
    TEXT = "#f2f2f3"
    DIM = "#a3a3a8"
    FAINT = "#94949a"
    SIGNAL = "#3fdcf5"
    SIGNAL_OVER = "#6ee6f9"
    SIGNAL_DOWN = "#2fc3da"
    SIGNAL_SOFT = "#143a42"
    SIGNAL_SOFT_OVER = "#1b4b55"
    SIGNAL_LINE = "#2b8494"
    ON_SIGNAL = "#06222a"
    SELECTION = "#1f5562"
    AMBER = "#f5b84d"
    AMBER_SOFT = "#352b17"
    AMBER_SOFT_OVER = "#46391e"
    YELLOW = "#ffd84a"
    YELLOW_OVER = "#ffe278"
    ON_YELLOW = "#05222b"
    # around the star of a favorite, so that it is seen on white too
    STAR_LINE = "#ffd84a"
    VIOLET = "#c792ea"
    REMOVED = "#ff7088"
    REMOVED_SOFT = "#45222a"
    REMOVED_STRONG = "#7c3543"
    ADDED = "#4bd79b"
    ADDED_OVER = "#73e2b2"
    ADDED_SOFT = "#1d3a2d"
    ADDED_STRONG = "#2f6e50"
    BLOCKED = "#333337"
    ON_BLOCKED = "#8a8a90"
    GUTTER = "#161618"
    GAP = "#2a2a2d"
    # the same in both themes
    TIP = "#3a3a3e"
    ON_TIP = "#f2f2f4"
    TIP_LINE = "#525257"


DARK = {name: value for name, value in vars(C).items() if name.isupper()}
LIGHT = DARK | {
    "BAR": "#e9e9ec",
    "PANEL": "#f3f3f5",
    "CODE": "#ffffff",
    "VOID": "#f3f3f5",
    "RAISED": "#fefefe",
    "ROW": "#e8e8eb",
    "HOVER": "#dedee2",
    "LINE": "#d2d2d6",
    "LINE_STRONG": "#b6b6bc",
    "OUTLINE": "#7c7c82",
    "TEXT": "#1b1b1d",
    "DIM": "#5f5f64",
    "FAINT": "#68686e",
    "SIGNAL": "#006f84",
    "SIGNAL_OVER": "#00859e",
    "SIGNAL_DOWN": "#005b6d",
    "SIGNAL_SOFT": "#cdeef5",
    "SIGNAL_SOFT_OVER": "#b4e3ed",
    "SIGNAL_LINE": "#4fa3b4",
    "ON_SIGNAL": "#fffffe",
    "SELECTION": "#b5e2ec",
    "AMBER": "#8f5500",
    "AMBER_SOFT": "#fcefd6",
    "AMBER_SOFT_OVER": "#f7e2ba",
    "YELLOW": "#ffd23a",
    "YELLOW_OVER": "#ffdd66",
    "STAR_LINE": "#b17c00",
    "VIOLET": "#7a3bb0",
    "REMOVED": "#b3223f",
    "REMOVED_SOFT": "#f8dde2",
    "REMOVED_STRONG": "#efb0bd",
    "ADDED": "#0f6e43",
    "ADDED_OVER": "#148553",
    "ADDED_SOFT": "#d3eee0",
    "ADDED_STRONG": "#9bd8b9",
    "BLOCKED": "#dcdce0",
    "ON_BLOCKED": "#7a7a80",
    "GUTTER": "#ffffff",
    "GAP": "#e4e4e8",
}
# code and file kinds. Comparisons travel with the dark colors and are translated when painted
_LIGHT_CODE = {
    "#c792ea": "#7a3bb0",
    "#3fdcf5": "#006f84",
    "#ffd166": "#7d5700",
    "#ff8f6b": "#a33d17",
    "#a3a3a8": "#5f5f64",
    "#b9b9be": "#55555a",
    "#c9c9ce": "#45454a",
    "#8fc7ff": "#1f5fa8",
}
# for projects, in the order they are given away. Strong, and as different as colors can be
PROJECT_COLORS = (
    "#4c8dff",
    "#ff86c8",
    "#ff8a34",
    "#3ddc84",
    "#9b6bff",
    "#ffc53a",
    "#12b5a6",
    "#ff4d4f",
    "#d94ff0",
    "#b4de38",
    "#2fb7ff",
    "#a3f0d6",
    "#ffb49c",
    "#5560f0",
    "#9fb0c6",
)
THEMES = ("system", "dark", "light")
_theme = "dark"


def theme() -> str:
    return _theme


def use(name: str) -> bool:
    """Swap the colors. Tells whether something changed."""
    global _theme
    if name == _theme:
        return False
    for role, value in (LIGHT if name == "light" else DARK).items():
        setattr(C, role, value)
    _theme = name
    shown.cache_clear()
    project_shade.cache_clear()
    return True


def _luminance(color: str) -> float:
    parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@lru_cache(maxsize=512)
def mixed(color: str, ground: str, part: float) -> str:
    """A color over another one, as if it let some of it through."""
    pairs = ((int(color[i : i + 2], 16), int(ground[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a * part + b * (1 - part)):02x}" for a, b in pairs)


def _light(color: str) -> str:
    parts = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    while contrast("#{:02x}{:02x}{:02x}".format(*parts), LIGHT["CODE"]) < 4.5:
        parts = [int(part * 0.94) for part in parts]
    return "#{:02x}{:02x}{:02x}".format(*parts)


@lru_cache(maxsize=512)
def shown(color: str) -> str:
    """The color of the theme in use for a color of the dark theme."""
    if _theme == "dark" or not re.fullmatch("#[0-9a-f]{6}", color):
        return color
    if color in _LIGHT_CODE:
        return _LIGHT_CODE[color]
    role = next((role for role, value in DARK.items() if value == color), None)
    if role:
        return LIGHT[role]
    return _light(color)


@lru_cache(maxsize=512)
def project_shade(color: str, ground: str = "") -> str:
    """The color of a project as it can be read on a faint ground of itself. Any color may be
    chosen, so a dark one gets lighter in the dark theme and a light one darker in the other."""
    ground = ground or C.PANEL
    goal = 0 if _luminance(ground) > 0.3 else 255
    parts = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    for _ in range(60):
        found = "#{:02x}{:02x}{:02x}".format(*parts)
        if contrast(found, mixed(found, ground, 0.12)) >= 4.5:
            return found
        parts = [round(part + (goal - part) * 0.06 + (1 if goal else -1)) for part in parts]
        parts = [min(255, max(0, part)) for part in parts]
    return "#{:02x}{:02x}{:02x}".format(*parts)


_COLOR = re.compile(r"""((?:bg)?color(?:=["']|:\s*))(#[0-9a-f]{6})""")


def recolored(html: str) -> str:
    """Formatted text that was made with the dark colors, in those of the theme in use."""
    return html if _theme == "dark" else _COLOR.sub(lambda m: m[1] + shown(m[2]), html)


def swapped(html: str) -> str:
    """Formatted text of the theme before the last `use`, in the colors of the one in use."""
    if _theme == "light":
        return recolored(html)
    back = {light: dark for dark, light in _LIGHT_CODE.items()}
    back |= {LIGHT[role]: value for role, value in reversed(DARK.items())}
    return _COLOR.sub(lambda m: m[1] + back.get(m[2], m[2]), html)


UI_FAMILY = "Inter"
MONO_FAMILY = "IBM Plex Mono"
UI_FALLBACK = ("Segoe UI Variable Text", "Segoe UI", "DejaVu Sans")
MONO_FALLBACK = ("Cascadia Mono", "Consolas", "DejaVu Sans Mono")
FONT_FILES = (
    "Inter-Regular.ttf",
    "Inter-SemiBold.ttf",
    "IBMPlexMono-Regular.ttf",
    "IBMPlexMono-SemiBold.ttf",
)


def load_fonts() -> tuple[str, str]:
    """Register the bundled fonts once; fall back to system fonts if a file is unusable."""
    from PySide6.QtGui import QFontDatabase

    families = set()
    for name in FONT_FILES:
        font_id = QFontDatabase.addApplicationFont(str(RESOURCES / "fonts" / name))
        if font_id < 0:
            logging.getLogger("flowcodr").warning("Font could not be loaded: %s", name)
            continue
        families.update(QFontDatabase.applicationFontFamilies(font_id))
    available = families | set(QFontDatabase.families())
    ui = next((f for f in (UI_FAMILY, *UI_FALLBACK) if f in available), UI_FAMILY)
    mono = next((f for f in (MONO_FAMILY, *MONO_FALLBACK) if f in available), MONO_FAMILY)
    return ui, mono


# of the code: the smallest, the usual and the largest
FONT_SIZES = (8, 11, 22)


def code_family(preferred: str | None = None) -> str:
    from PySide6.QtGui import QFontDatabase

    available = set(QFontDatabase.families())
    for family in (preferred, MONO_FAMILY, *MONO_FALLBACK):
        if family and family in available:
            return family
    return MONO_FAMILY


def _asset(name: str) -> str:
    folder = RESOURCES / "light" if _theme == "light" else RESOURCES
    return (folder / name).as_posix()


def glass(strength: int) -> str:
    """See-through white on dark, black on light."""
    side = 0 if _theme == "light" else 255
    return f"rgba({side}, {side}, {side}, {strength})"


def stylesheet(mono: str = MONO_FAMILY) -> str:
    m = f'"{mono}"'
    return f"""
QWidget {{ color: {C.TEXT}; selection-background-color: {C.SIGNAL_SOFT}; selection-color: {C.TEXT}; }}
QMainWindow, QDialog {{ background: {C.PANEL}; }}
QLabel {{ background: transparent; }}

QWidget#header {{ background: {C.BAR}; border-bottom: 1px solid {C.LINE}; }}
QWidget#rail {{ background: {C.BAR}; border-right: 1px solid {C.LINE}; }}
QWidget#sidebar {{ background: {C.PANEL}; }}
QWidget#floatingPanel {{ background: {C.PANEL}; border: 1px solid {C.LINE_STRONG}; }}
QWidget#fileBar {{ background: {C.CODE}; }}
QWidget#content {{ background: {C.CODE}; }}
QWidget#placeholder {{ background: {C.CODE}; }}
QLabel#swatchOld {{ background: {C.REMOVED}; border-radius: 2px; }}
QLabel#swatchNew {{ background: {C.ADDED}; border-radius: 2px; }}
QWidget#dock {{ background: {C.BAR}; border-top: 1px solid {C.LINE}; }}
QLabel#wordmark {{ font-size: 13pt; font-weight: 600; color: {C.TEXT}; }}
QLabel#version {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#patchName {{ font-family: {m}; font-size: 9.75pt; font-weight: 600; color: {C.TEXT}; }}
QLabel#warnNote {{ color: {C.AMBER}; }}
QLabel#patchLine {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; }}
QLabel#patchMeta {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#noteTitle {{ color: {C.DIM}; }}
QLabel#dim {{ color: {C.DIM}; }}
QLabel#warning {{ color: {C.AMBER}; }}
QLabel#faint {{ font-size: 9pt; color: {C.FAINT}; }}
QLabel#mono {{ font-family: {m}; }}
QLabel#section {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#count {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#fileTitle {{ font-family: {m}; font-size: 9.75pt; font-weight: 600; }}
QLabel#fileDir {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; }}
QLabel#kindBadge {{ font-size: 9pt; }}
QLabel#kindBadge[kind="Added"] {{ color: {C.ADDED}; }}
QLabel#kindBadge[kind="Deleted"] {{ color: {C.REMOVED}; }}
QLabel#kindBadge[kind="Modified"] {{ color: {C.SIGNAL}; }}
QLabel#kindBadge[kind="Renamed"], QLabel#kindBadge[kind="Copied"] {{ color: {C.AMBER}; }}
QLabel#removedCount {{ font-size: 9pt; color: {C.REMOVED}; }}
QLabel#addedCount {{ font-size: 9pt; color: {C.ADDED}; }}
QLabel#changeCount {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#paneTitle {{ font-size: 9pt; color: {C.DIM}; padding: 4px 8px; }}
QWidget#paneHeader {{ background: {C.CODE}; border-top: 1px solid {C.LINE}; border-bottom: 1px solid {C.LINE}; }}
QWidget#paneSide {{ background: transparent; }}
QLabel#diffNote {{ font-size: 9pt; color: {C.AMBER}; background: {C.CODE}; border-top: 1px solid {C.LINE}; padding: 5px 12px; }}

QFrame#status {{ border: 0; border-top: 1px solid {C.LINE}; background: {C.BAR}; }}
QFrame#status QLabel, QFrame#status QWidget {{ background: transparent; font-size: 9pt; }}
QLabel#statusTime {{ color: {C.DIM}; }}
QLabel#statusActivity {{ color: {C.DIM}; }}
QLabel#statusResult {{ color: {C.ADDED}; }}

QPushButton, QToolButton {{ background: transparent; color: {C.DIM}; border: 1px solid transparent; border-radius: 4px; padding: 3px 8px; min-height: 18px; font-size: 9pt; }}
QToolButton {{ padding: 3px 4px; }}
QToolButton[labelled="true"] {{ padding: 3px 2px 3px 6px; }}
QPushButton:hover, QToolButton:hover {{ background: {C.HOVER}; color: {C.TEXT}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {C.ROW}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {C.SIGNAL}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {C.LINE_STRONG}; background: transparent; }}
QToolButton:checked {{ background: {C.SIGNAL_SOFT}; color: {C.SIGNAL}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#stepNext {{ color: {C.SIGNAL}; }}
QToolButton#stepNext:disabled {{ color: {C.LINE_STRONG}; }}
QPushButton#updates {{ padding: 1px 6px; min-height: 16px; }}
QPushButton#updates[state="behind"], QPushButton#updates[state="diverged"] {{ color: {C.AMBER}; background: {C.AMBER_SOFT}; font-weight: 600; }}
QPushButton#updates[state="behind"]:hover, QPushButton#updates[state="diverged"]:hover {{ background: {C.AMBER_SOFT_OVER}; }}
QPushButton#primary {{ background: {C.SIGNAL}; color: {C.ON_SIGNAL}; font-weight: 600; padding: 4px 16px; min-height: 20px; border: 1px solid {C.SIGNAL}; }}
QPushButton#primary:hover {{ background: {C.SIGNAL_OVER}; border-color: {C.SIGNAL_OVER}; }}
QPushButton#primary:pressed {{ background: {C.SIGNAL_DOWN}; border-color: {C.SIGNAL_DOWN}; }}
QPushButton#primary:focus {{ border-color: {C.TEXT}; }}
QPushButton#primary:disabled {{ background: {C.BLOCKED}; color: {C.ON_BLOCKED}; border-color: {C.BLOCKED}; }}
QPushButton#primary[state="working"]:disabled {{ color: {C.SIGNAL}; }}
QPushButton#primary[state="stops"] {{ color: {C.TEXT}; background: {C.HOVER}; }}
QPushButton#primary[state="stops"]:hover {{ background: {C.ROW}; }}
QPushButton#primary[state="applied"]:disabled, QPushButton#primary[state="done"]:disabled {{ color: {C.ADDED}; }}
QPushButton#primary[joined="true"] {{ border-top-right-radius: 0; border-bottom-right-radius: 0; }}
QToolButton#options {{ background: {C.RAISED}; border: 1px solid {C.RAISED}; border-left: 1px solid {C.BAR}; border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 4px 4px; min-height: 20px; }}
QToolButton#options:hover {{ background: {C.HOVER}; }}
QPushButton#patchAll {{ color: {C.ON_YELLOW}; background: {C.YELLOW}; border-color: {C.YELLOW}; font-weight: 600; padding: 3px 12px; }}
QPushButton#patchAll:hover {{ background: {C.YELLOW_OVER}; border-color: {C.YELLOW_OVER}; }}
QPushButton#patchAll:focus {{ border-color: {C.TEXT}; }}
QPushButton#patchAll:disabled {{ color: {C.ON_BLOCKED}; background: {C.BLOCKED}; border-color: {C.BLOCKED}; }}
QPushButton#batch, QPushButton#once {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; font-weight: 600; padding: 3px 12px; }}
QPushButton#batch:hover, QPushButton#once:hover {{ background: {C.SIGNAL_SOFT_OVER}; }}
QPushButton#batch:disabled, QPushButton#once:disabled {{ color: {C.ON_BLOCKED}; background: {C.BLOCKED}; }}
QPushButton#finish[ready="true"] {{ color: {C.ON_SIGNAL}; background: {C.ADDED}; border-color: {C.ADDED}; font-weight: 600; padding: 4px 16px; min-height: 20px; }}
QPushButton#finish[ready="true"]:hover {{ background: {C.ADDED_OVER}; border-color: {C.ADDED_OVER}; }}

QLineEdit, QComboBox, QSpinBox, QFontComboBox {{ background: transparent; color: {C.TEXT}; border: 0; border-bottom: 1px solid {C.OUTLINE}; border-radius: 0; padding: 3px 2px; min-height: 20px; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{ border-bottom-color: {C.DIM}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-bottom-color: {C.SIGNAL}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {C.FAINT}; border-bottom-color: {C.LINE}; }}
QLineEdit:read-only {{ color: {C.DIM}; border-bottom-color: {C.LINE}; }}
QLineEdit#path {{ font-family: {m}; font-size: 9pt; }}
QLineEdit#search {{ padding: 0 2px; min-height: 24px; }}
QLineEdit[missing="true"] {{ border-bottom-color: {C.REMOVED}; }}
QLineEdit QToolButton {{ background: transparent; border: 0; padding: 0; min-height: 0; }}
QComboBox {{ combobox-popup: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: {C.LINE_STRONG}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ height: 4px; background: {C.SIGNAL}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; background: {C.TEXT}; border-radius: 7px; }}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ background: {C.SIGNAL}; }}
QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {{ background: {C.OUTLINE}; }}
QComboBox::drop-down {{ border: 0; width: 20px; }}
QComboBox::down-arrow {{ image: url("{_asset("chevron.svg")}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; selection-background-color: {C.SIGNAL_SOFT}; selection-color: {C.SIGNAL}; outline: 0; padding: 4px; }}
QComboBox#repos QAbstractItemView {{ padding: 0; }}
QComboBox#repos {{ background: {C.RAISED}; border: 1px solid {C.RAISED}; border-radius: 4px; padding: 0 6px; min-height: 42px; }}
QComboBox#repos:hover {{ background: {C.HOVER}; border-color: {C.HOVER}; }}
QComboBox#repos:focus {{ border-color: {C.SIGNAL}; }}
QComboBox#repos[attention="true"] {{ border-color: {C.AMBER}; }}
QComboBox#encoding {{ border-bottom-color: transparent; color: {C.DIM}; font-size: 9pt; }}
QComboBox#encoding:hover {{ color: {C.TEXT}; }}
QSpinBox#stepperBox {{ padding: 3px 2px; }}

QTreeWidget, QListWidget {{ background: {C.CODE}; border: 1px solid {C.LINE}; border-radius: 0; outline: 0; }}
QTreeWidget#files {{ background: {C.PANEL}; border: 0; }}
QTreeWidget#history {{ border: 0; }}
QListWidget#historyFiles {{ background: {C.PANEL}; border: 0; }}
QTreeWidget::item, QListWidget::item {{ border: 0; padding: 4px; }}
QTreeWidget::item:selected, QListWidget::item:selected {{ border: 0; padding: 4px; background: {C.SIGNAL_SOFT}; color: {C.SIGNAL}; }}
QTreeWidget::item:hover:!selected, QListWidget::item:hover:!selected {{ border: 0; padding: 4px; background: {C.ROW}; }}
QListWidget#categories {{ background: {C.PANEL}; border: 0; border-right: 1px solid {C.LINE}; padding: 8px 0; }}
QListWidget#categories::item {{ padding: 7px 12px; }}
QHeaderView::section {{ background: {C.CODE}; color: {C.DIM}; border: 0; border-bottom: 1px solid {C.LINE}; padding: 6px; font-size: 9pt; }}

QPlainTextEdit, QTextEdit {{ background: {C.CODE}; color: {C.TEXT}; border: 0; selection-background-color: {C.SELECTION}; }}
QTextBrowser#formatted {{ font-family: "{UI_FAMILY}"; }}
QPlainTextEdit#source, QPlainTextEdit#log {{ font-family: {m}; }}
QPlainTextEdit#log {{ padding: 8px 12px; }}
QPlainTextEdit#feed {{ background: {C.PANEL}; }}
QLabel#commitText {{ font-family: {m}; background: {C.PANEL}; border-radius: 4px; padding: 10px 12px; }}
QPlainTextEdit#commitEditor {{ font-family: {m}; background: {C.PANEL}; border: 1px solid {C.PANEL}; border-radius: 4px; padding: 6px 8px; }}
QPlainTextEdit#commitEditor:focus {{ border-color: {C.SIGNAL}; }}
QPlainTextEdit#commitEditor[readOnly="true"] {{ color: {C.DIM}; }}
QWidget#commitPage, QWidget#sourcePage {{ background: {C.CODE}; }}
QWidget#editBar {{ background: {C.AMBER_SOFT}; }}
QLabel#commitFiles {{ background: transparent; color: {C.TEXT}; }}
QLabel#commitProblem {{ border-radius: 4px; padding: 8px 10px; color: {C.AMBER}; background: {C.AMBER_SOFT}; }}
QLabel#commitProblem[tone="error"] {{ color: {C.REMOVED}; background: {C.REMOVED_SOFT}; }}

QTabWidget#pages {{ background: {C.CODE}; }}
QTabWidget::pane {{ border: 0; border-top: 1px solid {C.LINE}; background: {C.CODE}; top: -1px; }}
QTabWidget::tab-bar {{ left: 4px; }}
QTabBar {{ qproperty-drawBase: 0; background: transparent; }}
QTabBar::tab {{ background: transparent; color: {C.DIM}; font-size: 9pt; padding: 8px 12px 8px 10px; border: 0; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {C.TEXT}; border-bottom-color: {C.SIGNAL}; }}
QTabBar::tab:hover:!selected {{ color: {C.TEXT}; }}
QTabBar::tear {{ width: 0; border: 0; image: none; }}
QTabBar::tab:disabled {{ color: {C.LINE_STRONG}; }}
QTabBar#patches::tab {{ font-size: 9pt; padding: 9px 6px 9px 10px; min-width: 60px; max-width: 240px; }}
QTabBar#patches::tab:selected {{ background: {C.PANEL}; }}
QTabBar#patches::tab:hover:!selected {{ background: {C.ROW}; }}
QTabBar#patches::close-button {{ image: url("{_asset("close.svg")}"); subcontrol-position: right; width: 12px; height: 12px; margin: 0 2px 0 4px; }}
QTabBar#patches::close-button:hover {{ background: {C.HOVER}; border-radius: 3px; }}
QTabBar#patches QToolButton {{ background: {C.BAR}; padding: 0 2px; }}

QSplitter::handle {{ background: {C.LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:hover {{ background: {C.SIGNAL_LINE}; }}
QSplitter#gap::handle {{ background: transparent; margin: 4px 0; }}
QSplitter#gap::handle:hover {{ background: {C.SIGNAL_LINE}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {C.LINE_STRONG}; min-height: 30px; border-radius: 3px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {C.LINE_STRONG}; min-width: 40px; border-radius: 3px; margin: 2px; }}
QScrollBar::handle:hover {{ background: {C.OUTLINE}; }}
QScrollBar::handle:pressed {{ background: {C.SIGNAL_LINE}; }}
QScrollBar#changeOverview:vertical {{ width: 22px; background: {C.CODE}; border-left: 1px solid {C.LINE}; }}
QScrollBar#changeOverview::handle:vertical {{ background: {glass(20)}; border: 0; border-radius: 0; min-height: 30px; margin: 0; }}
QScrollBar#changeOverview::handle:vertical:hover {{ background: {glass(40)}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator, QTreeWidget#repoChoices::indicator {{ width: 14px; height: 14px; border: 1px solid {C.OUTLINE}; border-radius: 8px; background: transparent; }}
QCheckBox::indicator:hover {{ border-color: {C.SIGNAL}; }}
QCheckBox::indicator:checked, QTreeWidget#repoChoices::indicator:checked {{ background: {C.SIGNAL}; border-color: {C.SIGNAL}; image: url("{_asset("check.svg")}"); }}
QCheckBox::indicator:disabled {{ border-color: {C.LINE_STRONG}; }}
QCheckBox::indicator:checked:disabled {{ background: {C.LINE_STRONG}; }}
QCheckBox:disabled {{ color: {C.FAINT}; }}
QCheckBox:focus {{ color: {C.SIGNAL}; }}
QCheckBox#ack[ready="true"] {{ color: {C.SIGNAL}; }}

QMenu {{ background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; padding: 5px; }}
QMenu::item {{ background: transparent; padding: 6px 28px 6px 10px; border-radius: 4px; }}
QMenu::item:selected {{ background: {C.SIGNAL_SOFT}; color: {C.SIGNAL}; }}
QMenu::item:disabled {{ color: {C.FAINT}; }}
QMenu::separator {{ height: 1px; background: {C.LINE_STRONG}; margin: 5px 4px; }}
QMenu::icon {{ padding-left: 8px; }}
QToolTip {{ background: {C.TIP}; color: {C.ON_TIP}; border: 1px solid {C.TIP_LINE}; padding: 4px 6px; }}

QScrollArea {{ border: 0; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QFrame#popup {{ background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; border-radius: 6px; }}
QFrame#popup QLabel {{ background: transparent; }}
QWidget#popupHead {{ background: {C.RAISED}; border-top-left-radius: 5px; border-top-right-radius: 5px; border-bottom: 1px solid {C.LINE_STRONG}; }}
QLabel#popupTitle {{ font-family: {m}; font-size: 9.75pt; color: {C.TEXT}; }}
QLabel#hoverDoc {{ color: {C.DIM}; }}
QLabel#hoverPlace {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; }}
QLabel#hoverWas {{ font-family: {m}; font-size: 9pt; color: {C.REMOVED}; }}
QWidget#inspectorHead {{ background: {C.PANEL}; border-bottom: 1px solid {C.LINE}; }}
QWidget#inspectorFoot {{ background: {C.PANEL}; border-top: 1px solid {C.LINE}; }}
QToolButton#closePage {{ padding: 1px; margin-right: 4px; border-radius: 3px; min-height: 0; }}
QListWidget#places {{ border: 0; border-right: 1px solid {C.LINE}; background: {C.PANEL}; }}
QListWidget#places::item {{ padding: 0; }}
QListWidget#calls {{ border: 0; border-bottom: 1px solid {C.LINE}; background: {C.CODE}; padding: 4px 0; }}
QListWidget#calls::item {{ padding: 0; }}
QListWidget#buildRepos {{ border: 0; background: {C.PANEL}; }}
QListWidget#buildRepos::item {{ padding: 0; }}
QListView#commits {{ border: 0; background: {C.CODE}; outline: 0; }}
QLabel#commitSubject {{ font-size: 12pt; font-weight: 600; }}
QLabel#commitAuthor {{ font-size: 10pt; font-weight: 600; }}
QLabel#commitBody {{ color: {C.TEXT}; }}
QPushButton#popupRow {{ text-align: left; padding: 5px 6px; border-radius: 4px; }}
QPushButton#commitId {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; background: {C.RAISED}; border: 1px solid {C.RAISED}; border-radius: 4px; padding: 1px 8px; min-height: 18px; }}
QPushButton#commitId:hover {{ color: {C.TEXT}; background: {C.HOVER}; }}
QPushButton#commitId:focus {{ border-color: {C.SIGNAL}; }}
QLabel#commitTags, QLabel#commitState {{ font-size: 9pt; border-radius: 4px; padding: 2px 8px; }}
QLabel#commitTags {{ font-family: {m}; color: {C.AMBER}; background: {C.AMBER_SOFT}; }}
QLabel#commitState[tone="signal"] {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; }}
QLabel#commitState[tone="warn"] {{ color: {C.AMBER}; background: {C.AMBER_SOFT}; }}
QLabel#repoProblem {{ color: {C.AMBER}; background: {C.AMBER_SOFT}; padding: 8px 14px; }}
QComboBox#people {{ border-bottom-color: transparent; color: {C.DIM}; font-size: 9pt; }}
QComboBox#people:hover {{ color: {C.TEXT}; }}
QComboBox#format {{ background: {C.HOVER}; border: 1px solid {C.HOVER}; border-radius: 4px; padding: 0 4px 0 8px; min-height: 24px; font-size: 9pt; }}
QComboBox#format:hover {{ border-color: {C.OUTLINE}; }}
QComboBox#format:focus {{ border-color: {C.SIGNAL}; }}
QListWidget#entries {{ border: 1px solid {C.LINE}; background: {C.PANEL}; outline: 0; }}
QListWidget#entries::item {{ padding: 0; }}
QListWidget#findings {{ border: 0; background: {C.RAISED}; outline: 0; }}
QListWidget#findings::item {{ padding-left: 10px; border-bottom: 1px solid {C.LINE}; }}
QListWidget#findings::item:hover {{ background: {C.HOVER}; }}
QPushButton#fold {{ background: transparent; border: 0; border-bottom: 1px solid {C.LINE}; border-radius: 0; color: {C.DIM}; font-size: 9pt; text-align: left; padding: 6px 0; }}
QPushButton#fold:hover {{ color: {C.TEXT}; }}
QPlainTextEdit#pattern {{ background: transparent; border: 0; border-bottom: 1px solid {C.OUTLINE}; border-radius: 0; padding: 0; }}
QPlainTextEdit#pattern:hover {{ border-bottom-color: {C.DIM}; }}
QPlainTextEdit#pattern:focus {{ border-bottom-color: {C.SIGNAL}; }}
QPlainTextEdit#words {{ background: transparent; border: 1px solid {C.LINE_STRONG}; border-radius: 4px; padding: 4px; }}
QListWidget#modes {{ border: 0; background: {C.RAISED}; outline: 0; }}
QListWidget#modes::item {{ padding: 0; }}
QFrame#modePopup {{ background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; }}
QScrollArea#settingsScroll, QScrollArea#settingsScroll > QWidget > QWidget {{ background: transparent; }}
QScrollArea#setupPage, QWidget#setupBody {{ background: {C.CODE}; }}
QTreeWidget#settings {{ border: 0; border-top: 1px solid {C.LINE}; padding: 4px 8px; }}
QTreeWidget#settings::item, QTreeWidget#settings::item:selected, QTreeWidget#settings::item:hover:!selected {{ padding: 5px 4px; }}
QTreeWidget#settings::item:selected {{ background: {C.ROW}; }}
QLineEdit#cell, QComboBox#cell {{ background: {C.RAISED}; border: 1px solid {C.SIGNAL}; border-radius: 0; padding: 0 4px; min-height: 0; }}
QLabel#problemText {{ background: {C.CODE}; border-top: 1px solid {C.LINE}; border-bottom: 1px solid {C.LINE}; padding: 8px 12px; }}
QToolButton#chip, QToolButton#chipWarn {{ font-size: 9pt; color: {C.DIM}; border-radius: 4px; padding: 1px 8px 1px 6px; min-height: 18px; }}
QToolButton#chip:hover, QToolButton#chipWarn:hover {{ color: {C.TEXT}; background: {C.HOVER}; }}
QToolButton#chip:checked {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; }}
QToolButton#chipWarn {{ color: {C.AMBER}; }}
QToolButton#chipWarn:checked {{ background: {C.AMBER_SOFT}; }}
QFrame#remarkRow {{ background: transparent; border: 0; border-bottom: 1px solid {C.LINE}; }}
QFrame#remarkRow:hover {{ background: {C.HOVER}; }}
QToolButton#tool {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 0; }}
QToolButton#tool:hover {{ background: {C.HOVER}; }}
QToolButton#tool:focus {{ border-color: {C.SIGNAL}; }}
QToolButton#tool:pressed, QToolButton#tool:checked {{ background: {C.SIGNAL_SOFT}; }}
QToolButton#statusAction {{ color: {C.SIGNAL}; padding: 0 5px 0 5px; min-height: 17px; max-height: 17px; }}
QToolButton#statusAction:hover {{ background: {C.HOVER}; }}
QFrame#todoCard {{ background: {C.AMBER_SOFT}; border: 0; border-radius: 4px; }}
QFrame#todoCard QLabel {{ background: transparent; }}

QFrame#card {{ background: transparent; border: 0; border-bottom: 1px solid {C.LINE}; }}
QFrame#card QLabel#commitText {{ background: {C.PANEL}; }}
QFrame#rule {{ background: {C.LINE}; max-height: 1px; min-height: 1px; border: 0; }}
QLabel#cardTitle {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#bigTitle {{ font-size: 13pt; font-weight: 600; }}
QLabel#pageTitle {{ font-size: 13pt; font-weight: 600; }}
QWidget#batchPage, QWidget#batchBody {{ background: {C.CODE}; }}
QWidget#foundBar {{ background: {C.SIGNAL_SOFT}; }}
QLabel#foundText {{ font-weight: 600; }}
QLabel#batchTitle {{ font-size: 15pt; font-weight: 600; }}
QLabel#batchCount, QLabel#batchTime {{ font-size: 9pt; color: {C.DIM}; }}
QWidget#batchRow {{ border-bottom: 1px solid {C.LINE}; }}
QWidget#batchRow[reachable="true"]:hover {{ background: {C.ROW}; }}
QLabel#batchLine {{ font-size: 9pt; color: {C.DIM}; }}
QLabel#batchLine[state="failed"] {{ color: {C.REMOVED}; }}
QLabel#batchLine[state="skipped"], QLabel#batchLine[state="todo"] {{ color: {C.AMBER}; }}
QPushButton#batchShow {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; font-weight: 600; padding: 3px 12px; }}
QPushButton#batchShow:hover {{ background: {C.SIGNAL_SOFT_OVER}; }}
QPushButton#batchShow[state="failed"] {{ color: {C.REMOVED}; background: {C.REMOVED_SOFT}; }}
QPushButton#batchShow[state="failed"]:hover {{ background: {C.REMOVED_STRONG}; color: {C.TEXT}; }}
QWidget#hotkeyRow {{ background: transparent; border-radius: 4px; }}
QWidget#hotkeyRow:hover {{ background: {C.ROW}; }}
QPushButton#keyField {{ font-family: {m}; font-size: 9pt; color: {C.TEXT}; background: transparent; border: 1px solid transparent; text-align: right; padding: 4px 8px; }}
QPushButton#keyField[empty="true"] {{ color: {C.FAINT}; }}
QPushButton#keyField:hover {{ background: {C.HOVER}; }}
QPushButton#keyField:focus {{ border-color: {C.OUTLINE}; }}
QPushButton#keyField:checked {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; border-color: {C.SIGNAL}; }}
QLabel#link {{ color: {C.SIGNAL}; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}
QDialogButtonBox QPushButton:default {{ background: {C.SIGNAL}; color: {C.ON_SIGNAL}; border-color: {C.SIGNAL}; font-weight: 600; }}
"""


class SyntaxStyle(Style):
    """Code colors tuned to stay readable on the red and green diff backgrounds."""

    name = "flowcodr"
    background_color = C.CODE
    styles = {
        Token: C.TEXT,
        Comment: "italic #a3a3a8",
        Comment.Preproc: "#ff8f6b",
        Comment.PreprocFile: "#ffd166",
        Comment.Special: "italic #b9b9be",
        Keyword: "#c792ea",
        Keyword.Constant: "#ff8f6b",
        Keyword.Type: "#c792ea",
        Keyword.Namespace: "#c792ea",
        Operator: "#c9c9ce",
        Operator.Word: "#c792ea",
        Punctuation: "#c9c9ce",
        Name: C.TEXT,
        Name.Builtin: "#3fdcf5",
        Name.Builtin.Pseudo: "#ff8f6b",
        Name.Function: "#3fdcf5",
        Name.Function.Magic: "#3fdcf5",
        Name.Class: "#8fc7ff",
        Name.Namespace: "#8fc7ff",
        Name.Decorator: "#8fc7ff",
        Name.Exception: "#ff8f6b",
        Name.Constant: "#ff8f6b",
        Name.Label: "#8fc7ff",
        Name.Tag: "#c792ea",
        Name.Attribute: "#3fdcf5",
        Name.Variable.Magic: "#ff8f6b",
        String: "#ffd166",
        String.Escape: "#ff8f6b",
        String.Interpol: "#ff8f6b",
        String.Doc: "italic #b9b9be",
        Number: "#ff8f6b",
        Generic.Heading: "bold #3fdcf5",
        Generic.Subheading: "bold #8fc7ff",
        Generic.Inserted: C.ADDED,
        Generic.Deleted: C.REMOVED,
        Generic.Emph: "italic",
        Generic.Strong: "bold",
        Error: C.REMOVED,
    }
