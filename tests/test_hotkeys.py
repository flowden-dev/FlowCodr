"""The hotkeys of the usual workflow."""

import pytest
from conftest import run
from PySide6.QtCore import Qt
from test_code_tools import hub, show  # noqa: F401
from test_code_tools import window as code  # noqa: F401
from test_patch_all import answer, on_server, start  # noqa: F401
from test_reports import parts  # noqa: F401
from test_tabs import all_ready, open_window, two  # noqa: F401
from test_ui import make_window, ready

from patch2repo.keys import KEYS
from patch2repo.patch import Patch
from patch2repo.review import TAB_COMPARE, TAB_LOG

Key = Qt.Key
CONTROL, ALT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier


def test_the_main_hotkeys_are_the_ones_of_the_user():
    names = "prev_patch next_patch apply_all through prev_change next_change prev_file next_file"
    assert [KEYS[name] for name in names.split()] == [f"F{i}" for i in range(1, 9)]


def test_patches_go_round(qtbot, two):  # noqa: F811
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    said = window.notice.text
    qtbot.keyClick(window, Key.Key_F2)
    assert window.current_tab() is second and said() == ""
    qtbot.keyClick(window, Key.Key_F2)
    assert window.current_tab() is first and said() == "First patch"
    qtbot.keyClick(window, Key.Key_F1)
    assert window.current_tab() is second and said() == "Last patch"
    qtbot.keyClick(window, Key.Key_F1)
    assert window.current_tab() is first
    qtbot.keyClick(window, Key.Key_2, CONTROL)
    assert window.current_tab() is second
    # there is no ninth patch
    qtbot.keyClick(window, Key.Key_9, CONTROL)
    assert window.current_tab() is second
    window.close_tab(first)
    qtbot.keyClick(window, Key.Key_F2)
    assert said() == "Only patch"
    qtbot.waitUntil(lambda: not window.notice.isVisible(), timeout=4000)


def test_changes_go_round_in_one_file(qtbot, tmp_path, repo):
    lines = [f"int value{i} = {i};" for i in range(60)]
    (repo / "one.cpp").write_text("\n".join(lines) + "\n")
    (repo / "two.cpp").write_text("int a = 1;\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "values")
    for i in (5, 25, 45):
        lines[i] = f"int value{i} = 0;"
    (repo / "one.cpp").write_text("\n".join(lines) + "\n")
    (repo / "two.cpp").write_text("int a = 2;\n")
    patch = Patch.parse(run(repo, "diff", "--binary"), "values.patch")
    run(repo, "checkout", "--", ".")
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    tab = show(qtbot, window, "one.cpp")
    count = len(tab.diff.changes)
    assert count == 3
    said = window.notice.text
    tab.diff.change_index = 0
    for i in range(1, count):
        qtbot.keyClick(window, Key.Key_F6)
        assert (tab.diff.change_index, said()) == (i, "")
    qtbot.keyClick(window, Key.Key_F6)
    assert (tab.diff.change_index, said()) == (0, "First change")
    qtbot.keyClick(window, Key.Key_F5)
    assert (tab.diff.change_index, said()) == (count - 1, "Last change")
    assert tab.current_change().path == "one.cpp"
    # from another page the comparison comes to the front
    tab.tabs.setCurrentIndex(TAB_LOG)
    qtbot.keyClick(window, Key.Key_F5)
    assert tab.tabs.currentIndex() == TAB_COMPARE
    tab = show(qtbot, window, "two.cpp")
    assert len(tab.diff.changes) == 1
    qtbot.keyClick(window, Key.Key_F6)
    assert said() == "Only change"


def test_files_go_round(qtbot, code):  # noqa: F811
    window = code
    tab = window.current_tab()
    paths = [change.path for change in tab.patch.files]
    show(qtbot, window, paths[0])
    said = window.notice.text

    def press(key):
        before = tab._current
        qtbot.keyClick(window, key)
        qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=5000)
        assert tab._current != before
        return tab.current_change().path, said()

    assert [press(Key.Key_F8) for _ in paths] == [
        *((path, "") for path in paths[1:]),
        (paths[0], "First file"),
    ]
    assert press(Key.Key_F7) == (paths[-1], "Last file")
    # the button in the bar goes on through all files, and says which key does the same
    keys = {"Next change": "F6", "Next file": "F8"}
    label = tab.next_change.text().strip()
    assert tab.next_change.toolTip() == f"{label} ({keys.get(label, 'Ctrl+F8')})"


def test_pages_have_their_own_numbers(qtbot, code):  # noqa: F811
    window = code
    tab = window.current_tab()
    qtbot.keyClick(window, Key.Key_4, ALT)
    assert tab.tabs.currentIndex() == TAB_LOG
    qtbot.keyClick(window, Key.Key_1, ALT)
    assert tab.tabs.currentIndex() == TAB_COMPARE


@pytest.mark.parametrize("confirmed", [True, False])
def test_one_patch_goes_through_with_one_key(qtbot, tmp_path, parts, answer, confirmed):  # noqa: F811
    window = start(qtbot, parts[1], parts[0], count=2)
    first, second = window.tabs()
    seen = answer()
    first.ack.setChecked(confirmed)
    qtbot.keyClick(window, Key.Key_F4)
    qtbot.waitUntil(lambda: window.idle() and first.stage in ("pushed", "review"), timeout=30000)
    qtbot.waitUntil(
        lambda: window.idle() and (first not in window.tabs() or first.stage == "pushed"),
        timeout=30000,
    )
    # a confirmed review needs no question any more
    assert bool(seen) is not confirmed
    if seen:
        assert "Apply, commit and push 1 patch?" in seen[0]
    assert second.stage == "review"
    assert [on_server(tmp_path / name) for name in ("alpha", "beta")].count(True) == 2


def test_escape_leaves_the_one_patch_alone(qtbot, parts, answer):  # noqa: F811
    window = start(qtbot, parts[1], parts[0], count=2)
    answer(Key.Key_Escape)
    qtbot.keyClick(window, Key.Key_F4)
    assert window.idle()
    assert all(tab.stage == "review" for tab in window.tabs())


def test_the_notice_never_takes_the_mouse(code):  # noqa: F811
    assert code.notice.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
