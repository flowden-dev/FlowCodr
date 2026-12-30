"""All hotkeys in one place, and how the shortcut window lists them."""

from __future__ import annotations

KEYS = {
    # patches
    "prev_patch": "F1",
    "next_patch": "F2",
    "apply_all": "F3",
    "through": "F4",
    # changes and files of the patch in front
    "prev_change": "F5",
    "next_change": "F6",
    "prev_file": "F7",
    "next_file": "F8",
    "prev_step": "Ctrl+F7",
    "next_step": "Ctrl+F8",
    "mark": "Ctrl+Space",
    "find": "Ctrl+F",
    "goto_file": "Ctrl+P",
    "whitespace": "Alt+W",
    "raw_text": "Alt+M",
    # the selected file
    "edit_result": "Ctrl+F2",
    "save_edit": "Ctrl+S",
    "editor": "Ctrl+E",
    "reveal": "Ctrl+Shift+E",
    # code
    "declaration": "F12",
    "references": "Shift+F12",
    "declaration_other": "Ctrl+F12",
    "references_other": "Ctrl+Shift+F12",
    "inspector": "Ctrl+I",
    "remark": "Ctrl+M",
    "copy_remarks": "Ctrl+Shift+M",
    "cleanup": "Ctrl+Shift+K",
    "cleanup_file": "Ctrl+K",
    "agent": "Ctrl+Shift+A",
    # finish
    "confirm": "Alt+R",
    "apply": "Ctrl+Return",
    "undo": "Ctrl+Shift+Z",
    "copy_commit": "Ctrl+Shift+C",
    "finish": "Ctrl+Q",
    # builds
    "build": "F9",
    "rebuild": "Ctrl+F9",
    "stop_build": "Shift+F9",
    "builds": "Ctrl+B",
    # repository and app
    "check": "Ctrl+F5",
    "scan": "Ctrl+F6",
    "open": "Ctrl+O",
    "open_folder": "Ctrl+Shift+O",
    "save_copy": "Ctrl+Shift+S",
    "close_tab": "Ctrl+W",
    "panel": "Ctrl+L",
    "history": "Ctrl+H",
    "settings": "Ctrl+,",
    "help": "Ctrl+F1",
}
# the number of a patch or a page goes behind these
PATCH_KEY, PAGE_KEY = "Ctrl", "Alt"


def key_name(action: str) -> str:
    """The shortcut as it is printed on the keyboard."""
    return KEYS[action].replace("Return", "Enter")


def shortcut_columns():
    """Three columns of (title, rows); each row is (icon, action, keys)."""
    patches = (
        ("chevron-left", "Previous patch", KEYS["prev_patch"]),
        ("chevron-right", "Next patch", KEYS["next_patch"]),
        ("bolt", "Patch all", KEYS["apply_all"]),
        ("upload", "Apply, commit and push", KEYS["through"]),
        ("layers", "Switch patch", f"{PATCH_KEY}+1…9"),
        ("folder-open", "Open patches or a ZIP", KEYS["open"]),
        ("folder", "Open a folder", KEYS["open_folder"]),
        ("save", "Save a copy", KEYS["save_copy"]),
        ("x", "Close patch or inspector", KEYS["close_tab"]),
    )
    review = (
        ("chevron-up", "Previous change", KEYS["prev_change"]),
        ("chevron-down", "Next change", KEYS["next_change"]),
        ("chevrons-up", "Previous file", KEYS["prev_file"]),
        ("chevrons-down", "Next file", KEYS["next_file"]),
        ("arrow-left", "Previous change in all files", KEYS["prev_step"]),
        ("arrow-right", "Next change in all files", KEYS["next_step"]),
        ("check-circle", "Mark file reviewed", KEYS["mark"]),
        ("search", "Find in code", KEYS["find"]),
        ("filter", "Filter files", KEYS["goto_file"]),
        ("pilcrow", "Show spaces and tabs", KEYS["whitespace"]),
        ("markdown", "Raw text", KEYS["raw_text"]),
    )
    code = (
        ("declaration", "Show declaration", KEYS["declaration"]),
        ("references", "Find references", KEYS["references"]),
        ("declaration", "Declaration in other tab", KEYS["declaration_other"]),
        ("references", "References in other tab", KEYS["references_other"]),
        ("inspect", "Compare or inspector", KEYS["inspector"]),
        ("arrow-left", "Back and forward in inspector", "Alt+← →"),
        ("comment-plus", "Comment on this line", KEYS["remark"]),
        ("comments", "Copy your comments", KEYS["copy_remarks"]),
        ("comment-off", "Remove new comments in file", KEYS["cleanup_file"]),
        ("comment-off", "Remove all new comments", KEYS["cleanup"]),
        ("agent", "Copy a problem for Claude", KEYS["agent"]),
    )
    selected = (
        ("edit", "Edit the result", KEYS["edit_result"]),
        ("save", "Save the edit", KEYS["save_edit"]),
        ("code", "Open in editor", KEYS["editor"]),
        ("folder-search", "Show in Explorer", KEYS["reveal"]),
    )
    finish = (
        ("check", "Confirm review", KEYS["confirm"]),
        ("bolt", "Apply, commit or push", KEYS["apply"]),
        ("undo", "Undo apply", KEYS["undo"]),
        ("commit", "Copy commit message", KEYS["copy_commit"]),
        ("power", "Close patch or window", KEYS["finish"]),
    )
    builds = (
        ("play", "Build or test", KEYS["build"]),
        ("refresh", "Rebuild", KEYS["rebuild"]),
        ("stop", "Stop the build", KEYS["stop_build"]),
        ("hammer", "Show builds", KEYS["builds"]),
    )
    app = (
        ("shield-check", "Check again", KEYS["check"]),
        ("scan", "Scan all repositories", KEYS["scan"]),
        ("columns", "Switch page", f"{PAGE_KEY}+1…9"),
        ("panel-left", "Side panel", KEYS["panel"]),
        ("history", "History", KEYS["history"]),
        ("sliders", "Settings", KEYS["settings"]),
    )
    return (
        (("Patches", patches), ("Repository and app", app)),
        (("Review", review), ("Selected file", selected)),
        (("Code", code), ("Finish", finish), ("Build", builds)),
    )
