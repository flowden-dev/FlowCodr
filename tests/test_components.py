"""The parts that the views share, touched with the mouse and the keyboard."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QHelpEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QToolTip, QWidget
from test_notes import html
from test_scopes import start, teams  # noqa: F401
from test_side_panel import send, shown  # noqa: F401

from flowcodr.buildlog import Problem
from flowcodr.buildmodel import Report
from flowcodr.buildview import ProblemsView
from flowcodr.components import (
    Card,
    CommitPanel,
    DropOverlay,
    FileList,
    FileRow,
    NotesView,
    Notice,
    RepoCombo,
    ScanStrip,
    SearchField,
    Splitter,
    Stepper,
    copy_button,
    inline_code,
    rich,
)
from flowcodr.crash import Crash, Frame
from flowcodr.notes import Item, Notes, load, parse_email, read_report
from flowcodr.projects import Scope
from flowcodr.scopes import NONE

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton


def tip_at(widget, point: QPoint) -> str:
    QToolTip.hideText()
    event = QHelpEvent(QHelpEvent.Type.ToolTip, point, widget.mapToGlobal(point))
    QApplication.sendEvent(widget, event)
    return QToolTip.text() or widget.toolTip()


# the report of a patch


REPORT = Notes(
    source="__README.html",
    title="Scale the hub",
    state="incomplete",
    state_note="One test is open.",
    todo=(
        Item("Run `upgrade.sql`", "required", "Twice is fine.", "database/upgrade.sql"),
        Item("Restart the service", "recommended"),
        Item("The limit is 30 now", "info"),
    ),
    summary=(Item("Scales `values`", label="hub"), Item("Less memory")),
    problems=(
        Item("Not on ARM", "limitation"),
        Item("A leak", "fixed", "Closed."),
        Item("Crash", "open"),
    ),
    checks=(*(Item(f"Test {n}", "passed") for n in range(6)), Item("Lint", "failed", "3 errors")),
    commit="Scale the hub\n\nWith <care>.",
    warnings=("Something else",),
)


def words(view) -> str:
    return "\n".join(label.text() for label in view.widget().findChildren(QLabel))


def test_everything_of_a_report_is_shown(qtbot):
    view = NotesView()
    qtbot.addWidget(view)
    view.resize(700, 900)
    view.show_notes(REPORT)
    view.show()
    text = words(view)
    for part in (
        "Scale the hub",
        "One test is open.",
        "What changed",
        "To do",
        "Twice is fine.",
        "Issues",
        "not verified",
        "Checks  6/7 passed",
        "Lint: 3 errors",
        "With <care>.",
        "Something else",
    ):
        assert part in text, part
    assert "Test 1" not in text, "many checks that passed are only a number"
    asked = []
    view.copy_commit.connect(lambda: asked.append(1))
    buttons = view.widget().findChildren(QPushButton)
    for button in buttons:
        button.click()
    assert asked and QApplication.clipboard().text() == "database/upgrade.sql"
    view.grab()


def test_what_is_left_comes_first_in_the_end(qtbot):
    view = NotesView()
    qtbot.addWidget(view)
    view.show_left_to_do(REPORT)
    text = words(view)
    assert text.index("Left to do") < text.index("What changed") and "To do\n" not in text
    view.show_notes(None)
    assert "No notes" in words(view)
    view.show_notes(Notes(source="", warnings=("The report is for another patch.",)))
    assert "another patch" in words(view)


def test_code_in_a_sentence():
    assert inline_code("a `<b>` c\nd").count("<span") == 1
    assert "&lt;b&gt;" in inline_code("a `<b>` c") and inline_code("x\ny") == "x<br>y"
    assert inline_code("<i>") == "&lt;i&gt;", "a report cannot bring its own markup"


def test_the_message_of_an_email():
    mail = (
        b"From 1 Mon Sep 17\nFrom: A <a@b>\nSubject: [PATCH 2/3] =?utf-8?q?Gr=C3=B6=C3=9Fe?=\n\n"
        b"Why it is so.\n---\n a | 1 +\n\ndiff --git a/a b/a\n"
    )
    notes = parse_email(mail)
    assert notes.title == "Größe" and notes.commit == "Größe\n\nWhy it is so."
    for broken in (b"diff --git", b"From 1\nSubject: x", b"From 1\nFrom: a\n\nbody"):
        assert parse_email(broken) is None
    assert parse_email(mail.replace(b"utf-8", b"nope-8")).title


def test_reports_that_do_not_help(tmp_path, monkeypatch):
    mail = b"From 1 Mon\nSubject: From the mail\n\nBody\n---\n"
    place = tmp_path / "__README.html"
    assert load(tmp_path / "a.patch", b"diff", "a.patch") is None
    place.write_bytes(html({"schema": 1, "title": "Other", "commits": []}))
    place.write_bytes(b"<html>nothing</html>")
    notes = load(tmp_path / "a.patch", mail, "a.patch")
    assert notes.commit == "From the mail\n\nBody" and "different patch" in notes.warnings[0]
    monkeypatch.setattr("flowcodr.notes.MAX_REPORT_BYTES", 3)
    assert "larger than" in read_report(tmp_path)[1]

    def locked(_):
        raise PermissionError("locked")

    monkeypatch.setattr("pathlib.Path.is_file", locked)
    assert "could not be read: locked" in read_report(tmp_path)[1]


# lists


def test_paths_of_files_are_copied(qtbot, menus):
    opened = menus("components")
    files = FileList()
    qtbot.addWidget(files)
    files.show_rows(
        (FileRow("src/a.cpp", "Modified", (1, 2)), FileRow("b.bin", "Added", None, True))
    )
    files._menu(QPoint(5, 5))
    assert opened == []
    files.item(0).setSelected(True)
    files._menu(QPoint(5, 5))
    opened[0].actions()[0].trigger()
    assert QApplication.clipboard().text() == "src/a.cpp"
    files.selectAll()
    files._menu(QPoint(5, 5))
    assert opened[1].actions()[0].text().startswith("Copy paths")
    opened[1].actions()[0].trigger()
    assert QApplication.clipboard().text() == "src/a.cpp\nb.bin"


def test_a_commit_with_very_many_files(qtbot):
    panel = CommitPanel()
    qtbot.addWidget(panel)
    panel.show_files([("Modified", f"<{n}>.c") for n in range(450)], {"<1>.c": "staged"})
    text = panel.files.text()
    assert "… 50 more" in text and "&lt;1&gt;.c" in text and "staged" in text
    assert panel.files_title.text() == "Files  450"


def test_letters_find_a_repository(qtbot):
    combo = RepoCombo()
    qtbot.addWidget(combo)
    for name in ("alpha", "harbor-tools", "sensor-hub"):
        combo.addItem(f"x\n{name}", f"/repos/{name}")
    from flowcodr.components import _repo_parts

    names = [_repo_parts(combo.model().index(i, 0))[1] for i in range(3)]
    view = combo.view()

    def typed(letter):
        event = QKeyEvent(QKeyEvent.Type.KeyPress, 0, Qt.KeyboardModifier.NoModifier, letter)
        QApplication.sendEvent(view, event)
        return names[view.currentIndex().row()]

    first = names[2][0]
    assert typed(first) == names[2]
    # the letters of a word count together, and later ones begin again
    combo._pause.invalidate()
    assert typed(names[1][0]) == names[1] and typed(names[1][1]) == names[1]
    combo._pause.invalidate()
    typed("~")
    assert view.currentIndex().row() == 1, "nothing with it, so the choice stays"


# repositories that fit


def cells(count, status="conflict"):
    return [(f"/r/{n}", f"r{n}", status, "does not apply\nmore") for n in range(count)]


def test_the_cells_of_a_scan(qtbot):
    strip = ScanStrip()
    qtbot.addWidget(strip)
    strip.set_results([*cells(3), ("/r/x", "x", "ready", ""), ("/r/y", "y", "blocked", "")], "/r/x")
    strip.resize(strip.sizeHint())
    strip.show()
    assert "5 repositories scanned, 1 fit this patch" == strip.toolTip()
    place = strip._rect(0).center()
    assert tip_at(strip, place).startswith("r0: ") and "does not apply" in QToolTip.text()
    picked, more = [], []
    strip.picked.connect(picked.append)
    strip.more_wanted.connect(lambda: more.append(1))
    qtbot.mouseClick(strip, LEFT, pos=strip._rect(3).center())
    qtbot.mouseClick(strip, LEFT, pos=QPoint(strip.width() - 1, 1))
    assert picked == ["/r/x"] and more == []
    strip.grab()


def test_more_repositories_than_cells(qtbot):
    strip = ScanStrip()
    qtbot.addWidget(strip)
    strip.set_results([*cells(40), ("/r/fits", "fits", "ready", "")], "/r/30")
    strip.resize(strip.sizeHint())
    strip.show()
    assert strip.rest() == 21 and strip.cells[-1][0] == "/r/30", "the chosen one has a cell"
    place = strip._rest_area().center()
    assert tip_at(strip, place) == "21 more repositories, 1 of them fit"
    more = []
    strip.more_wanted.connect(lambda: more.append(1))
    qtbot.mouseClick(strip, LEFT, pos=place)
    assert more == [1]
    strip.grab()


# small parts


def test_the_bar_between_two_parts_follows_the_mouse(qtbot):
    splitter = Splitter(Qt.Orientation.Horizontal)
    qtbot.addWidget(splitter)
    for _ in range(2):
        part = QWidget()
        part.setMinimumWidth(50)
        splitter.addWidget(part)
    splitter.setChildrenCollapsible(False)
    splitter.resize(600, 200)
    splitter.show()
    splitter.setSizes([300, 300])
    handle = splitter.handle(1)
    before = splitter.sizes()[0]
    qtbot.mousePress(handle, LEFT, pos=QPoint(1, 50))
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    def move(x):
        there = handle.mapFromGlobal(splitter.mapToGlobal(QPoint(x, 50)))
        event = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPointF(there),
            QPointF(splitter.mapToGlobal(QPoint(x, 50))),
            LEFT,
            LEFT,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(handle, event)

    move(200)
    assert abs(splitter.sizes()[0] - 200) < 8 and before > 290
    for x in range(200, 100, -5):
        move(x)
    move(5)
    qtbot.mouseRelease(handle, LEFT)
    assert splitter.sizes()[0] == 50, "a part is never pushed away"


def test_a_button_that_copies(qtbot):
    button = copy_button("a\nb", "Copy all")
    qtbot.addWidget(button)
    button.click()
    assert QApplication.clipboard().text() == "a\nb" and button.text().strip() == "Copy all"
    card = Card("Title", "notes")
    qtbot.addWidget(card)
    card.body.addWidget(rich("`x`"))
    assert card.findChildren(QLabel)


def test_the_note_of_a_search(qtbot):
    field = SearchField("search", "Search")
    qtbot.addWidget(field)
    field.resize(200, 26)
    field.setText("word")
    field.set_note("3 of 9", "in this file")
    field.show()
    field.grab()
    assert field.textMargins().right() > 20 and field.toolTip() == "in this file"
    field.set_note("")
    assert field.textMargins().right() == 0


def test_a_number_between_two_buttons(qtbot):
    stepper = Stepper(1, 3, 2, "s", "Seconds")
    qtbot.addWidget(stepper)
    stepper.more.click()
    assert stepper.value() == 3 and not stepper.more.isEnabled() and stepper.less.isEnabled()
    stepper.less.click()
    stepper.less.click()
    assert stepper.value() == 1 and not stepper.less.isEnabled()


def test_a_word_over_the_code_goes_away(qtbot, monkeypatch):
    place = QWidget()
    qtbot.addWidget(place)
    place.resize(600, 400)
    place.show()
    notice = Notice(place)
    notice.say("Starts over", "refresh")
    assert notice.text() == "Starts over" and notice.geometry().center().x() in range(290, 311)
    notice.grab()
    notice._leave()
    qtbot.waitUntil(lambda: not notice.isVisible())
    assert notice.text() == ""
    # without animations it just ends
    notice.say("Again")
    monkeypatch.setattr(type(notice.style()), "styleHint", lambda *_: 0, raising=False)
    notice._leave()
    qtbot.waitUntil(lambda: not notice.isVisible())


def test_the_place_for_dropped_files(qtbot):
    place = QWidget()
    qtbot.addWidget(place)
    place.resize(400, 300)
    overlay = DropOverlay(place)
    overlay.resize(400, 300)
    overlay.show()
    assert not overlay.grab().isNull()


# the list of projects, with the mouse


@pytest.fixture
def popup(start, teams):  # noqa: F811
    window = start(teams)
    window.resize(1200, 800)
    roots = [str(team.repo) for team in teams]
    window.projects.create("Game", roots=roots[:1])
    window.projects.create("The very long name for a project that does not fit", roots=roots[1:2])
    scopes = window.repo_view.sidebar.scopes
    scopes.open()
    scopes.popup.list.grab()
    return scopes


def spot(listing, number, part="name") -> QPoint:
    rect = listing.visualItemRect(listing.item(number))
    if part == "pencil":
        return listing.pencil(rect).center()
    return QPoint(15 if part == "box" else 90, rect.center().y())


def test_boxes_names_and_pencils(qtbot, popup, monkeypatch):
    window, listing = popup.host, popup.popup.list
    edited = []
    monkeypatch.setattr("flowcodr.scopes.edit_project", lambda host, number: edited.append(number))
    qtbot.mouseMove(listing.viewport(), spot(listing, 1, "pencil"))
    listing.viewport().grab()
    assert tip_at(listing.viewport(), spot(listing, 1, "pencil")) == "Edit"
    assert listing.item(2).toolTip() in ("", "The very long name for a project that does not fit")
    qtbot.mouseClick(listing.viewport(), LEFT, pos=spot(listing, 1, "box"))
    qtbot.mouseClick(listing.viewport(), LEFT, pos=spot(listing, 3, "box"))
    assert window.projects.scope == Scope(projects=frozenset((1, NONE)))
    listing.viewport().grab()
    qtbot.mouseClick(listing.viewport(), RIGHT, pos=spot(listing, 2))
    qtbot.mouseClick(listing.viewport(), LEFT, pos=QPoint(20, listing.height() - 1))
    assert window.projects.scope.projects == {1, NONE}
    qtbot.mouseClick(listing.viewport(), LEFT, pos=spot(listing, 0, "box"))
    assert not window.projects.scope
    popup.open()
    listing = popup.popup.list
    qtbot.mouseClick(listing.viewport(), LEFT, pos=spot(listing, 2, "pencil"))
    assert edited == [2]
    popup.open()
    listing = popup.popup.list
    qtbot.keyClick(listing, Qt.Key.Key_Down)
    qtbot.keyClick(listing, Qt.Key.Key_F2)
    assert edited == [2, 1]
    qtbot.keyClick(listing, Qt.Key.Key_F2)


def test_a_new_project_from_the_list(popup, monkeypatch):
    asked = []
    monkeypatch.setattr("flowcodr.scopes.edit_project", lambda host: asked.append(host))
    popup.popup.new_button.click()
    assert asked == [popup.host]


# the side panel


def test_the_edges_of_a_floating_panel(qtbot, shown):  # noqa: F811
    window, _ = shown
    window.panels.float_at()
    panel = window.panels.frame()
    shapes = {
        (1, 100): Qt.CursorShape.SizeHorCursor,
        (100, 1): Qt.CursorShape.SizeVerCursor,
        (1, 1): Qt.CursorShape.SizeFDiagCursor,
        (panel.width() - 1, 1): Qt.CursorShape.SizeBDiagCursor,
        (panel.width() - 1, panel.height() - 1): Qt.CursorShape.SizeFDiagCursor,
        (100, 100): Qt.CursorShape.ArrowCursor,
    }
    for (x, y), shape in shapes.items():
        send(panel, QEvent.Type.MouseMove, panel.mapToGlobal(QPoint(x, y)))
        assert panel.cursor().shape() == shape, (x, y)


def test_a_double_click_lets_the_panel_float(qtbot, shown, menus):  # noqa: F811
    window, tab = shown
    header = tab.panel_header
    opened = menus("sidepanel")
    qtbot.mouseDClick(header, LEFT, pos=QPoint(40, 8))
    assert window.panels.layout.floating
    qtbot.mouseDClick(header, LEFT, pos=QPoint(40, 8))
    assert not window.panels.layout.floating
    from PySide6.QtGui import QContextMenuEvent

    place = QPoint(40, 8)
    QApplication.sendEvent(
        header,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, place, header.mapToGlobal(place)),
    )
    assert opened and opened[0].actions()


# the calls of a crash


def test_a_click_on_a_call_shows_its_line(qtbot, tmp_path, menus):
    (tmp_path / "draw.cpp").write_text("void draw() {\n    ++count;\n}\n")
    (tmp_path / "main.cpp").write_text("int main() {\n    draw();\n    return 0;\n}\n")
    calls = (
        Frame("memcpy", module="ucrtbase.dll", offset=18),
        Frame("draw", str(tmp_path / "draw.cpp"), 2, "app.exe"),
        Frame("main", str(tmp_path / "main.cpp"), 2, "app.exe"),
    )
    crash = Crash("app.exe", "Access violation", "0xC0000005", calls)
    view = ProblemsView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    opened = []
    view.open_requested.connect(lambda path, line: opened.append((Path(path).name, line)))
    view.show_report(Report(str(tmp_path), problems=[crash.problem(tmp_path)]))
    qtbot.waitUntil(lambda: bool(view.code.lines))
    # the innermost call in the repository comes first
    assert view.file.text() == "draw.cpp:2" and view.calls.currentRow() == 1
    assert view.calls.count() == 3 and view.calls.isVisible()

    def click(row, how=qtbot.mouseClick):
        place = view.calls.visualItemRect(view.calls.item(row)).center()
        how(view.calls.viewport(), Qt.MouseButton.LeftButton, pos=place)

    click(2)
    qtbot.waitUntil(lambda: bool(view.code.lines) and "int main" in view.code.lines[0].text)
    assert view.file.text() == "main.cpp:2"
    view.open_current()
    click(1)
    click(1, qtbot.mouseDClick)
    assert opened == [("main.cpp", 2), ("draw.cpp", 2)]
    # there is nothing to see of a call in Windows
    click(0)
    click(0, qtbot.mouseDClick)
    assert view.calls.currentRow() == 1 and len(opened) == 2
    # everything is in the text that is copied
    text = view.current().as_text()
    assert all(call.as_text() in text for call in calls)
    opened_menus = menus("buildview")
    view.calls.customContextMenuRequested.emit(QPoint(20, 20))
    names = {action.text().split("\t")[0]: action for action in opened_menus[0].actions()}
    names["Copy calls"].trigger()
    assert QApplication.clipboard().text().splitlines() == [call.as_text() for call in calls]
    # another problem has no calls
    view.show_report(Report(str(tmp_path), problems=[Problem("error", "No", path="x.cpp", line=1)]))
    assert view.calls.isHidden() and view.calls.current() is None


def test_calls_are_kept_with_a_report(tmp_path):
    crash = Crash("app.exe", "Stack overflow", frames=(Frame("run", "C:/code/a.cpp", 4),))
    report = Report(str(tmp_path), problems=[crash.problem(tmp_path)])
    assert Report.load(json.loads(json.dumps(report.dump()))).problems == report.problems
