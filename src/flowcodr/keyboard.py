"""Which keyboard is in use, so the hotkeys sit where the hand expects them."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass, field

# places on the keyboard, named after the American one, with their scan codes
PLACES = {
    **{letter: 0x10 + i for i, letter in enumerate("QWERTY")},
    **{str(n): 0x01 + n for n in range(1, 10)},
    "A": 0x1E,
    "Z": 0x2C,
    # left of 1
    "TICK": 0x29,
    # between Shift and Z, only on keyboards with the tall Enter key
    "ISO": 0x56,
}
_BACKSLASH = 0x2B
_ISO_LANGUAGES = "bg cs da de el es et fi fr hr hu is it lt lv nb nl nn no pl pt ro sk sl sv tr"
_AZERTY = {
    "Q": "A",
    "A": "Q",
    "W": "Z",
    "Z": "W",
    **dict(zip("123456789", "&É\"'(-È_Ç", strict=True)),
}
_QWERTZ = {"Y": "Z", "Z": "Y"}


@dataclass(frozen=True)
class Keyboard:
    name: str = "English"
    # what the key at a place writes, when it is not what the American one writes
    keys: dict[str, str] = field(default_factory=dict)

    def at(self, place: str) -> str:
        """The key at a place of PLACES, or nothing if this keyboard has none there."""
        return self.keys.get(place, {"TICK": "`", "ISO": ""}.get(place, place))

    @property
    def order(self) -> str:
        """QWERTY, QWERTZ or AZERTY."""
        return "".join(self.at(letter) for letter in "QWERTY")

    @property
    def title(self) -> str:
        return f"{self.name} {self.order}".strip() if self.order.isalpha() else self.name


def of_language(tag: str, name: str = "") -> Keyboard:
    """A guess from the language, for systems that do not tell more."""
    language = tag.replace("-", "_").split("_")[0].casefold()
    keys = {"ISO": "<"} if language in _ISO_LANGUAGES.split() else {}
    if tag.replace("-", "_").casefold() == "en_gb":
        keys = {"ISO": "\\"}
    if language in ("de", "cs", "hu", "sk", "sl", "hr"):
        keys |= _QWERTZ
    elif language == "fr":
        keys |= _AZERTY
    return Keyboard(name or "English", keys)


def _of_windows() -> Keyboard:
    import ctypes

    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    user.GetKeyboardLayout.restype = ctypes.c_void_p
    user.MapVirtualKeyExW.argtypes = (ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
    layout = user.GetKeyboardLayout(0)

    def writes(code: int) -> str:
        key = user.MapVirtualKeyExW(code, 3, layout)
        char = user.MapVirtualKeyExW(key, 2, layout) if key else 0
        # the top bit marks a key that waits for the next letter
        return "" if char & 0x80000000 else chr(char & 0xFFFF).strip("\0 ").upper()

    keys = {place: writes(code) for place, code in PLACES.items()}
    if not keys["Q"]:
        return Keyboard()
    if keys["ISO"] == writes(_BACKSLASH):
        # American keyboards do not have the key, and Windows names the other one again
        keys["ISO"] = ""
    name = ctypes.create_unicode_buffer(80)
    kernel.GetLocaleInfoW((layout or 0) & 0xFFFF, 0x1001, name, len(name))
    return Keyboard(name.value or "Keyboard", keys)


def detect() -> Keyboard:
    try:
        if sys.platform == "win32":
            return _of_windows()
        from PySide6.QtCore import QLocale
        from PySide6.QtGui import QGuiApplication

        method = QGuiApplication.inputMethod()
        locale = method.locale() if method is not None else QLocale.system()
        if locale.language() == QLocale.Language.C:
            return Keyboard()
        return of_language(locale.name(), QLocale.languageToString(locale.language()))
    except (AttributeError, OSError, ValueError) as exc:
        logging.getLogger("flowcodr").info("Keyboard: %s", exc)
        return Keyboard()
