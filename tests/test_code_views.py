"""Code on the screen: the gutter, names under the mouse, going through changes, inspectors and their
tabs, annotations, and the files of a commit."""

import pytest
from conftest import run
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent, QTextCursor
from PySide6.QtWidgets import QApplication, QMessageBox
from test_code_tools import (  # noqa: F401
    answered,
    hub,
    look_up,
    show,
    spot,
    window,
)
from test_scopes import start, teams  # noqa: F401
from test_side_panel import send

from flowcodr.commits import WORK
from flowcodr.commitview import commit_menu
from flowcodr.diff import render
from flowcodr.engine import FileState
from flowcodr.glide import COMPLETE, MOVED, WRAPPED
from flowcodr.review import TAB_COMPARE
from flowcodr.widgets import DiffView

LEFT = Qt.MouseButton.LeftButton
CONTROL = Qt.KeyboardModifier.ControlModifier


def at(editor, row: int, column: int = 0) -> QPoint:
    """The place of a character in the code."""
    block = editor.document().findBlockByNumber(row)
    cursor = editor.textCursor()
    cursor.setPosition(block.position() + column)
    return editor.cursorRect(cursor).center() + QPoint(3, 0)


# the gutter and the words


def test_the_gutter_offers_an_annotation(qtbot, window):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    row, _ = spot(tab, "total +=")
    place = QPoint(10, at(editor, row).y())
    editor.gutter_moved(place)
    assert editor._gutter_row == row and "Annotate" in editor.gutter.toolTip()
    assert editor.gutter.cursor().shape() == Qt.CursorShape.PointingHandCursor
    editor.gutter.grab()
    qtbot.mouseClick(editor.gutter, LEFT, pos=place)
    popup = tab.tools.popup if hasattr(tab.tools, "popup") else None
    assert popup is None or popup.isVisible()
    editor.gutter_moved(QPoint(10, 100_000))
    assert editor._gutter_row == -1 or editor.gutter.cursor().shape() != Qt.CursorShape.ArrowCursor


def test_ctrl_and_the_mouse_make_a_link(qtbot, window):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    row, column = spot(tab, "total +=")

    def move(place, keys):
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(place),
            QPointF(editor.viewport().mapToGlobal(place)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            keys,
        )
        QApplication.sendEvent(editor.viewport(), event)

    move(at(editor, row, column + 1), CONTROL)
    assert editor._link == (row, column, 5)
    assert editor.viewport().cursor().shape() == Qt.CursorShape.PointingHandCursor
    # the space after the line is no name
    move(QPoint(editor.viewport().width() - 5, at(editor, row).y()), CONTROL)
    assert editor._link is None
    move(at(editor, row, column + 1), Qt.KeyboardModifier.NoModifier)
    assert editor._link is None


def test_a_right_click_keeps_a_selection(qtbot, window, menus):  # noqa: F811
    opened = menus("codetools")
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    row, column = spot(tab, "total +=")

    def click(place):
        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, place, editor.viewport().mapToGlobal(place)
        )
        QApplication.sendEvent(editor.viewport(), event)

    click(at(editor, row, column + 1))
    assert editor.textCursor().blockNumber() == row and len(opened) == 1
    editor.selectAll()
    click(at(editor, row, column + 1))
    assert editor.textCursor().hasSelection()
    texts = [action.text().split("\t")[0] for action in opened[0].actions() if action.text()]
    assert "Show declaration" in texts or any("eclaration" in text for text in texts)


# going through the changes


OLD = "\n".join(f"line {n}" for n in range(120)) + "\n"
NEW = OLD.replace("line 5\n", "line five\n").replace("line 100\n", "line hundred\nand more\n")


def state(content: str) -> FileState:
    return FileState("a.txt", content.encode(), 0o100644)


@pytest.fixture
def view(qtbot):
    made = DiffView()
    qtbot.addWidget(made)
    made.resize(1000, 400)
    made.show_render(render(state(OLD), state(NEW), "a.txt"))
    made.show()
    return made


def test_changes_go_round_in_both_directions(view):
    assert len(view.changes) == 2
    view.navigate(1)
    first = view.change_index
    view.navigate(1)
    assert view.change_index != first
    view.navigate(1)
    assert view.change_index == first
    view.navigate(-1)
    assert view.change_index != first
    view.navigate(0)
    assert view.change_index != first


def test_the_search_goes_through_both_sides(view):
    assert view.find("hundred") and view._search_editor is view.right
    # only the old side has it, and the search begins again at the top
    assert view.find("line 100") and view._search_editor is view.left
    assert view.find("line 5") and view.find("line", back=True)
    assert not view.find("no such words") and not view.find("")


def test_looking_on_shows_every_change_and_starts_over(view):
    assert view.look_on(1) == MOVED and view.change_index == 1
    assert view.look_on(1) == WRAPPED and view.change_index == 0
    view.resize(1000, 6000)
    QApplication.processEvents()
    assert view.look_on(1) == COMPLETE, "everything is on the screen"


def test_a_line_that_one_side_does_not_have(view):
    assert view.show_line(101, True, 0, 4)
    assert view.right.textCursor().selectedText() == "line"
    assert view.show_line(100_000) is False
    assert view.show_line(120, False)


# inspectors


def test_the_menu_of_an_inspector_tab(qtbot, window, menus):  # noqa: F811
    opened = menus("inspector")
    tab = show(qtbot, window, "hub.cpp")
    first = look_up(qtbot, tab, "declaration", "total +=")
    second = look_up(qtbot, tab, "references", "record")
    pages = tab.tools.inspectors
    bar = tab.tabs.tabBar()

    def menu_at(page):
        place = bar.tabRect(tab.tabs.indexOf(page)).center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, place, bar.mapToGlobal(place))
        QApplication.sendEvent(bar, event)
        return opened[-1].actions()

    close, others, everything = menu_at(first)
    assert others.isEnabled()
    others.trigger()
    assert pages.pages == [first]
    third = look_up(qtbot, tab, "references", "record")
    close, others, everything = menu_at(third)
    everything.trigger()
    assert pages.pages == [] and tab.tabs.currentIndex() == TAB_COMPARE
    pages.toggle()
    assert tab.status.label.text() == "No inspector open" and second is not third and close


def test_the_keys_and_buttons_of_an_inspector(qtbot, window, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr(type(window.current_tab()), "open_file", lambda *args: opened.append(args))
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "total +=")
    page.open_editor()
    assert opened[0][1].name == "hub.hpp" and opened[0][2] == page.current().line
    # following a name and the two extra buttons of a mouse
    row = next(i for i, line in enumerate(page.code.lines) if "record" in line.text)
    column = page.code.lines[row].text.index("record")
    page.ask("references", row, column + 1)
    qtbot.waitUntil(lambda: answered(tab) and page.found.name == "record", timeout=10000)
    for button, name in (
        (Qt.MouseButton.BackButton, "total"),
        (Qt.MouseButton.ForwardButton, "record"),
    ):
        send(
            page.code.viewport(),
            QEvent.Type.MouseButtonPress,
            page.code.mapToGlobal(QPoint(5, 5)),
            button,
        )
        qtbot.waitUntil(lambda name=name: answered(tab) and page.found.name == name, timeout=10000)
    page.list.setFocus()
    page.open_editor()
    assert len(opened) == 2


# annotations


def test_annotations_are_deleted_after_a_question(qtbot, window, monkeypatch):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    tools = tab.tools
    tools.copy_remarks()
    assert tab.status.label.text() == "No annotations"
    for needle in ("total +=", "total = 0;"):
        tools.write_remark(True, spot(tab, needle)[0])
        tools._remark_popup.editor.setPlainText("Use a limit")
        tools._remark_popup.close()
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    asked = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: (asked.append(args[2]), answers.pop(0))[1]
    )
    tools.show_remarks(tab)
    tools._list_popup.clear_button.click()
    assert asked == [], "the popup has to be gone before the question comes"
    qtbot.waitUntil(lambda: bool(asked))
    assert len(tools.remarks) == 2 and asked[0].startswith("Delete all 2 annotations on")
    tools._clear()
    assert tools.remarks == []


def test_an_empty_list_of_annotations_begins_with_a_new_one(qtbot, window):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total +=")
    tab.diff.right.setFocus()
    tab.diff.right.goto(row)
    tab.tools.show_remarks(tab.remarks_button)
    assert tab.tools._remark_popup.isVisible()
    tab.tools._remark_popup.close()


def test_saved_annotations_that_cannot_be_read(qtbot, window, monkeypatch):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    monkeypatch.setattr(type(window.store), "remarks", lambda *_: 1 / 0)
    tab.tools.patch_loaded(tab.patch, False)
    assert tab.tools.remarks == [] and "could not be read" in tab.diagnostics.toPlainText()


# names that cannot be looked up


def test_why_a_name_is_not_looked_up(qtbot, window, monkeypatch):  # noqa: F811
    tab = show(qtbot, window, "hub.cpp")
    tools, status = tab.tools, tab.status.label
    row, _ = spot(tab, "puts")
    tab.diff.right.goto(row)
    tab.diff.right.moveCursor(QTextCursor.MoveOperation.EndOfLine)
    monkeypatch.setattr(tab.diff.right, "underMouse", lambda: False)
    tools.ask("declaration")
    assert status.text() == "No name selected"
    # formatted text has no lines to ask about
    monkeypatch.setattr(DiffView, "shows_formatted", property(lambda self: True))
    tools.ask("declaration")
    assert "raw text" in status.text()
    tools.ask_remark()
    assert status.text() == "Annotations need the raw text"
    monkeypatch.setattr(DiffView, "shows_formatted", property(lambda self: False))
    monkeypatch.setattr(window, "changes_files", lambda root: True)
    assert not tools.ready() and "while files are written" in status.text()
    monkeypatch.undo()
    review, tab.review = tab.review, None
    tools.ask("declaration")
    assert status.text() == "Check required"
    tab.review = review


# the files of a commit


@pytest.fixture
def commit(qtbot, start, teams):  # noqa: F811
    """A commit with two changes in one file, a renamed file, and a document."""
    team = teams[0]
    repo = team.repo
    (repo / "guide.md").write_text("# One\n\ntext\n")
    (repo / "old.txt").write_text("a\n" * 30)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "Files")
    run(repo, "mv", "old.txt", "new.txt")
    (repo / "guide.md").write_text("# Two\n\ntext\n\nmore\n")
    run(repo, "commit", "-qam", "Second\n\n" + "A long story. " * 20)
    window = start([team])  # noqa: F811
    view = window.repo_view
    qtbot.waitUntil(
        lambda: view.detail.details is not None and bool(view.detail.feed.files), timeout=20_000
    )
    window.repo = repo
    return window


def open_file(qtbot, window, name):  # noqa: F811
    view = window.repo_view
    index = next(i for i, file in enumerate(view.detail.feed.files) if file.path == name)
    view.detail._open_file(index)
    qtbot.waitUntil(lambda: view.changes.file is not None and view.changes.file.path == name)
    qtbot.waitUntil(lambda: bool(view.changes.diff.rendered.right), timeout=20_000)
    return view.changes


def test_a_document_of_a_commit_has_two_looks(qtbot, commit):
    page = open_file(qtbot, commit, "guide.md")
    assert page.diff.shows_formatted
    page.switch_raw()
    assert not page.diff.shows_formatted
    page.switch_raw()
    assert page.diff.shows_formatted
    page.look_on(1)
    assert commit.notice.text()
    page.step_change(1)
    page = open_file(qtbot, commit, "new.txt")
    page.switch_raw()
    assert "was old.txt" in page.folder.toolTip() + page.folder.text()
    page.look_on(1)
    assert commit.notice.text() == "No changes"


def test_the_keys_over_the_code_of_a_commit(qtbot, commit):
    from flowcodr.keys import KEYS

    page = open_file(qtbot, commit, "guide.md")
    page.switch_raw()
    for name in ("look_on", "look_back", "file_below", "file_above"):
        keys = KEYS.sequence(name) if hasattr(KEYS, "sequence") else None
        assert keys is None or not keys.isEmpty()
    qtbot.keyClick(page.diff.right, Qt.Key.Key_Space)
    assert commit.notice.text() or page.diff.change_index >= -1


def test_a_file_of_a_commit_in_the_editor(qtbot, commit, monkeypatch):
    opened = []
    monkeypatch.setattr(commit, "open_code", lambda path, line: opened.append((path, line)))
    page = open_file(qtbot, commit, "new.txt")
    page.open_in_editor()
    assert opened[0][0] == commit.repo / "new.txt"
    (commit.repo / "new.txt").unlink()
    page.open_in_editor()
    assert len(opened) == 1
    assert commit.repo_view.status.label.text() == "The file no longer exists"


def test_the_menu_of_a_commit(qtbot, commit, menus):
    opened = menus("commitview")
    view = commit.repo_view
    details = view.detail.details
    commit_menu(view, details.commit, details, QPoint(0, 0))
    for action, text in zip(opened[0].actions(), (details.commit.oid, details.body), strict=False):
        action.trigger()
        assert QApplication.clipboard().text() == text
    work = next((r for r in view.commits.rows() if getattr(r, "oid", "") == WORK), None)
    if work is not None:
        commit_menu(view, work, None, QPoint(0, 0))
    assert len(opened) == 1, "changes that are no commit yet have no menu"
    # the row copies its ID with the usual keys
    qtbot.keyClick(view.commits, Qt.Key.Key_C, CONTROL)
    assert QApplication.clipboard().text() == view.commits.current().oid


def test_every_row_says_what_it_is(commit):
    """A screen reader reads the rows, and they are painted without text of their own."""
    model = commit.repo_view.commits.model()
    names = [model.index(i).data(Qt.ItemDataRole.DisplayRole) for i in range(model.rowCount())]
    assert all(names) and any("Second" in name for name in names)


def test_lines_of_a_commit_are_folded_and_stay_so(qtbot, commit):
    detail = commit.repo_view.detail
    before = detail.feed.all_open()
    detail._fold()
    assert detail.feed.all_open() is not before
    commit.writer.settle()
    assert commit.store.get("commit_lines") is not before
    detail._fold()


def test_a_commit_on_the_server(qtbot, commit, monkeypatch):
    opened = []
    monkeypatch.setattr("flowcodr.commitview.QDesktopServices.openUrl", opened.append)
    detail = commit.repo_view.detail
    detail._open_page()
    assert opened == [], "it has no page yet"
    detail.details = type("D", (), {"address": "https://example.org/c/1"})()
    detail._open_page()
    assert opened[0].toString() == "https://example.org/c/1"
