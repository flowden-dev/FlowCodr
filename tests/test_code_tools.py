"""Looking up names, review comments, comment removal and messages in a patch tab."""

import re
import zipfile

import pytest
from conftest import run
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication, QDialog, QMenu
from test_commit import make_patch
from test_mouse_flow import report
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from flowcodr import codetools, dialogs, inspector
from flowcodr.dialogs import CleanupDialog, ProblemDialog
from flowcodr.feedback import load_remarks
from flowcodr.patch import Patch
from flowcodr.review import TAB_COMPARE, TAB_LOG
from flowcodr.search import find_matches
from flowcodr.storage import Store
from flowcodr.window import KEYS, MainWindow

LEFT = Qt.MouseButton.LeftButton
HEADER = """#pragma once

class Hub {
public:
    // stores a value
    void record(int value);
    int total = 0;
};
"""
SOURCE = """#include "hub.hpp"

void Hub::record(int value) {
    total += value;
    puts("done");
}
"""
CALLER = '#include "hub.hpp"\n\nint main() {\n    Hub hub;\n    hub.record(1);\n    return 0;\n}\n'
NEW_HEADER = HEADER.replace("int value);", "int value, bool force);")
NEW_SOURCE = """#include "hub.hpp"

// keeps the newest value
void Hub::record(int value, bool force) {
    if (force)  // always wins
        total = 0;
    total += value;
    puts("done");
}
"""


@pytest.fixture
def hub(repo):
    files = {"hub.hpp": HEADER, "hub.cpp": SOURCE, "main.cpp": CALLER, "notes.txt": "record\n"}
    for name, text in files.items():
        (repo / name).write_text(text, newline="\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "hub")
    (repo / "hub.hpp").write_text(NEW_HEADER, newline="\n")
    (repo / "hub.cpp").write_text(NEW_SOURCE, newline="\n")
    (repo / "notes.txt").write_text("record\nmore\n", newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    return Patch.parse(raw, "sample.patch")


@pytest.fixture
def window(qtbot, tmp_path, repo, hub):
    window = make_window(qtbot, tmp_path, repo, hub)
    window.resize(1400, 860)
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


def show(qtbot, window, path):
    tab = window.current_tab()
    index = next(i for i, c in enumerate(tab.patch.files) if c.path == path)
    tab._select_file(index)
    qtbot.waitUntil(lambda: tab._current == index and tab._active_render is None, timeout=5000)
    wait_idle(qtbot, window)
    return tab


def spot(tab, needle, after=True):
    editor = tab.diff.right if after else tab.diff.left
    for row, line in enumerate(editor.lines):
        if needle in line.text:
            return row, line.text.index(needle)
    raise AssertionError(needle)


def answered(tab):
    page = tab.tools.inspectors.current()
    return page is not None and page.found is not None and not tab.tools._jobs


def look_up(qtbot, tab, what, needle, after=True, other=False):
    """Ask for a name of the comparison. The answer is on an inspector page."""
    row, column = spot(tab, needle, after)
    tab.tools.look_up(what, after, row, column + 1, other)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    return tab.tools.inspectors.current()


# names


def test_a_name_opens_an_inspector_behind_the_log(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "total +=")
    assert tab.tabs.currentWidget() is page
    assert tab.tabs.currentIndex() == TAB_LOG + 1
    assert tab.tabs.tabText(TAB_LOG + 1) == "total"
    assert page.found.declarations[0].signature == "int total = 0"
    assert page.code.lines[page.code.textCursor().blockNumber()].text.strip() == "int total = 0;"
    # Esc leads back to the comparison and the page stays
    qtbot.keyClick(page.code, Qt.Key.Key_Escape)
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert tab.current_change().path == "hub.cpp"
    qtbot.keyClick(window, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)
    assert tab.tabs.currentWidget() is page
    assert page.found.name == "total"


def test_every_question_from_the_comparison_gets_its_own_page(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    first = look_up(qtbot, tab, "declaration", "total +=")
    second = look_up(qtbot, tab, "references", "record")
    pages = tab.tools.inspectors
    assert pages.pages == [first, second]
    assert (first.found.name, second.found.name) == ("total", "record")
    # or it goes to the page that was used last
    tab.tabs.setCurrentWidget(first)
    third = look_up(qtbot, tab, "declaration", "record", other=True)
    assert third is first
    assert [step.found.name for step in first.steps] == ["total", "record"]
    assert [step.found.name for step in second.steps] == ["record"]
    assert tab.tabs.tabToolTip(TAB_LOG + 1).startswith("Inspector Hub::record (Alt+")


def test_pages_are_closed_one_by_one(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    pages = tab.tools.inspectors
    first = look_up(qtbot, tab, "declaration", "total +=")
    second = look_up(qtbot, tab, "declaration", "record")
    third = look_up(qtbot, tab, "references", "record")
    bar = tab.tabs.tabBar()
    close = bar.tabButton(tab.tabs.indexOf(second), bar.ButtonPosition.RightSide)
    qtbot.mouseClick(close, LEFT)
    assert pages.pages == [first, third]
    assert tab.tabs.currentWidget() is third
    qtbot.mouseClick(
        bar, Qt.MouseButton.MiddleButton, pos=bar.tabRect(tab.tabs.indexOf(third)).center()
    )
    assert pages.pages == [first]
    assert tab.tabs.currentWidget() is first
    # the hotkey closes the page, not the patch
    qtbot.keyClick(window, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    assert pages.pages == [] and pages.last is None
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert window.tab_count() == 1
    assert tab.tabs.count() == TAB_LOG + 1


def test_the_number_of_pages_has_a_limit(qtbot, window, monkeypatch):
    monkeypatch.setattr(inspector, "MAX_INSPECTORS", 2)
    tab = show(qtbot, window, "hub.cpp")
    look_up(qtbot, tab, "declaration", "total +=")
    last = look_up(qtbot, tab, "declaration", "record")
    assert look_up(qtbot, tab, "references", "total +=") is last
    assert len(tab.tools.inspectors.pages) == 2


def test_references_mark_what_the_patch_leaves_alone(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "references", "record")
    assert page.untouched_chip.text().strip() == "1 not changed"
    # it starts at the forgotten caller
    assert page.current().path == "main.cpp"
    page.untouched_chip.click()
    assert [u.path for u in page._references()] == ["main.cpp"]
    assert "1 more in comments and text" not in page.extra.text()
    # main.cpp is not part of the patch, so there is nothing to jump to
    assert not page.go_button.isEnabled()
    assert page.editor_button.isEnabled()


def test_a_key_switches_between_declaration_and_references(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "record")
    for key, mode in (
        (Qt.KeyboardModifier.ShiftModifier, "references"),
        (Qt.KeyboardModifier.NoModifier, "declaration"),
    ):
        qtbot.keyClick(page.code, Qt.Key.Key_F12, key)
        qtbot.waitUntil(lambda: answered(tab), timeout=10000)
        assert (page.mode, page.found.name) == (mode, "record")
    assert tab.tools.inspectors.pages == [page]
    # with Ctrl the same name goes on a page of its own
    control = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    qtbot.keyClick(page.code, Qt.Key.Key_F12, control)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert len(tab.tools.inspectors.pages) == 2
    assert tab.tools.inspectors.current().mode == "references"
    assert page.mode == "declaration"


def shown_code(qtbot, page):
    qtbot.waitUntil(lambda: bool(page.code.lines) and page.pages.currentIndex() == 0)


def follow(qtbot, tab, needle, what="declaration", other=False):
    """Look up a name inside the inspector, like a click with Ctrl."""
    page = tab.tools.inspectors.current()
    shown_code(qtbot, page)
    row = next(i for i, line in enumerate(page.code.lines) if needle in line.text)
    page.ask(what, row, page.code.lines[row].text.index(needle) + 1, other)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    return tab.tools.inspectors.current()


def test_following_names_and_back(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "total +=")
    assert follow(qtbot, tab, "Hub", "references") is page
    assert page.found.name == "Hub"
    page.back()
    qtbot.waitUntil(lambda: page.found.name == "total")
    # a keyword leads nowhere and keeps the place
    shown_code(qtbot, page)
    row = next(i for i, line in enumerate(page.code.lines) if "class Hub" in line.text)
    page.ask("declaration", row, 1)
    qtbot.waitUntil(lambda: "part of the language" in page.extra.text(), timeout=10000)
    assert page.found.name == "total"
    # a new page leaves this one as it is
    other = follow(qtbot, tab, "Hub", other=True)
    assert other is not page
    assert (page.found.name, other.found.name) == ("total", "Hub")


def arrows(page) -> tuple[bool, bool]:
    return page.back_button.isEnabled(), page.forward_button.isEnabled()


def test_every_page_keeps_its_own_history(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "references", "record")
    assert arrows(page) == (False, False)
    assert not page.history_button.isEnabled()
    page.list.setCurrentRow(page.list.count() - 1)
    row = page.list.currentRow()
    follow(qtbot, tab, "Hub")
    assert (page.found.name, page.mode) == ("Hub", "declaration")
    assert arrows(page) == (True, False)
    qtbot.mouseClick(page.back_button, LEFT)
    # the first name comes back as it was left
    assert (page.found.name, page.mode, page.list.currentRow()) == ("record", "references", row)
    assert arrows(page) == (False, True)
    qtbot.keyClick(page.list, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert page.found.name == "Hub"
    qtbot.mouseClick(page.code.viewport(), Qt.MouseButton.BackButton)
    assert page.found.name == "record"
    menu = page.history_button.menu()
    page._fill_history(menu)
    assert [action.text() for action in menu.actions()] == ["Hub", "Hub::record"]
    menu.actions()[0].trigger()
    assert page.found.name == "Hub"
    # another page starts with an empty history
    assert arrows(look_up(qtbot, tab, "declaration", "total +=")) == (False, False)


def test_a_word_without_a_name_keeps_the_way_back(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "record")
    row, column = spot(tab, "void")
    tab.tools.look_up("declaration", True, row, column + 1, True)
    qtbot.waitUntil(lambda: not tab.tools._jobs and not page.searching(), timeout=10000)
    assert page.found.name == "record"
    assert "part of the language" in page.extra.text()


def test_the_list_keeps_its_width(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "references", "record")
    page.body.moveSplitter(280, 1)
    width = page.body.sizes()[0]
    assert abs(width - 280) < 5
    assert abs(look_up(qtbot, tab, "references", "total +=").body.sizes()[0] - width) < 5
    qtbot.waitUntil(window.idle, timeout=10000)
    # also after a restart
    again = MainWindow(Store(window.store.folder), "")
    qtbot.addWidget(again)
    assert again.place("inspector", 1) == (width,)


def test_a_new_check_looks_the_names_up_again(qtbot, window, repo):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "references", "record")
    before = page.found
    text = (repo / "main.cpp").read_text().replace("    hub.record(1);", "    hub.record(1);\n" * 2)
    (repo / "main.cpp").write_text(text, newline="\n")
    tab.check()
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: not tab.tools._jobs, timeout=10000)
    assert tab.tools.inspectors.pages == [page]
    tab.tabs.setCurrentWidget(page)
    qtbot.waitUntil(lambda: len(page.found.references) > len(before.references), timeout=10000)
    assert [step.found.name for step in page.steps] == ["record"]


def test_right_click_menus_offer_the_other_place(qtbot, window, monkeypatch):
    shown = []

    class Menu(QMenu):
        def exec(self, *_):
            shown.append([action.text().split("\t")[0] for action in self.actions()])

    for module in (codetools, inspector):
        monkeypatch.setattr(module, "QMenu", Menu)
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "record")
    tab.tools._menu(True, row, column + 1, QPoint())
    page = look_up(qtbot, tab, "declaration", "record")
    shown_code(qtbot, page)
    page._menu(0, 1, QPoint())
    tab.tools._menu(True, row, column + 1, QPoint())
    names = ["Show declaration", "Find references"]
    assert [menu[:2] for menu in shown] == [names] * 3
    assert "Declaration in last inspector" not in shown[0]
    assert shown[1][3:5] == ["Declaration in new tab", "References in new tab"]
    assert shown[2][3:5] == ["Declaration in last inspector", "References in last inspector"]


def test_enter_jumps_to_the_place_in_the_comparison(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "total +=")
    qtbot.keyClick(page.code, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: tab.current_change().path == "hub.hpp", timeout=5000)
    qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=5000)
    assert "total" in tab.diff.right.lines[tab.diff.focus_row()].text
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert tab.tools.inspectors.pages == [page]


def test_search_in_the_file_of_an_inspector(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "total +=")
    shown_code(qtbot, page)
    qtbot.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert page.find_text.isVisible()
    qtbot.keyClicks(page.find_text, "public")
    assert page.code.textCursor().selectedText() == "public"
    qtbot.keyClicks(page.find_text, "x")
    assert page.find_text.property("missing")
    qtbot.keyClick(page.find_text, Qt.Key.Key_Escape)
    assert not page.find_text.isVisible()
    assert tab.tabs.currentWidget() is page


def test_name_from_a_library(qtbot, window, repo):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "puts")
    assert not page.found.declarations
    assert "not declared in" in page.message.text()


def plain(text: str) -> str:
    return re.sub(r"<[^>]*>", "", text)


def test_ctrl_click_and_hover(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    row, column = spot(tab, "record")
    point = editor.viewport().mapFromGlobal(editor.word_area(row, column + 1).center())
    hover = tab.tools.hover
    hover._spot = (editor, row, editor.word(row, column + 1))
    hover._ask = lambda row, column: tab.tools._place(True, row, column)
    hover._rested()
    qtbot.waitUntil(lambda: hover.card is not None and hover.card.isVisible(), timeout=8000)
    assert plain(hover.card.code.text()) == "void Hub::record(int value, bool force)"
    assert hover.card.was.text() == "void Hub::record(int value)"
    assert "keeps the newest value" in hover.card.doc.text()
    qtbot.waitUntil(lambda: hover.card.uses.text() == "1 use in 1 file", timeout=8000)
    qtbot.mouseClick(editor.viewport(), LEFT, Qt.KeyboardModifier.ControlModifier, point)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert not hover.card.isVisible()
    page = tab.tools.inspectors.current()
    assert page.found.name == "record"
    # the card works in the inspector as well
    shown_code(qtbot, page)
    row = next(i for i, line in enumerate(page.code.lines) if "total" in line.text)
    column = page.code.lines[row].text.index("total")
    hover._spot = (page.code, row, page.code.word(row, column + 1))
    hover._ask = page.place_of
    hover._rested()
    qtbot.waitUntil(lambda: hover.card.isVisible(), timeout=8000)
    assert plain(hover.card.code.text()) == "int Hub::total = 0"


def test_shortcuts_reach_the_code(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "total +=")
    editor = tab.diff.right
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(row).position() + column + 2)
    editor.setTextCursor(cursor)
    editor.setFocus()
    tab.tools.ask("references")
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert tab.tools.inspectors.current().found.name == "total"
    # from another page the first press only brings the code back
    tab.tabs.setCurrentIndex(TAB_LOG)
    tab.tools.ask("references")
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert len(tab.tools.inspectors.pages) == 1


def test_files_without_names_say_so(qtbot, window):
    tab = show(qtbot, window, "notes.txt")
    assert not tab.diff.right.has_names
    tab.tools.ask("declaration")
    assert "works in code files only" in tab.status_label.text()


def test_the_inspector_stays_after_the_apply(qtbot, window, repo):
    tab = show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "references", "record")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    assert tab.tools.inspectors.pages == [page]
    assert page.found.name == "record"
    # names still work
    assert look_up(qtbot, tab, "declaration", "record").found.declarations


def test_a_search_ends_when_files_are_written(qtbot, window, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "record")
    tab.tools.look_up("references", True, row, column + 1)
    page = tab.tools.inspectors.current()
    assert page.searching()
    tab.tools.stop()
    assert not page.searching()
    assert "being written" in page.message.text()
    qtbot.waitUntil(window.idle, timeout=10000)


def test_closing_the_patch_during_a_search(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "record")
    tab.tools.look_up("references", True, row, column + 1)
    window.close_tab(tab)
    qtbot.waitUntil(lambda: window.tab_count() == 0 and window.idle(), timeout=10000)
    qtbot.wait(50)


def test_closing_an_inspector_during_a_search(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "record")
    tab.tools.look_up("references", True, row, column + 1)
    tab.tools.inspectors.close(tab.tools.inspectors.current())
    qtbot.waitUntil(window.idle, timeout=10000)
    qtbot.wait(50)
    assert tab.tabs.count() == TAB_LOG + 1


def test_bar_names_the_function(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total +=")
    tab.diff.right.goto(row)
    bar = tab.diff.scope_bars[1]
    tab.diff.right.verticalScrollBar().setValue(row)
    qtbot.wait(30)
    names = [s.short for s in tab.diff.rendered.outlines[1]]
    assert names == ["record"]
    assert bar.isVisibleTo(tab.diff)


# review comments


def select(tab, needle, after=True):
    row, column = spot(tab, needle, after)
    editor = tab.diff.right if after else tab.diff.left
    cursor = QTextCursor(editor.document().findBlockByNumber(row))
    cursor.movePosition(QTextCursor.MoveOperation.Right, n=column)
    cursor.movePosition(
        QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, len(needle)
    )
    editor.setTextCursor(cursor)
    return editor, row


def highlighted(editor) -> list[str]:
    return [selection.cursor.selectedText() for selection in editor.extraSelections()]


def test_an_annotation_leads_back_to_the_marked_code(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor, row = select(tab, "total = 0")
    window.current_tab().tools.ask_remark()
    popup = tab.tools._remark_popup
    # the code is marked while the text is written
    assert highlighted(editor) == ["total = 0"]
    popup.editor.setPlainText("start with one?")
    popup.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert highlighted(editor) == []
    (remark,) = tab.tools.remarks
    assert remark.marked == "total = 0" and remark.line == remark.last
    show(qtbot, window, "notes.txt")
    tab.tools._go_to_remark(tab.tools.remarks[0])
    qtbot.waitUntil(lambda: highlighted(tab.diff.right) == ["total = 0"], timeout=10000)
    assert tab.current_change().path == "hub.cpp"
    first, last = tab.diff.right.visible_rows()
    assert first <= row <= last
    # it comes back from the database with the same place
    window.save_later(lambda: None)
    window.writer.settle()
    assert load_remarks(window.store.remarks(tab.patch.digest)) == [remark]


def test_an_annotation_on_whole_and_on_empty_lines(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    empty = next(i for i, x in enumerate(editor.lines) if x.number and not x.text.strip())
    editor.setTextCursor(QTextCursor(editor.document().findBlockByNumber(empty)))
    tab.tools.write_remark(True, empty)
    tab.tools._remark_popup.editor.setPlainText("something is missing here")
    tab.tools._remark_popup.close()
    (remark,) = tab.tools.remarks
    assert (remark.code.strip(), remark.start, remark.end) == ("", -1, -1)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    tab.tools._go_to_remark(tab.tools.remarks[0])
    (mark,) = editor.extraSelections()
    full = QTextFormat.Property.FullWidthSelection
    assert mark.cursor.blockNumber() == empty and mark.format.boolProperty(full)
    tab.tools.copy_remarks()
    text = QApplication.clipboard().text()
    assert '<target empty="true"/>' in text and "<lines_before>" in text
    # a line that is marked from its first to its last character is meant as a whole
    tab.tools._remove(remark)
    text = "total = 0;"
    line = editor.lines[spot(tab, text)[0]].text.strip()
    editor, row = select(tab, line)
    tab.tools.write_remark(True, row)
    tab.tools._remark_popup.editor.setPlainText("whole")
    tab.tools._remark_popup.close()
    assert tab.tools.remarks[0].marked == ""


def test_the_format_is_chosen_and_kept(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    tab.tools.write_remark(True, spot(tab, "total = 0;")[0])
    tab.tools._remark_popup.editor.setPlainText("why this?")
    tab.tools._remark_popup.close()
    tab.tools.show_remarks(tab.remarks_button)
    popup = tab.tools._list_popup
    # the format is in sight, with a picture for each
    assert popup.form_box.currentText() == "For agents" and popup.form_box.isVisible()
    assert not popup.form_box.itemIcon(0).isNull() and not popup.form_box.itemIcon(1).isNull()
    popup.form_box.setCurrentIndex(1)
    popup.form_box.activated.emit(1)
    assert popup.isVisible() and window.annotation_format == "readable"
    popup.copy_button.click()
    text = QApplication.clipboard().text()
    assert text.startswith("1. hub.cpp, line 6\n") and text.endswith("   why this?\n")
    # the button and the hotkey use it from now on
    QApplication.clipboard().clear()
    qtbot.keyClick(
        window,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    assert QApplication.clipboard().text() == text
    window.writer.settle()
    assert window.store.get("annotation_format") == "readable"
    tab.tools.show_remarks(tab.remarks_button)
    assert tab.tools._list_popup.form_box.currentText() == "For people"


# search


def test_the_search_goes_through_all_files(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    qtbot.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert not tab.find_all_button.isChecked() and tab.find_all_button.isVisible()
    assert tab.find_text.placeholderText() == "Find in file"
    shift = Qt.KeyboardModifier.ShiftModifier
    qtbot.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier | shift)
    assert tab.find_all_button.isChecked()
    assert tab.find_text.placeholderText() == "Find in all files"
    tab.find_text.setText("RECORD")
    seen = []

    def enter(modifier=Qt.KeyboardModifier.NoModifier):
        before = tab.find_text.note
        qtbot.keyClick(tab.find_text, Qt.Key.Key_Return, modifier)
        qtbot.waitUntil(
            lambda: (
                tab.find_text.note != before
                and window.idle()
                and tab._active_render is None
                and not tab.tools._jobs
            ),
            timeout=10000,
        )
        seen.append((tab.current_change().path, tab.find_text.note))
        assert highlighted(tab.diff.right) + highlighted(tab.diff.left) != []
        # typing goes on in the field
        assert QApplication.focusWidget() is tab.find_text

    enter()
    count = int(seen[0][1].split(" / ")[1])
    # it starts where the reader is
    assert count > 2 and seen[0][0] == "hub.cpp"
    for _ in range(count - 1):
        enter()
    assert {path for path, _ in seen} == {"hub.cpp", "hub.hpp", "notes.txt"}
    assert len({number for _, number in seen}) == count
    enter()
    assert seen[-1] == seen[0]
    enter(shift)
    assert seen[-1] == seen[-3]
    tab.find_text.setText("nothing like it")
    assert tab.find_text.note == ""
    qtbot.keyClick(tab.find_text, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: tab.find_text.property("missing"), timeout=10000)
    window.writer.settle()
    assert window.store.get("find_in_all") is True


def test_the_search_in_one_file_counts_too(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    tab.focus_find()
    tab.find_text.setText("total")
    seen = []
    for _ in range(12):
        before = tab.find_text.note
        qtbot.keyClick(tab.find_text, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda before=before: tab.find_text.note != before, timeout=10000)
        assert tab.current_change().path == "hub.cpp"
        if tab.find_text.note in seen:
            break
        seen.append(tab.find_text.note)
    assert len(seen) == int(seen[0].split(" / ")[1]) > 1
    assert window.notice.text() == "First match"
    # another file is searched anew
    show(qtbot, window, "hub.hpp")
    qtbot.keyClick(tab.find_text, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: tab._hits is not None and tab._hits[0][1] == tab._current, timeout=9000)
    assert tab.current_change().path == "hub.hpp"


def test_removed_lines_are_found_once_and_in_order(window):
    tab = window.current_tab()
    hits = find_matches(tab.tools.workspace(), tab.patch, "record")
    for path in {hit.path for hit in hits}:
        lines = [hit.line for hit in hits if hit.path == path and hit.after]
        assert lines == sorted(lines)
    places = [(h.path, h.line, h.after, h.column) for h in hits]
    assert len(places) == len(set(places))
    # a line that did not change is only found in the new version
    old = tab.tools.workspace().before["hub.cpp"].decode().split("\n")
    new = tab.tools.workspace().after["hub.cpp"].decode().split("\n")
    assert all(old[h.line - 1] not in new for h in hits if h.path == "hub.cpp" and not h.after)


def test_comments_are_written_copied_and_kept(qtbot, window, tmp_path, repo):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    assert not tab.remarks_button.isEnabled()
    tab.tools.write_remark(True, row)
    popup = tab.tools._remark_popup
    popup.editor.setPlainText("why this?")
    qtbot.keyClick(popup.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert len(tab.tools.remarks) == 1
    remark = tab.tools.remarks[0]
    assert (remark.path, remark.line, remark.scope) == ("hub.cpp", 6, "Hub::record")
    assert row in tab.diff.right.remarks
    assert tab.copy_remarks_button.isVisible()
    tab.tools.copy_remarks()
    text = QApplication.clipboard().text()
    assert text.startswith('<annotations count="1" patch="sample.patch" repository="')
    assert '<annotation id="1" file="hub.cpp" lines="6" version="patched"' in text
    assert "total = 0;" in text.split("<target>")[1].split("</target>")[0]
    assert "<note>\nwhy this?\n</note>" in text
    # they are back after the patch was closed
    window.close_tab(tab)
    window.open_path(str(tmp_path / "sample.patch"))
    again = ready(qtbot, window)
    assert [r.text for r in again.tools.remarks] == ["why this?"]


def test_comment_on_several_lines_and_on_removed_code(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    first, _ = spot(tab, "if (force)")
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(first).position())
    cursor.setPosition(
        editor.document().findBlockByNumber(first + 1).position() + 3,
        cursor.MoveMode.KeepAnchor,
    )
    editor.setTextCursor(cursor)
    tab.tools.write_remark(True, first)
    tab.tools._remark_popup.editor.setPlainText("both")
    tab.tools._remark_popup.close()
    assert (tab.tools.remarks[0].line, tab.tools.remarks[0].last) == (5, 6)
    row, _ = spot(tab, "void Hub::record(int value) {", after=False)
    tab.tools.write_remark(False, row)
    tab.tools._remark_popup.editor.setPlainText("old one")
    tab.tools._remark_popup.close()
    old = next(r for r in tab.tools.remarks if not r.after)
    assert (old.line, old.where) == (3, "old line 3")


def test_escape_keeps_no_comment_and_delete_removes_one(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    tab.tools.write_remark(True, row)
    qtbot.keyClicks(tab.tools._remark_popup.editor, "no")
    qtbot.keyClick(tab.tools._remark_popup.editor, Qt.Key.Key_Escape)
    assert not tab.tools.remarks
    tab.tools.write_remark(True, row)
    tab.tools._remark_popup.editor.setPlainText("yes")
    tab.tools._remark_popup.close()
    assert len(tab.tools.remarks) == 1
    tab.tools.write_remark(True, row)
    assert tab.tools._remark_popup.editor.toPlainText() == "yes"
    tab.tools._remark_popup._delete()
    assert not tab.tools.remarks
    assert not tab.diff.right.remarks


# comments the patch adds


def choose(monkeypatch, seen=None):
    def accept(dialog):
        if seen is not None:
            seen.append([item.path for item in dialog.found])
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(CleanupDialog, "exec", accept)


def test_new_comments_leave_the_whole_patch_and_come_back(
    qtbot, window, tmp_path, repo, monkeypatch
):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    tab.tools.write_remark(True, row)
    tab.tools._remark_popup.editor.setPlainText("why?")
    tab.tools._remark_popup.close()
    tab.ack.setChecked(True)
    before = (tmp_path / "sample.patch").read_bytes()
    seen = []
    choose(monkeypatch, seen=seen)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2 comments" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    assert seen == [["hub.cpp"]]
    saved = (tmp_path / "sample.patch").read_bytes()
    assert b"newest value" not in saved
    assert b"always wins" not in saved
    assert b"// stores a value" in saved
    assert not tab.ack.isChecked()
    assert tab.current_change().path == "hub.cpp"
    # the review comment moved up with its line
    assert [(r.line, r.text) for r in tab.tools.remarks] == [(5, "why?")]
    assert tab.status.action.isVisible()
    qtbot.mouseClick(tab.status.action, LEFT)
    qtbot.waitUntil(lambda: "Patch restored" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    assert (tmp_path / "sample.patch").read_bytes() == before
    assert [r.line for r in tab.tools.remarks] == [6]
    assert not run(repo, "status", "--porcelain")


def test_no_new_comments_is_said_plainly(qtbot, window, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    choose(monkeypatch)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "No removable comments" in tab.status_label.text(), timeout=10000)


def test_new_comments_leave_one_file_only(qtbot, tmp_path, repo, monkeypatch):
    def change():
        (repo / "hello.cpp").write_text("int main() {\n    // first\n    return 2;\n}\n")
        (repo / "other.cpp").write_text("// second\nint other = 1;\n")

    window = make_window(qtbot, tmp_path, repo, Patch.parse(make_patch(repo, change), "a.patch"))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    tab._select_file(tab.index_of("other.cpp"))
    wait_idle(qtbot, window)
    seen = []
    choose(monkeypatch, seen)
    qtbot.mouseClick(tab.cleanup_file_button, LEFT)
    qtbot.waitUntil(lambda: "Removed 1 comment" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    assert seen == [["other.cpp"]]
    assert b"second" not in tab.patch.data and b"first" in tab.patch.data
    qtbot.mouseClick(tab.cleanup_file_button, LEFT)
    qtbot.waitUntil(lambda: "in this file" in tab.status_label.text(), timeout=10000)


def test_cleanup_inside_a_zip_only_changes_this_patch(qtbot, tmp_path, repo, hub, monkeypatch):
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("__README.html", "report")
        bundle.writestr("sample.patch", hub.data)
        bundle.writestr("changed-files/hub.cpp", NEW_SOURCE)
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = MainWindow(store, str(archive))
    qtbot.addWidget(window)
    window.show()
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    choose(monkeypatch)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2" in tab.status_label.text(), timeout=10000)
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read("__README.html") == b"report"
        assert b"newest value" not in bundle.read("sample.patch")
        assert b"newest value" not in bundle.read("changed-files/hub.cpp")


# messages for Claude


def test_patch_that_does_not_fit_offers_the_message(qtbot, tmp_path, repo, patch):
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 7;\n}\n")
    window = make_window(qtbot, tmp_path, repo, patch)
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=10000)
    tab = window.current_tab()
    tab.repos.setCurrentIndex(tab.repos.findData(str(repo)))
    tab.check()
    wait_idle(qtbot, window)
    assert tab.review is None
    assert tab.status.action.isVisible()
    assert tab.status.action.text().strip() == "Copy for Claude"
    qtbot.mouseClick(tab.status.action, LEFT)
    qtbot.waitUntil(lambda: "Message copied" in tab.status_label.text(), timeout=10000)
    text = QApplication.clipboard().text()
    assert "does not fit my repository" in text
    assert "return 7;" in text
    # it can be copied again with the button
    QApplication.clipboard().clear()
    wait_idle(qtbot, window)
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: "return 7;" in QApplication.clipboard().text(), timeout=10000)


def test_build_error_from_the_clipboard_is_filled_in(qtbot, window, repo, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    QApplication.clipboard().setText(f"{repo}\\hub.cpp(6,9): error C2065: bad")
    filled = []

    def accept(dialog):
        filled.append(dialog.text())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ProblemDialog, "exec", accept)
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: "1 code excerpt" in tab.status_label.text(), timeout=10000)
    assert "C2065" in filled[0]
    text = QApplication.clipboard().text()
    assert "## `hub.cpp` (changed by the patch)" in text
    assert "I have not applied it yet" in text


def test_nothing_is_copied_when_the_problem_is_cancelled(qtbot, window, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    QApplication.clipboard().setText("shopping list")
    monkeypatch.setattr(ProblemDialog, "exec", lambda d: d.text() and QDialog.DialogCode.Accepted)
    tab.copy_for_agent()
    wait_idle(qtbot, window)
    assert QApplication.clipboard().text() == "shopping list"


def test_palette_follows_the_state(qtbot, tmp_path, repo, hub):
    report(tmp_path)
    window = make_window(qtbot, tmp_path, repo, hub)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    for button in (tab.remark_button, tab.cleanup_file_button, tab.cleanup_button):
        assert button.isEnabled()
        assert button.toolTip()
        assert not button.icon().isNull()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    # an applied patch cannot be changed any more
    assert not tab.cleanup_button.isEnabled() and not tab.cleanup_file_button.isEnabled()
    assert tab.remark_button.isEnabled()
    assert KEYS["cleanup"] in tab.cleanup_button.toolTip()


def test_dialogs_fit_a_small_screen(qtbot, window):
    from flowcodr import cleanup

    tab = show(qtbot, window, "hub.cpp")
    items = cleanup.find(tab.review)
    dialog = dialogs.CleanupDialog(tab, items)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.width() <= 900
    assert dialog.height() <= 640
    assert sum(len(c) for c in dialog.chosen().values()) == 2
    for i in range(dialog.tree.topLevelItemCount()):
        dialog.tree.topLevelItem(i).setCheckState(0, Qt.CheckState.Unchecked)
    assert not dialog.chosen()
    assert not dialog.remove.isEnabled()
    assert dialog.mapToGlobal(QPoint(0, 0)) is not None
