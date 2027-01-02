"""All hotkeys in one place: what they are for, their defaults and what the user chose."""

from __future__ import annotations

from dataclasses import dataclass

from .keyboard import Keyboard

# places where the same keys may mean something else, because only one of them has the focus
WINDOW, EDITOR, INSPECTOR, READING = "window", "editor", "inspector", "reading"


@dataclass(frozen=True)
class Action:
    name: str
    icon: str
    text: str
    # a place of the keyboard in brackets stands for the key that is there, see keyboard.py
    keys: str
    where: str = WINDOW
    # for the ten keys with a number
    numbered: bool = False


GROUPS = (
    (
        "Navigation",
        (
            Action("file_below", "chevrons-down", "File below", "Down", READING),
            Action("file_above", "chevrons-up", "File above", "Up", READING),
            Action("look_on", "arrow-right", "Next screen of changes", "Right", READING),
            Action("look_back", "arrow-left", "Previous screen of changes", "Left", READING),
            Action("prev_change", "chevron-up", "Previous change", "F5"),
            Action("next_change", "chevron-down", "Next change", "F6"),
            Action("prev_file", "chevrons-up", "Previous file", "F7"),
            Action("next_file", "chevrons-down", "Next file", "F8"),
            Action("prev_patch", "chevron-left", "Previous patch", "F1"),
            Action("next_patch", "chevron-right", "Next patch", "F2"),
            Action("patch_number", "layers", "Patch 1 to 9", "Ctrl", numbered=True),
            Action("page_number", "columns", "Page 1 to 9", "Alt", numbered=True),
        ),
    ),
    (
        "Review",
        (
            Action("mark", "check-circle", "Mark file reviewed", "Ctrl+Space"),
            Action("remark", "comment-plus", "Annotate", "Ctrl+[MARK]"),
            Action("next_finding", "flag", "Next finding", "F9"),
            Action("save_remark", "check", "Save annotation", "Ctrl+Return", EDITOR),
            Action("copy_remarks", "comments", "Copy annotations", "Ctrl+Shift+C"),
            Action("find", "search", "Find", "Ctrl+F"),
            Action("find_all", "files", "Find in all files", "Ctrl+Shift+F"),
            Action("goto_file", "filter", "Find file or repository", "Ctrl+G"),
            Action("confirm", "check", "Confirm review", "Alt+R"),
        ),
    ),
    (
        "Apply",
        (
            Action("through", "upload", "Apply, commit and push", "F4"),
            Action("apply_all", "bolt", "Patch or pull all", "F3"),
            Action("apply", "bolt", "Next step", "Ctrl+Return"),
            Action("undo", "undo", "Undo apply", "Ctrl+Shift+Z"),
            Action("finish", "power", "Close patch or window", "Ctrl+Q"),
        ),
    ),
    (
        "Views",
        (
            Action("repositories", "repo", "Repositories", "Alt+[A]"),
            Action("patches", "patch", "Patches", "Alt+[Q]"),
            Action("builds", "hammer", "Builds", "Alt+[W]"),
            Action("history", "history", "History", "Alt+[E]"),
            Action("favorite", "star", "Favorite", "Alt+F"),
            Action("panel", "panel-left", "Side panel", "Ctrl+B"),
            Action("settings", "gears", "Settings", "Ctrl+,"),
        ),
    ),
    (
        "Build",
        (
            Action("build", "play", "Build or test", "Ctrl+Shift+B"),
            Action("rebuild", "refresh", "Rebuild", "Ctrl+Shift+R"),
            Action("stop_build", "stop", "Stop build", "Ctrl+Shift+X"),
            Action("try", "play", "Try patch or start program", "F10"),
            Action("agent", "robot", "Copy a problem for Claude", "Ctrl+Shift+A"),
        ),
    ),
    (
        "File",
        (
            Action("raw_text", "markdown", "Raw text", "Ctrl+R"),
            Action("cleanup_file", "comment-off", "Remove new comments in file", "Ctrl+D"),
            Action("cleanup", "comment-off", "Remove new comments in all files", "Ctrl+Shift+D"),
            Action("edit_result", "edit", "Edit the result", "Ctrl+F2"),
            Action("save_edit", "save", "Save the edit", "Ctrl+S"),
            Action("editor", "code", "Open in editor", "Ctrl+E"),
            Action("reveal", "folder-search", "Open folder", "Ctrl+Shift+E"),
            Action("whitespace", "pilcrow", "Show spaces and tabs", "Alt+S"),
        ),
    ),
    (
        "Code",
        (
            Action("declaration", "declaration", "Declaration", "F12"),
            Action("references", "references", "References", "Shift+F12"),
            Action("declaration_other", "declaration", "Declaration in other tab", "Ctrl+F12"),
            Action("references_other", "references", "References in other tab", "Ctrl+Shift+F12"),
            Action("inspector", "inspect", "Compare or inspector", "Ctrl+T"),
            Action("back", "arrow-left", "Back in inspector", "Alt+Left", INSPECTOR),
            Action("forward", "arrow-right", "Forward in inspector", "Alt+Right", INSPECTOR),
        ),
    ),
    (
        "Other",
        (
            Action("prev_step", "arrow-left", "Previous change in all files", "Ctrl+F7"),
            Action("next_step", "arrow-right", "Next change in all files", "Ctrl+F8"),
            Action("check", "shield-check", "Check again", "Ctrl+F5"),
            Action("scan", "scan", "Scan all repositories", "Ctrl+F6"),
            Action("copy_commit", "commit", "Copy commit message", "Ctrl+Shift+G"),
            Action("open", "folder-open", "Open patches", "Ctrl+O"),
            Action("open_folder", "folder", "Open patch folder", "Ctrl+Shift+O"),
            Action("save_copy", "save", "Save patch copy", "Ctrl+Shift+S"),
            Action("close_tab", "x", "Close patch or inspector", "Ctrl+W"),
        ),
    ),
)
ACTIONS = {action.name: action for _, actions in GROUPS for action in actions}
MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
# text fields need these themselves
TEXT_KEYS = frozenset(
    ("Ctrl+A", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+Y", "Ctrl+Left", "Ctrl+Right")
)


def default_keys(action: Action, keyboard: Keyboard) -> str:
    """The keys of an action on this keyboard."""
    head, _, place = action.keys.partition("[")
    if not place:
        return action.keys
    place = place.rstrip("]")
    if place == "MARK":
        # beside the left Shift, else above Tab, both close to Ctrl
        key = next((k for k in (keyboard.at("ISO"), keyboard.at("TICK")) if _plain(k)), "M")
    else:
        key = keyboard.at(place)
        if not _plain(key):
            key = place
    return head + key


def _plain(key: str) -> bool:
    return len(key) == 1 and key.isascii() and key.isprintable() and key != " "


class Hotkeys(dict):
    """The keys of every action by its name. They change while the program runs, so ask for
    them when they are needed."""

    def __init__(self):
        super().__init__()
        self.keyboard = Keyboard()
        self.chosen: dict[str, str] = {}
        self.use()

    def use(self, chosen=None, keyboard: Keyboard | None = None) -> bool:
        """Take over what the user chose, or another keyboard. Tells whether a key changed."""
        if keyboard is not None:
            self.keyboard = keyboard
        if chosen is not None:
            self.chosen = {
                name: keys
                for name, keys in (chosen.items() if isinstance(chosen, dict) else ())
                if name in ACTIONS and isinstance(keys, str) and len(keys) < 60
            }
        before = dict(self)
        self.update(self.worked_out(self.chosen))
        return before != self

    def worked_out(self, chosen: dict[str, str]) -> dict[str, str]:
        found = {
            name: chosen.get(name, default_keys(action, self.keyboard))
            for name, action in ACTIONS.items()
        }
        # a default gives way to a choice, also after the keyboard changed
        taken = {(ACTIONS[name].where, keys) for name, keys in chosen.items() if name in ACTIONS}
        for name in ACTIONS.keys() - chosen.keys():
            if (ACTIONS[name].where, found[name]) in taken:
                found[name] = ""
        return found


KEYS = Hotkeys()


def shown_keys(keys: str, numbered: bool = False) -> str:
    """The keys as they are printed on the keyboard."""
    if numbered:
        return f"{keys}+1…9" if keys else ""
    return keys.replace("Return", "Enter")


def key_name(name: str) -> str:
    return shown_keys(KEYS[name], ACTIONS[name].numbered)


def named(text: str, name: str) -> str:
    """The text of a tooltip, with the keys of the action behind it."""
    keys = key_name(name)
    return f"{text} ({keys})" if keys else text


def in_menu(text: str, name: str) -> str:
    keys = key_name(name)
    return f"{text}\t{keys}" if keys else text


def page_tip(text: str, number: int) -> str:
    keys = KEYS["page_number"]
    return f"{text} ({keys}+{number})" if keys and number < 10 else text


def sequences(name: str, number: int = 0) -> list[str]:
    """Every way to press the keys of an action."""
    keys = KEYS[name]
    if not keys:
        return []
    if number:
        found = [f"{keys}+{number}"]
        # French keyboards write the numbers with Shift
        written = KEYS.keyboard.at(str(number))
        if _plain(written) and not written.isalnum():
            found.append(f"{keys}+{written}")
        return found
    if keys.endswith("Return"):
        # the key pad has an Enter key too
        return [keys, keys.removesuffix("Return") + "Enter"]
    return [keys]


def problem_of(keys: str, action: Action) -> str:
    """Why keys cannot be used for an action, in a few words."""
    *modifiers, key = keys.split("+") if not keys.endswith("++") else [*keys[:-2].split("+"), "+"]
    if action.numbered:
        return ""
    if action.where == READING:
        return ""
    if keys in TEXT_KEYS:
        return "Needed in text fields"
    function = key[:1] == "F" and key[1:].isdigit()
    if not function and not {"Ctrl", "Alt", "Meta"} & set(modifiers):
        return "Needs Ctrl or Alt"
    return ""


def users_of(keys: str, action: Action, all_keys: dict[str, str]) -> list[str]:
    """The other actions that have these keys at the same place."""
    if not keys:
        return []

    def taken(other: Action, value: str) -> bool:
        if other.where != action.where or not value:
            return False
        if other.numbered == action.numbered:
            return value == keys
        single, prefix = (keys, value) if other.numbered else (value, keys)
        head, _, key = single.rpartition("+")
        return head == prefix and key.isdigit() and key != "0"

    return [n for n, v in all_keys.items() if n != action.name and taken(ACTIONS[n], v)]
