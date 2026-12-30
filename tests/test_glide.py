"""The arrow keys show a file one screen of changes at a time."""

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_ui import make_window, ready

from flowcodr.glide import COMPLETE, MOVED, WRAPPED, next_view, on_screen
from flowcodr.patch import Patch

ROOM, LEAD, REPEAT = 20, 3, 2


def step(spans, top, direction):
    return next_view(spans, top, ROOM, direction, LEAD, REPEAT)


@pytest.mark.parametrize(
    ("spans", "top", "direction", "expected"),
    [
        # several small changes on one screen take one step
        ([(5, 6), (9, 10), (40, 42), (45, 46)], 0, 1, (37, 2, MOVED)),
        ([(5, 6), (9, 10), (40, 42), (45, 46)], 37, 1, (2, 0, WRAPPED)),
        # back shows as much as possible of the code before
        ([(5, 6), (9, 10), (40, 42), (45, 46)], 37, -1, (0, 1, MOVED)),
        ([(5, 6), (40, 42)], 0, -1, (25, 1, WRAPPED)),
        # everything is there already
        ([(5, 6), (12, 13)], 0, 1, (0, 0, COMPLETE)),
        ([(5, 6), (12, 13)], 0, -1, (0, 1, COMPLETE)),
        # a change that is cut at the edge moves in completely
        ([(5, 6), (17, 24)], 0, 1, (14, 1, MOVED)),
        ([(5, 12), (40, 41)], 10, -1, (0, 0, MOVED)),
        # one that is longer than the screen goes page by page, and two rows stay
        ([(0, 100)], 0, 1, (18, 0, MOVED)),
        ([(0, 100)], 18, 1, (36, 0, MOVED)),
        ([(0, 100)], 36, -1, (18, 0, MOVED)),
    ],
)
def test_the_next_screen(spans, top, direction, expected):
    assert tuple(step(spans, top, direction)) == expected


def test_nothing_without_changes():
    assert step([], 0, 1) is None


@pytest.mark.parametrize("room", [1, 2, 3, 7, 20, 200])
def test_every_change_comes_up_and_it_never_stands_still(room):
    spans = [(3, 4), (8, 30), (31, 32), (90, 91), (95, 180), (260, 262)]
    for direction in (1, -1):
        rows, seen = 0 if direction > 0 else 300 - room, set()
        rows = max(0, rows)
        for _ in range(1000):
            seen |= {r for a, b in spans for r in range(a, b) if rows <= r < rows + room}
            view = next_view(spans, rows, room, direction, LEAD, REPEAT)
            if view.state != MOVED:
                break
            assert (view.top - rows) * direction > 0
            rows = view.top
        assert view.state in (WRAPPED, COMPLETE)
        assert seen == {r for a, b in spans for r in range(a, b)}


def test_only_complete_changes_count_as_seen():
    assert on_screen([(0, 5), (8, 12), (19, 25)], 0, 20) == [0, 1]


@pytest.fixture
def long_file(qtbot, tmp_path, repo):
    lines = [f"int value{i} = {i};" for i in range(400)]
    (repo / "long.cpp").write_text("\n".join(lines) + "\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "values")
    for i in (10, 14, 150, 390):
        lines[i] = f"int value{i} = 0;"
    lines[250:250] = [f"int more{i};" for i in range(120)]
    (repo / "long.cpp").write_text("\n".join(lines) + "\n")
    (repo / "hello.cpp").write_text("int main() {\n    return 5;\n}\n")
    patch = Patch.parse(run(repo, "diff", "--binary"), "long.patch")
    run(repo, "checkout", "--", ".")
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    index = next(i for i, c in enumerate(patch.files) if c.path == "long.cpp")
    tab._select_file(index)
    qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=10000)
    tab.files.setFocus()
    return window, tab


def test_the_right_arrow_reviews_a_file(qtbot, long_file):
    window, tab = long_file
    assert tab._current not in tab._reviewed
    tops, notes = [], []
    for _ in range(40):
        qtbot.keyClick(tab.files, Qt.Key.Key_Right)
        tops.append(tab.diff.right.whole_rows()[0])
        notes.append(window.notice.text())
        if notes[-1]:
            break
    # far fewer steps than changed lines, and then it starts over and says so
    assert notes[-1] == "First change" and len(tops) < 12
    assert tops[:-1] == sorted(tops[:-1]) and tops[-1] < tops[-2]
    assert tab._current in tab._reviewed
    assert tab.current_change().path == "long.cpp"
    qtbot.keyClick(tab.files, Qt.Key.Key_Left)
    assert window.notice.text() == "Last change"
    assert tab.diff.left.whole_rows()[0] == tab.diff.right.whole_rows()[0]


def test_the_arrows_work_in_the_code_too(qtbot, long_file):
    window, tab = long_file
    before = tab.diff.right.whole_rows()[0]
    tab.diff.right.setFocus()
    qtbot.keyClick(tab.diff.right, Qt.Key.Key_Right)
    assert tab.diff.right.whole_rows()[0] > before


def test_a_short_file_says_that_all_is_there(qtbot, long_file):
    window, tab = long_file
    index = next(i for i, c in enumerate(tab.patch.files) if c.path == "hello.cpp")
    tab._select_file(index)
    qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=10000)
    qtbot.keyClick(tab.files, Qt.Key.Key_Right)
    assert window.notice.text() == "All changes visible"


def test_the_arrows_work_without_a_click(qtbot, long_file):
    window, tab = long_file
    window.show_builds()
    window.show_patches()
    assert tab.files.hasFocus()
    window.step_patch(1)
    # never the choice of the repository, where an arrow would take another one
    assert QApplication.focusWidget() is tab.files
    window.toggle_panel()
    window.show_builds()
    window.show_patches()
    assert QApplication.focusWidget() is tab.diff.right
    # in the code they lead through the files too
    first = tab.current_change().path
    qtbot.keyClick(tab.diff.right, Qt.Key.Key_Up)
    qtbot.keyClick(tab.diff.right, Qt.Key.Key_Up)
    qtbot.keyClick(tab.diff.right, Qt.Key.Key_Down)
    qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=10000)
    assert tab.current_change().path == first
    # a search that is closed gives the keys back to the code
    tab.focus_find()
    qtbot.keyClick(tab.find_text, Qt.Key.Key_Escape)
    assert QApplication.focusWidget() is tab.diff.right


def test_a_text_that_is_written_keeps_the_focus(qtbot, long_file):
    window, tab = long_file
    tab.set_page(1)
    tab.commit_panel.editor.setFocus()
    window._show_front(tab)
    assert tab.commit_panel.editor.hasFocus()
