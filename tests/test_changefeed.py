"""The files of a commit with their lines below them: opening, closing, keys, mouse and copying."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from flowcodr import theme
from flowcodr.changefeed import OPEN_FILES, ChangeFeed
from flowcodr.commits import Changed
from flowcodr.excerpt import Work, built

LEFT = Qt.MouseButton.LeftButton


def block(path: str, lines: int) -> bytes:
    rows = "".join(f"+line {i} of {path}\n" for i in range(lines))
    return f"diff --git a/{path} b/{path}\n@@ -0,0 +1,{lines} @@\n{rows}".encode()


def commit(*sizes: int, binary: int = 0):
    """Files with so many new lines each, and some binary ones behind them."""
    files = [
        Changed(f"src/f{i}.cpp", f"src/f{i}.cpp", "Added", "", "1", (0, n))
        for i, n in enumerate(sizes)
    ]
    files += [Changed(f"b{i}.bin", f"b{i}.bin", "Modified", "1", "2") for i in range(binary)]
    data = b"".join(block(f.path, n) for f, n in zip(files, sizes, strict=False))
    return built(Work(tuple(files), tuple(range(len(sizes))), data)), tuple(files)


@pytest.fixture
def feed(qtbot):
    widget = ChangeFeed()
    qtbot.addWidget(widget)
    widget.resize(520, 400)
    widget.show()
    return widget


def visible_text(feed) -> str:
    blocks, block = [], feed.document().firstBlock()
    while block.isValid():
        if block.isVisible():
            blocks.append(block.text())
        block = block.next()
    return "\n".join(blocks)


def click(qtbot, feed, index, on_icon=False):
    area = feed.head_area(index)
    place = feed.icon_area(area).center() if on_icon else area.center()
    qtbot.mouseClick(feed.viewport(), LEFT, pos=place.toPoint())


def test_few_files_are_open_and_many_are_a_list(feed):
    feed.show_changes(*commit(*[2] * OPEN_FILES))
    assert all(map(feed.is_open, range(OPEN_FILES))) and feed.all_open()
    feed.show_changes(*commit(*[2] * (OPEN_FILES + 1)))
    assert not any(map(feed.is_open, range(OPEN_FILES + 1)))
    assert "line" not in visible_text(feed)
    # somebody who only wants the names gets only the names
    feed.show_changes(*commit(2, 2), opened=False)
    assert "line" not in visible_text(feed)


def test_a_click_on_the_name_opens_and_closes_the_lines(qtbot, feed):
    feed.show_changes(*commit(3, 3), opened=False)
    wanted = []
    feed.open_wanted.connect(wanted.append)
    second = feed.head_area(1).top()
    click(qtbot, feed, 0)
    assert "line 2 of src/f0.cpp" in visible_text(feed) and "f1.cpp" not in visible_text(feed)
    # the next name makes room for the lines and comes back afterwards
    assert feed.head_area(1).top() > second + 30 and feed.current_file() == 0
    click(qtbot, feed, 0)
    assert "line" not in visible_text(feed) and abs(feed.head_area(1).top() - second) < 1
    assert not wanted


def test_the_sign_at_the_end_leads_to_both_versions(qtbot, feed):
    feed.show_changes(*commit(3, binary=1), opened=False)
    wanted = []
    feed.open_wanted.connect(wanted.append)
    click(qtbot, feed, 0, on_icon=True)
    assert wanted == [0] and not feed.is_open(0)
    # a file without lines has nothing to open below it
    click(qtbot, feed, 1)
    assert wanted == [0, 1] and not feed.has_lines(1)
    assert feed.excerpt.notes[1] == "Binary file"


def test_a_click_that_leaves_the_name_does_nothing(qtbot, feed):
    feed.show_changes(*commit(3, 3), opened=False)
    first, second = (feed.head_area(i).center().toPoint() for i in (0, 1))
    qtbot.mousePress(feed.viewport(), LEFT, pos=first)
    qtbot.mouseRelease(feed.viewport(), LEFT, pos=second)
    assert not feed.is_open(0) and not feed.is_open(1)


def test_the_arrow_in_front_of_the_name_works_too(qtbot, feed):
    feed.show_changes(*commit(3), opened=False)
    place = QPoint(8, int(feed.head_area(0).center().y()))
    qtbot.mouseMove(feed.gutter, place)
    qtbot.mouseClick(feed.gutter, LEFT, pos=place)
    assert feed.is_open(0)


def test_keys(qtbot, feed):
    feed.show_changes(*commit(2, 2, 2), opened=False)
    chosen, wanted = [], []
    feed.chosen.connect(chosen.append)
    feed.open_wanted.connect(wanted.append)
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Right):
        qtbot.keyClick(feed, key)
    assert chosen == [0, 1] and feed.is_open(1)
    qtbot.keyClick(feed, Qt.Key.Key_Left)
    assert not feed.is_open(1)
    qtbot.keyClick(feed, Qt.Key.Key_Space)
    assert feed.is_open(1)
    qtbot.keyClick(feed, Qt.Key.Key_Return)
    assert wanted == [1]
    for key, at in (
        (Qt.Key.Key_End, 2),
        (Qt.Key.Key_Down, 2),
        (Qt.Key.Key_Home, 0),
        (Qt.Key.Key_Up, 0),
    ):
        qtbot.keyClick(feed, key)
        assert feed.current_file() == at


def test_all_at_once(feed):
    feed.show_changes(*commit(2, 2, binary=1), opened=False)
    told = []
    feed.folded.connect(lambda: told.append(feed.all_open()))
    feed.open_all(True)
    feed.open_all(False)
    assert told == [True, False] and "line" not in visible_text(feed)


def test_the_name_stays_in_sight_while_its_lines_scroll(qtbot, feed):
    feed.show_changes(*commit(80, 80))
    bar = feed.verticalScrollBar()
    bar.setValue(30)
    assert feed.head_area(0).top() == 0 and feed.head_at(QPoint(100, 5)) == 0
    # the next one pushes it out
    bar.setValue(bar.maximum() // 2)
    feed.choose(1)
    assert feed.head_at(QPoint(100, 5)) == 1
    bar.setValue(40)
    feed.grab()
    # closed from there, the name does not run away from the mouse
    click(qtbot, feed, 0)
    assert not feed.is_open(0) and 0 <= feed.head_area(0).top() < feed.height()


def test_what_is_copied(qtbot, feed):
    feed.show_changes(*commit(2, 2))
    feed.set_open(1, False)
    feed.selectAll()
    feed.copy()
    copied = QApplication.clipboard().text().split("\n")
    # the names are only drawn, closed lines are left out, and the edges of a frame are no text
    assert copied == ["src/f0.cpp", "line 0 of src/f0.cpp", "line 1 of src/f0.cpp", "src/f1.cpp"]


def test_nothing_left(feed):
    feed.show_changes(*commit(2))
    feed.choose(0)
    feed.clear_changes()
    assert feed.count() == 0 and feed.current_file() == -1 and not feed.all_open()
    feed.choose(3)
    assert feed.current_file() == -1
    feed.grab()


def test_it_is_drawn_in_both_themes_and_with_another_font(feed):
    excerpt, files = commit(3, 2, binary=1)
    feed.show_changes(excerpt, files)
    for name in ("light", "dark"):
        theme.use(name)
        feed.choose(1)
        assert not feed.grab().isNull()
    feed.set_code_font(16, "Monospace")
    assert feed.is_open(0) and not feed.grab().isNull()


def test_closed_lines_leave_nothing_on_the_names(feed):
    """Marks of words in long lines were painted over the names of the files below."""
    line = "value = " + " + ".join(f"first[{n}]" for n in range(40))
    rows = []
    for path in ("a.py", "b.py", "c.py"):
        rows.append(f"diff --git a/{path} b/{path}\n@@ -1,20 +1,20 @@\n")
        for n in range(20):
            rows += [f"-{line} + {n}\n", f"+{line.replace('first', 'second')} + {n}\n"]
    files = tuple(
        Changed(path, path, "Modified", "1", "2", (20, 20)) for path in ("a.py", "b.py", "c.py")
    )
    work = Work(files, (0, 1, 2), "".join(rows).encode())
    feed.show_changes(built(work), files, opened=False)
    before = feed.viewport().grab().toImage()
    feed.open_all(True)
    assert feed.viewport().grab().toImage() != before
    feed.open_all(False)
    feed.verticalScrollBar().setValue(0)
    assert feed.viewport().grab().toImage() == before
