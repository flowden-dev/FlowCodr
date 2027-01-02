"""What the review finds out, from the patch to the screen."""

import threading
from dataclasses import replace

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication
from test_commit import make_patch
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from flowcodr import helpers
from flowcodr.components import FileDelegate
from flowcodr.moved import Moves
from flowcodr.patch import Patch
from flowcodr.rules import Rule
from flowcodr.study import QUICK_BYTES, Work, changed_files, quick, studied
from flowcodr.triage import RISKY, Order

LEFT = Qt.MouseButton.LeftButton
AVERAGE = """double average(const Values& values) {
    double sum = 0;
    for (const double value : values)
        sum += value;
    return values.empty() ? 0 : sum / values.size();
}
"""
HUB = f"""#include "hub.h"

bool record(int channel, double value) {{
    if (channel < 0)
        return false;
    store(channel, value);
    return true;
}}

{AVERAGE}
void reset() {{
    clear();
}}
"""
FILTER = '#include "filter.h"\n\nvoid smooth() {\n    run();\n}\n'
FILES = {
    "README.md": "# Hub\n",
    "src/a_filter.cpp": FILTER,
    "src/hub.cpp": HUB,
    "src/main.cpp": "int main() {\n    return 0;\n}\n",
    "tests/test_hub.cpp": "TEST(Hub, Runs) {\n}\n",
}


@pytest.fixture
def scaled(repo):
    """A patch with a check that is gone, code that moved, and a comment against the rules."""
    for path, text in FILES.items():
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_text(text)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "files")

    def change():
        hub = HUB.replace("    if (channel < 0)\n        return false;\n", "").replace(
            f"{AVERAGE}\n", ""
        )
        hub = hub.replace("    store(", "    // keep it; the filter needs it\n    store(")
        (repo / "src/hub.cpp").write_text(hub)
        (repo / "src/a_filter.cpp").write_text(f"{FILTER}\n{AVERAGE}")
        (repo / "src/main.cpp").write_text("int main() {\n    return 1;\n}\n")
        (repo / "README.md").write_text("# Hub\n\nScales.\n")
        (repo / "tests/test_hub.cpp").write_text("TEST(Hub, Runs) {\n    run();\n}\n")

    return Patch.parse(make_patch(repo, change), "scaled.patch")


@pytest.fixture
def tab(qtbot, tmp_path, repo, scaled):
    window = make_window(qtbot, tmp_path, repo, scaled)
    window.resize(1400, 900)
    found = ready(qtbot, window)
    settle(qtbot, window)
    return found


def settle(qtbot, window):
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: not window.current_tab().study.running(), timeout=10_000)
    wait_idle(qtbot, window)


def names(tab):
    return [tab.patch.files[i].path.rsplit("/", 1)[-1] for i in tab.files.shown()]


def heads(tab):
    rows = [tab.files.topLevelItem(i) for i in range(tab.files.topLevelItemCount())]
    return [item.text(0) for item in rows if item.data(0, Qt.ItemDataRole.UserRole) is None]


def test_the_risky_file_is_first_and_open(tab):
    assert names(tab) == ["hub.cpp", "a_filter.cpp", "main.cpp", "test_hub.cpp", "README.md"]
    assert heads(tab) == ["Important", "Code", "Tests", "Docs"]
    assert tab.current_change().path == "src/hub.cpp"
    item = tab.files.item_of(tab._current)
    assert "Check removed, line 4 before the patch" in item.toolTip(0)
    assert "1 against your rules" in item.toolTip(0)
    assert not tab.files.grab().isNull()


def test_the_way_through_the_files_follows_the_list(qtbot, tab):
    window = tab.window()
    seen = []
    for _ in names(tab):
        seen.append(tab.current_change().path.rsplit("/", 1)[-1])
        tab.step_file(1)
        settle(qtbot, window)
    assert seen == names(tab) and tab.current_change().path == "src/hub.cpp"


def test_a_heading_never_covers_the_chosen_file(qtbot, tab):
    files = tab.files
    files.setFixedHeight(130)
    QApplication.processEvents()
    bar = files.verticalScrollBar()

    def room():
        """Above the chosen file, where the heading of its section stands."""
        return files.visualItemRect(files.currentItem()).top()

    assert bar.maximum() > 0
    for _ in range(4):
        qtbot.keyClick(files, Qt.Key.Key_Down)
    assert files.currentItem() is files.item_of(files.shown()[-1]) and bar.value() > 0
    for _ in range(4):
        qtbot.keyClick(files, Qt.Key.Key_Up)
        assert room() >= FileDelegate.HEAD
    assert bar.value() == 0
    # the results of the study sort the list again, below the eyes of the user
    found = tab.study.study
    files._sections = ()
    bar.setValue(bar.maximum())
    files.setCurrentItem(files.item_of(files.shown()[0]))
    bar.setValue(FileDelegate.HEAD)
    files.show_study(found, Order())
    assert room() >= FileDelegate.HEAD


def test_the_order_is_there_from_the_beginning(scaled):
    """Before the repository is found only the patch is known, and that is enough here."""
    first = quick(scaled, Order())
    assert first.sections[0][0] == RISKY and [name for name, _ in first.sections][1:] == [
        "code",
        "tests",
        "docs",
    ]
    assert quick(scaled, Order()) is first


def test_a_huge_patch_is_only_sorted_by_names_at_first(scaled, monkeypatch):
    monkeypatch.setattr("flowcodr.study.QUICK_BYTES", 10)
    found = quick(replace(scaled, name="other"), Order(always="docs"))
    assert RISKY not in dict(found.sections) and "code" in dict(found.sections)
    assert QUICK_BYTES > 1024


def test_code_that_moved_steps_back(qtbot, tab):
    window, view = tab.window(), tab.diff
    gone = view.left.dimmed
    # with the empty lines around it
    assert len(gone) >= 6 and {text for text in gone.values()} >= {"Moved to a_filter.cpp, line 7"}
    assert not view.right.dimmed
    tab._select_file(tab.index_of("src/a_filter.cpp"))
    settle(qtbot, window)
    texts = [view.right.lines.text_of(row) for row in sorted(view.right.dimmed)]
    assert [text for text in texts if text] == AVERAGE.splitlines()
    row = next(r for r in sorted(view.right.dimmed) if view.right.lines.text_of(r))
    assert view.right.told(row) == "Moved from hub.cpp, line 10"
    assert tab.study.other_place(True, view.right.lines.numbers[row]) == ("src/hub.cpp", 10)
    assert tab.study.other_place(True, 1) is None
    assert not view.grab().isNull()
    # the mark beside the scroll bar steps back with it
    assert {color for _, color in view.right.overview._marks()} == {"quiet"}
    window.moved_code = Moves(on=False)
    tab.study.settings_changed()
    settle(qtbot, window)
    assert not view.right.dimmed


def test_next_change_leaves_moved_code_out_when_asked_to(qtbot, tab):
    window, view = tab.window(), tab.diff
    assert len(view.changes) == 2 and view.quiet == {1}
    assert not view.at_edge(1)
    window.moved_code = Moves(skip=True)
    tab.study.settings_changed()
    settle(qtbot, window)
    assert view.at_edge(1) and tab._current in tab._reviewed, "nothing is left to see here"
    assert tab.next_change.text().strip() == "Next file"


def test_a_broken_rule_is_marked_and_named(qtbot, tab):
    editor = tab.diff.right
    ((row, flags),) = [(r, f) for r, f in editor.flags.items() if f[0].sign == "flag"]
    text = editor.lines.text_of(row)
    assert text[flags[0].start : flags[0].start + flags[0].length] == "it;"
    assert editor.told(row, flags[0].start).startswith("Semicolon in comment")
    assert editor.told(row, 0) == ""
    assert tab.findings_button.count == 1 and tab.findings_button.isEnabled()
    shown = []
    from flowcodr import widgets

    class Tips:
        showText = staticmethod(lambda *args: shown.append(args[1]))

    before, widgets.QToolTip = widgets.QToolTip, Tips
    try:
        area = editor.word_area(row, flags[0].start)
        spot = editor.viewport().mapFromGlobal(area.center())
        event = QHelpEvent(QHelpEvent.Type.ToolTip, spot, area.center())
        QApplication.sendEvent(editor.viewport(), event)
    finally:
        widgets.QToolTip = before
    assert shown and shown[0].startswith("Semicolon in comment")


def test_a_risk_is_marked_where_it_is(tab):
    flags = tab.diff.left.flags
    ((row, (flag,)),) = flags.items()
    assert tab.diff.left.lines.numbers[row] == 4 and flag.text == "Check removed"
    assert flag.sign == "alert" and tab.diff.left.told(row) == "Check removed"


def test_the_list_of_findings(qtbot, tab):
    window = tab.window()
    tab._select_file(tab.index_of("README.md"))
    settle(qtbot, window)
    qtbot.mouseClick(tab.findings_button, LEFT)
    popup = tab.study._popup
    assert popup.list.count() == 1 and not popup.grab().isNull()
    popup.list.itemClicked.emit(popup.list.item(0))
    settle(qtbot, window)
    assert tab.current_change().path == "src/hub.cpp"
    assert tab.diff.right.textCursor().selectedText() == "it;"


def test_findings_become_annotations(qtbot, tab):
    qtbot.mouseClick(tab.findings_button, LEFT)
    tab.study._popup.annotate_button.click()
    (remark,) = tab.tools.remarks
    assert remark.path == "src/hub.cpp" and remark.text.startswith("Semicolon in comment: ")
    assert "keep it; the filter" in remark.code
    assert tab.study.annotate(tab.study.findings()) == 0, "not twice"
    assert len(tab.tools.remarks) == 1


def test_annotating_a_marked_line_begins_with_its_advice(qtbot, tab):
    row = next(r for r, f in tab.diff.right.flags.items() if f[0].sign == "flag")
    tab.tools.write_remark(True, row)
    popup = tab.tools._remark_popup
    assert popup.editor.toPlainText().startswith("Semicolon in comment")
    popup.cancel()
    assert not tab.tools.remarks


def test_the_next_finding_by_hotkey(qtbot, tab):
    window = tab.window()
    window.own_rules = (Rule("Return", "return [01];", files="*.cpp"), *window.own_rules)
    tab.study.settings_changed()
    settle(qtbot, window)
    places = tab.study.findings()
    assert [(tab.patch.files[i].path, f.rule) for i, f in places] == [
        ("src/hub.cpp", "Semicolon in comment"),
        ("src/main.cpp", "Return"),
    ]
    tab.step_file(1)
    settle(qtbot, window)
    tab.next_finding()
    settle(qtbot, window)
    assert tab.current_change().path == "src/main.cpp"
    tab.next_finding()
    settle(qtbot, window)
    assert tab.current_change().path == "src/hub.cpp"
    window.own_rules = ()
    tab.study.settings_changed()
    settle(qtbot, window)
    assert not tab.findings_button.isEnabled()
    tab.next_finding()
    tab.study.show_list(tab.findings_button)


def test_a_section_is_marked_in_one_go(qtbot, tab, menus):
    opened = menus("review")
    head = next(h for h, _ in tab.files._heads if h.text(0) == "Code")
    point = tab.files.visualItemRect(head).center()
    assert tab.files.index_at(point) == -1 and len(tab.files.section_at(point)) == 2
    tab._file_menu(point)
    action = opened[0].actions()[0]
    assert action.text() == "Mark all as reviewed"
    action.trigger()
    code = tab.files.section_at(point)
    assert set(code) <= tab._reviewed
    tab._file_menu(point)
    opened[1].actions()[0].trigger()
    assert not set(code) & tab._reviewed
    # a click on the line itself chooses nothing
    before = tab._current
    qtbot.mouseClick(tab.files.viewport(), LEFT, pos=point)
    assert tab._current == before


def test_a_click_on_the_sign_of_a_file_still_works(qtbot, tab):
    index = tab.index_of("README.md")
    rect = tab.files.visualItemRect(tab.files.item_of(index))
    qtbot.mouseClick(tab.files.viewport(), LEFT, pos=rect.topLeft() + QPoint(12, 14))
    assert index in tab._reviewed


def test_searching_hides_empty_sections(tab):
    tab.file_filter.setText("hub")
    assert names(tab) == ["hub.cpp", "test_hub.cpp"]
    assert [h.text(0) for h, _ in tab.files._heads if not h.isHidden()] == ["Important", "Tests"]
    tab.files.reveal(tab.index_of("README.md"))
    assert names(tab)[-1] == "README.md" and not tab.files._heads[-1][0].isHidden()
    tab.file_filter.setText("")
    assert len(names(tab)) == 5


def test_other_settings_arrange_the_list_again_and_keep_the_file(qtbot, tab):
    window = tab.window()
    tab._select_file(tab.index_of("src/main.cpp"))
    settle(qtbot, window)
    window.review_order = Order(sections=False, risky=False)
    tab.study.settings_changed()
    settle(qtbot, window)
    assert heads(tab) == [] and tab.files.shown() == list(range(5))
    assert tab.current_change().path == "src/main.cpp"
    assert tab.files.currentItem() is tab.files.item_of(tab._current)


def test_the_line_of_a_section_stays_in_sight(qtbot, tab):
    files = tab.files
    files.setFixedHeight(120)
    QApplication.processEvents()
    assert files.pinned() is None
    bar = files.verticalScrollBar()
    bar.setValue(20)
    row, shift = files.pinned()
    assert row.text == "Important" and shift == 0
    assert not files.grab().isNull()
    code = next(h for h, _ in files._heads if h.text(0) == "Code")
    bar.setValue(bar.value() + files.visualItemRect(code).top() - 10)
    row, shift = files.pinned()
    assert row.text == "Important" and shift < 0, "the next one pushes it out"


def test_one_kind_of_file_needs_no_line(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    settle(qtbot, window)
    assert heads(window.current_tab()) == []


def test_without_a_repository_the_patch_is_studied_alone(qtbot, tmp_path, repo, scaled):
    """Nothing fits, so only the changed lines are known."""
    from flowcodr.storage import Store
    from flowcodr.window import MainWindow

    other = tmp_path / "other"
    other.mkdir()
    run(other, "init", "-q")
    store = Store(tmp_path / "prefs")
    store.remember(other)
    path = tmp_path / "scaled.patch"
    path.write_bytes(scaled.data)
    window = MainWindow(store, [str(path)])
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.current_tab() is not None, timeout=15_000)
    qtbot.waitUntil(lambda: window.current_tab().preview is not None, timeout=15_000)
    settle(qtbot, window)
    tab = window.current_tab()
    assert heads(tab)[0] == "Important" and tab.study.study.files[tab.index_of("src/hub.cpp")].gone


def test_a_helper_has_the_same_answer(engine, repo, scaled):
    from flowcodr.rules import standard
    from flowcodr.study import of_review

    work = of_review(engine.review(repo, scaled), Order(), Moves(), standard())
    here = studied(work)
    helpers.start(1)
    try:
        assert helpers.wait_ready()
        assert helpers.study(work) == here
    finally:
        helpers.stop()
    assert helpers.study(work) == here
    assert here.found == 1 and here.order[0] == 2


def test_very_large_files_are_studied_without_their_text(engine, repo, scaled, monkeypatch):
    from flowcodr.study import of_review

    monkeypatch.setattr("flowcodr.study.MAX_TEXTS", 10)
    work = of_review(engine.review(repo, scaled), Order(), Moves(), ())
    assert all(file.after is None for file in work.files)
    assert studied(work).sections[0][0] == RISKY


def test_an_error_leaves_the_review_as_it_is(qtbot, tab, monkeypatch):
    def broken(work):
        raise ValueError("no")

    monkeypatch.setattr("flowcodr.reviewstudy.helpers.study", broken)
    before = names(tab)
    tab.window().review_order = Order(sections=False)
    tab.study.settings_changed()
    settle(qtbot, tab.window())
    assert names(tab) == before and tab.review


def test_work_without_rules_is_empty(scaled):
    assert studied(Work(changed_files(scaled))).found == 0


def test_a_study_that_is_not_needed_any_more(qtbot, tab, monkeypatch):
    """Other settings, another patch and a closed tab do not wait for it, and its answer is not
    shown."""
    window, goes_on = tab.window(), threading.Event()
    answers = []

    def slow(work):
        goes_on.wait(20)
        answers.append(studied(work))
        return answers[-1]

    monkeypatch.setattr("flowcodr.reviewstudy.helpers.study", slow)
    for order in (Order(sections=False), Order(risky=False)):
        window.review_order = order
        tab.study.settings_changed()
    assert tab.study.running()
    first = tab.study.study
    tab._loaded(Patch.parse(tab.patch.data, "scaled.patch"))
    assert not tab.study.running() and tab.study.study is not first
    goes_on.set()
    settle(qtbot, window)
    assert any(tab.study.study is answer for answer in answers)
    goes_on.clear()
    window.review_order = Order()
    tab.study.settings_changed()
    window.close_tab(tab)
    assert window.tab_count() == 0
    goes_on.set()
    wait_idle(qtbot, window)
